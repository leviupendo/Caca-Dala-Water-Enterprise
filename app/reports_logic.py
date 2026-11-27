from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EXPENSE_CATEGORIES, Expense, Sale
from app.services import money
from app.timeutil import eat_day_bounds, to_eat

MAX_DAYS = 400


def _day(dt) -> date:
    return to_eat(dt).date()


def _sum(rows) -> Decimal:
    return sum((r.total for r in rows), Decimal("0"))


def money_report(db: Session, start: date, end: date) -> dict:
    """Cashflow and earnings for start..end (both included, Kenya time).

    Cashflow  = when the money actually arrived or left (paid_at, expense date).
    Earnings  = what was sold in the period minus the costs he tracks (sale date).
    The two differ only because of pay-later sales: sold today, paid next week.
    """
    if end < start:
        start, end = end, start
    if (end - start).days >= MAX_DAYS:
        start = end - timedelta(days=MAX_DAYS - 1)
    lo, hi = eat_day_bounds(start)[0], eat_day_bounds(end)[1]

    paid_in = db.execute(
        select(Sale).where(Sale.paid_at >= lo, Sale.paid_at < hi, Sale.is_credit_note.is_(False), Sale.status.in_(("paid", "reversed")))
    ).scalars().all()
    refunds = db.execute(
        select(Sale).where(Sale.paid_at >= lo, Sale.paid_at < hi, Sale.is_credit_note.is_(True))
    ).scalars().all()
    sold = db.execute(
        select(Sale).where(Sale.created_at >= lo, Sale.created_at < hi, Sale.status.in_(("paid", "credit", "reversed")))
    ).scalars().all()
    expenses = db.execute(
        select(Expense).where(Expense.spent_on >= start, Expense.spent_on <= end, Expense.voided_at.is_(None))
    ).scalars().all()
    owed_rows = db.execute(select(Sale).where(Sale.status == "credit", Sale.is_credit_note.is_(False))).scalars().all()

    cash_in = _sum(s for s in paid_in if s.payment_method == "cash")
    mpesa_in = _sum(s for s in paid_in if s.payment_method == "mpesa")
    refunds_total = _sum(refunds)
    expenses_total = sum((e.amount for e in expenses), Decimal("0"))
    sales_total = _sum(s for s in sold if not s.is_credit_note) - _sum(s for s in sold if s.is_credit_note)

    by_category = {c: Decimal("0") for c in EXPENSE_CATEGORIES}
    for e in expenses:
        by_category[e.category] = by_category.get(e.category, Decimal("0")) + e.amount

    # per-day table
    days: dict[date, dict] = {}
    d = start
    while d <= end:
        days[d] = {k: Decimal("0") for k in ("sales", "money_in", "refunds", "expenses")}
        d += timedelta(days=1)
    for s in paid_in:
        days[_day(s.paid_at)]["money_in"] += s.total
    for s in refunds:
        days[_day(s.paid_at)]["refunds"] += s.total
    for s in sold:
        days[_day(s.created_at)]["sales"] += -s.total if s.is_credit_note else s.total
    for e in expenses:
        days[e.spent_on]["expenses"] += e.amount

    # who owes him
    owed_by: dict[str, dict] = {}
    for s in owed_rows:
        key = (s.customer_name.strip().lower(), s.customer_phone)
        row = owed_by.setdefault(key, {"name": s.customer_name, "phone": s.customer_phone, "total": Decimal("0"), "count": 0, "since": s.created_at})
        row["total"] += s.total
        row["count"] += 1
        row["since"] = min(row["since"], s.created_at)

    mpesa = sorted((s for s in paid_in if s.mpesa_receipt), key=lambda s: s.paid_at)

    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "money_in": {"cash": str(money(cash_in)), "mpesa": str(money(mpesa_in)), "total": str(money(cash_in + mpesa_in))},
        "refunds": str(money(refunds_total)),
        "expenses": {"total": str(money(expenses_total)), "by_category": {k: str(money(v)) for k, v in by_category.items()}},
        "net_cash": str(money(cash_in + mpesa_in - refunds_total - expenses_total)),
        "sales": {"count": sum(1 for s in sold if not s.is_credit_note), "total": str(money(sales_total))},
        "earnings": str(money(sales_total - expenses_total)),
        "owed": {
            "total": str(money(sum((r["total"] for r in owed_by.values()), Decimal("0")))),
            "count": len(owed_rows),
            "customers": sorted(
                ({"name": r["name"], "phone": r["phone"], "total": str(money(r["total"])), "count": r["count"], "since": r["since"].isoformat()} for r in owed_by.values()),
                key=lambda r: -Decimal(r["total"]),
            ),
        },
        "days": [
            {"date": k.isoformat(), **{f: str(money(v)) for f, v in vals.items()},
             "net_cash": str(money(vals["money_in"] - vals["refunds"] - vals["expenses"]))}
            for k, vals in days.items()
        ],
        "mpesa": [
            {"code": s.mpesa_receipt, "amount": str(s.total), "time": s.paid_at.isoformat(), "invoice_no": s.invoice_no, "customer": s.customer_name}
            for s in mpesa
        ],
    }


def expected_cash(db: Session, day: date, user_id: int) -> Decimal:
    """Cash this person should be holding for the day: cash they took in, minus cash they refunded."""
    lo, hi = eat_day_bounds(day)
    rows = db.execute(
        select(Sale).where(Sale.paid_at >= lo, Sale.paid_at < hi, Sale.collected_by_id == user_id, Sale.payment_method == "cash")
    ).scalars().all()
    taken = sum((s.total for s in rows if not s.is_credit_note), Decimal("0"))
    refunded = sum((s.total for s in rows if s.is_credit_note), Decimal("0"))
    return money(taken - refunded)
