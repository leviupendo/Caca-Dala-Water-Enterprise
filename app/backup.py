"""Weekly backup: a zip of all the business data, saved on the machine and emailed to the owner.

The zip holds plain CSV files (open them in Excel) plus a summary of the week. It never contains
passwords or login tokens. It is for checking the books and for recovering records; the full database
backup commands are in the README.
"""
import csv
import io
import logging
import os
import smtplib
import ssl
import zipfile
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.config import Settings, get_settings
from app.models import AuditLog, CashClose, Expense, Product, Sale, SaleLine, StockMovement, User
from app.reports_logic import money_report
from app.timeutil import eat_today, utcnow

log = logging.getLogger("water.backup")
PREFIX = "weekly-backup-"
DONE_ACTIONS = ("backup_emailed", "backup_saved")


class BackupError(Exception):
    pass


def _safe(v):
    """Stop spreadsheet formula injection: a customer called '=HYPERLINK(...)' must not run when the owner opens the file."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _csv(rows: list[dict], columns: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows:
        w.writerow([_safe(r.get(c, "")) if r.get(c) is not None else "" for c in columns])
    return buf.getvalue().encode("utf-8-sig")  # BOM so Excel shows the text correctly


def _table(db: Session, model, columns: list[str], order) -> bytes:
    rows = [{c: getattr(o, c) for c in columns} for o in db.execute(select(model).order_by(order)).scalars()]
    return _csv(rows, columns)


def summary_text(db: Session, today: date) -> tuple[str, dict]:
    start = today - timedelta(days=6)
    r = money_report(db, start, today)
    lines = [
        f"Week {start.isoformat()} to {today.isoformat()}",
        "",
        f"Money in:        KES {r['money_in']['total']}  (cash {r['money_in']['cash']}, M-Pesa {r['money_in']['mpesa']})",
        f"Electricity:     KES {r['expenses']['by_category'].get('electricity', '0.00')}",
        f"Repairs:         KES {r['expenses']['by_category'].get('repairs', '0.00')}",
        f"Refunds:         KES {r['refunds']}",
        f"Cash you kept:   KES {r['net_cash']}",
        f"Sold:            KES {r['sales']['total']}  ({r['sales']['count']} sales)",
        f"Earnings:        KES {r['earnings']}  (sold minus electricity and repairs)",
        "",
        f"Still owed to you: KES {r['owed']['total']}",
    ]
    for c in r["owed"]["customers"]:
        lines.append(f"  - {c['name']}{' ' + c['phone'] if c['phone'] else ''}: KES {c['total']}")
    lines += ["", "Day by day (cash kept):"]
    lines += [f"  {d['date']}: KES {d['net_cash']}  (sold {d['sales']})" for d in r["days"]]
    if r["mpesa"]:
        lines += ["", "M-Pesa codes this week (compare with your M-Pesa statement):"]
        lines += [f"  {m['code']}  KES {m['amount']}  invoice #{m['invoice_no']}" for m in r["mpesa"]]
    return "\n".join(lines) + "\n", r


def build_backup(db: Session, today: date | None = None) -> tuple[str, bytes, str]:
    """Returns (file name, zip bytes, summary text). Read-only: takes no locks."""
    today = today or eat_today()
    text, _ = summary_text(db, today)
    sale_cols = ["id", "invoice_no", "channel", "payment_method", "status", "customer_name", "customer_pin", "customer_phone",
                 "vehicle_reg", "driver_name", "total", "cashier_id", "collected_by_id", "created_at", "paid_at", "mpesa_receipt",
                 "is_credit_note", "original_sale_id", "reason"]
    files = {
        "summary.txt": text.encode("utf-8"),
        "sales.csv": _table(db, Sale, sale_cols, Sale.id),
        "sale_lines.csv": _table(db, SaleLine, ["id", "sale_id", "product_id", "product_name", "qty", "unit_price", "line_total"], SaleLine.id),
        "expenses.csv": _table(db, Expense, ["id", "spent_on", "category", "amount", "note", "created_by_id", "created_at", "voided_at", "void_reason"], Expense.id),
        "stock_now.csv": _table(db, Product, ["id", "sku", "name", "unit", "price", "stock_qty", "active"], Product.id),
        "stock_movements.csv": _table(db, StockMovement, ["id", "product_id", "qty_change", "reason", "ref", "user_id", "created_at"], StockMovement.id),
        "cash_counts.csv": _table(db, CashClose, ["id", "business_date", "cashier_id", "expected_cash", "counted_cash", "variance", "created_at"], CashClose.id),
        "users.csv": _table(db, User, ["id", "username", "role", "is_active", "created_at"], User.id),  # no password data
        "activity_log.csv": _table(db, AuditLog, ["id", "ts", "username", "action", "entity", "entity_id", "detail", "ip", "hash"], AuditLog.id),
        "READ_ME.txt": (
            "Everything in this backup is plain CSV: open any file in Excel.\n"
            "sales.csv has one row per sale or credit note, sale_lines.csv the items on each.\n"
            "Rows are never deleted by the system, so a missing invoice number is worth asking about.\n"
            "This file holds no passwords.\n"
        ).encode(),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return f"{PREFIX}{today.isoformat()}.zip", buf.getvalue(), text


def save_local(settings: Settings, name: str, data: bytes) -> Path:
    folder = Path(settings.backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    tmp = folder / (name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, target)  # a half-written file never looks like a backup
    old = sorted(folder.glob(PREFIX + "*.zip"))
    for f in old[: max(len(old) - max(settings.backup_keep, 1), 0)]:
        f.unlink(missing_ok=True)
    return target


def send_email(settings: Settings, subject: str, body: str, name: str, data: bytes) -> None:
    if not settings.email_configured:
        raise BackupError("Email is not set up (see SMTP_ and BACKUP_EMAIL_TO in .env)")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from or settings.smtp_user
    msg["To"] = ", ".join(settings.backup_recipients)
    msg.set_content(body)
    msg.add_attachment(data, maintype="application", subtype="zip", filename=name)
    ctx = ssl.create_default_context()
    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=30, context=ctx) as s:
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as s:
                s.starttls(context=ctx)
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        # never include the password in what we report
        raise BackupError(f"Could not send the email: {type(exc).__name__}: {exc}"[:300]) from None


def run_backup(session_factory, actor="worker", settings: Settings | None = None) -> dict:
    """Build, save on the machine, email. The email is sent while no database lock is held."""
    settings = settings or get_settings()
    result = {"file": None, "saved": False, "emailed_to": [], "error": None}
    try:
        with session_factory() as db:
            name, data, text = build_backup(db)
        path = save_local(settings, name, data)
        result.update(file=name, saved=True)
        log.info("Backup saved: %s", path)
        if settings.email_configured:
            send_email(settings, f"{settings.business_name}: weekly report and backup ({name[len(PREFIX):-4]})",
                       f"Hello,\n\nHere is this week's report for {settings.business_name}. The attached zip holds all the "
                       f"data as CSV files that open in Excel.\n\n{text}\nKeep this email as your backup.\n", name, data)
            result["emailed_to"] = settings.backup_recipients
    except Exception as exc:  # noqa: BLE001 - report every failure in the log instead of crashing the scheduler
        result["error"] = str(exc)[:300] if isinstance(exc, BackupError) else f"{type(exc).__name__}: {exc}"[:300]
        log.error("Backup problem: %s", result["error"])
    action = "backup_failed" if result["error"] else ("backup_emailed" if result["emailed_to"] else "backup_saved")
    with session_factory() as db:
        write_audit(db, actor, action, "backup", result["file"] or "", {"error": result["error"] or "", "emailed": len(result["emailed_to"]), "email_set_up": settings.email_configured})
        db.commit()
    return result


def needs_catch_up(db: Session, days: int = 8) -> bool:
    """True when no backup has been made for over a week, for example because the shop computer was off on Sunday."""
    last = db.execute(select(AuditLog).where(AuditLog.action.in_(DONE_ACTIONS)).order_by(AuditLog.id.desc()).limit(1)).scalar_one_or_none()
    return last is None or (utcnow() - last.ts) > timedelta(days=days)
