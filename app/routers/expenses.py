from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import lock_counter, write_audit
from app.db import get_db
from app.models import Expense, Role, User
from app.schemas import ExpenseIn, ExpenseOut, ExpenseVoidIn
from app.security import client_ip, require_roles
from app.timeutil import eat_today, utcnow

router = APIRouter(prefix="/expenses", tags=["expenses"])
OVERSIGHT = (Role.ADMIN, Role.AUDITOR)


@router.post("", response_model=ExpenseOut, status_code=201)
def add_expense(request: Request, body: ExpenseIn, user: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)):
    lock_counter(db, "audit")
    spent_on = body.spent_on or eat_today()
    if spent_on > eat_today():
        raise HTTPException(422, "The date cannot be in the future")
    e = Expense(spent_on=spent_on, category=body.category, amount=body.amount, note=body.note.strip(), created_by_id=user.id)
    db.add(e)
    db.flush()
    write_audit(db, user, "expense_added", "expense", e.id, {"category": e.category, "amount": str(e.amount), "date": spent_on.isoformat()}, client_ip(request))
    db.commit()
    return e


@router.get("", response_model=list[ExpenseOut])
def list_expenses(
    start: date | None = None, end: date | None = None, limit: int = 100,
    _: User = Depends(require_roles(*OVERSIGHT)), db: Session = Depends(get_db),
):
    q = select(Expense).order_by(Expense.spent_on.desc(), Expense.id.desc()).limit(min(max(limit, 1), 500))
    if start:
        q = q.where(Expense.spent_on >= start)
    if end:
        q = q.where(Expense.spent_on <= end)
    return db.execute(q).scalars().all()


@router.post("/{expense_id}/void", response_model=ExpenseOut)
def void_expense(
    expense_id: int, request: Request, body: ExpenseVoidIn,
    user: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db),
):
    lock_counter(db, "audit")
    e = db.get(Expense, expense_id)
    if e is None:
        raise HTTPException(404, "Expense not found")
    if e.voided_at is not None:
        raise HTTPException(409, "Already voided")
    e.voided_at = utcnow()
    e.void_reason = body.reason.strip()
    write_audit(db, user, "expense_voided", "expense", e.id, {"amount": str(e.amount), "reason": e.void_reason}, client_ip(request))
    db.commit()
    return e
