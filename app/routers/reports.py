from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import verify_chain, write_audit
from app.db import get_db
from app.models import AuditLog, CashClose, Role, User
from app.reports_logic import expected_cash, money_report
from app.schemas import CashCloseIn
from app.security import client_ip, require_roles
from app.services import money
from app.timeutil import eat_today

router = APIRouter(tags=["reports & compliance"])
OVERSIGHT = (Role.ADMIN, Role.AUDITOR)


@router.get("/reports/money")
def report_money(
    start: date | None = None, end: date | None = None,
    _: User = Depends(require_roles(*OVERSIGHT)), db: Session = Depends(get_db),
):
    today = eat_today()
    return money_report(db, start or today, end or today)


@router.post("/reports/cash-close", status_code=201)
def cash_close(
    request: Request, body: CashCloseIn, user: User = Depends(require_roles(Role.ADMIN, Role.CASHIER)), db: Session = Depends(get_db)
):
    day = date.fromisoformat(body.business_date) if body.business_date else eat_today()
    if db.execute(select(CashClose).where(CashClose.business_date == day.isoformat(), CashClose.cashier_id == user.id)).scalar_one_or_none():
        raise HTTPException(409, "Cash already closed for this day")
    expected = expected_cash(db, day, user.id)
    counted = money(body.counted_cash)
    row = CashClose(business_date=day.isoformat(), cashier_id=user.id, expected_cash=expected, counted_cash=counted, variance=counted - expected)
    db.add(row)
    write_audit(db, user, "cash_close", "cash_close", day.isoformat(), {"expected": str(expected), "counted": str(counted), "variance": str(row.variance)}, client_ip(request))
    db.commit()
    return {"date": row.business_date, "expected_cash": str(expected), "counted_cash": str(counted), "variance": str(row.variance)}


@router.get("/audit")
def audit_log(
    action: str | None = None, limit: int = 100, _: User = Depends(require_roles(*OVERSIGHT)), db: Session = Depends(get_db)
):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(min(max(limit, 1), 500))
    if action:
        q = q.where(AuditLog.action == action)
    return [
        {"id": a.id, "ts": a.ts, "user": a.username, "action": a.action, "entity": a.entity, "entity_id": a.entity_id, "detail": a.detail, "ip": a.ip}
        for a in db.execute(q).scalars()
    ]


@router.get("/audit/verify")
def audit_verify(_: User = Depends(require_roles(*OVERSIGHT)), db: Session = Depends(get_db)):
    return verify_chain(db)
