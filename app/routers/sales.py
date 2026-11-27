from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Role, Sale, User
from app.schemas import CreditNoteIn, MarkPaidIn, SaleIn, SaleOut
from app.security import get_current_user, require_roles
from app.services import BusinessError, create_credit_note, create_sale, mark_paid

router = APIRouter(prefix="/sales", tags=["sales"])
SELLERS = (Role.ADMIN, Role.CASHIER)


def _get_sale(db: Session, sale_id: int, user: User) -> Sale:
    sale = db.get(Sale, sale_id)
    # A cashier only ever sees their own sales; admins and auditors see everything.
    if sale is None or (user.role == Role.CASHIER and sale.cashier_id != user.id):
        raise HTTPException(404, "Sale not found")
    return sale


@router.post("", response_model=SaleOut, status_code=201)
def new_sale(request: Request, body: SaleIn, user: User = Depends(require_roles(*SELLERS)), db: Session = Depends(get_db)):
    try:
        sale = create_sale(db, user, body)
    except BusinessError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    db.commit()
    return SaleOut.model_validate(sale)


@router.get("", response_model=list[SaleOut])
def list_sales(
    status: str | None = None,
    channel: str | None = None,
    limit: int = 50,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = select(Sale).order_by(Sale.id.desc()).limit(min(max(limit, 1), 200))
    if user.role == Role.CASHIER:
        q = q.where(Sale.cashier_id == user.id)
    if status:
        q = q.where(Sale.status == status)
    if channel:
        q = q.where(Sale.channel == channel)
    return [SaleOut.model_validate(s) for s in db.execute(q).scalars().all()]


@router.get("/{sale_id}", response_model=SaleOut)
def get_sale(sale_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return SaleOut.model_validate(_get_sale(db, sale_id, user))


@router.post("/{sale_id}/mark-paid", response_model=SaleOut)
def mark_sale_paid(
    sale_id: int, body: MarkPaidIn, user: User = Depends(require_roles(*SELLERS)), db: Session = Depends(get_db)
):
    sale = _get_sale(db, sale_id, user)
    try:
        mark_paid(db, sale, user, body.method, body.mpesa_code, body.paid_on)
    except BusinessError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    db.commit()
    return SaleOut.model_validate(sale)


@router.post("/{sale_id}/credit-note", response_model=SaleOut, status_code=201)
def credit_note(
    sale_id: int, body: CreditNoteIn, admin: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)
):
    original = db.get(Sale, sale_id)
    if original is None:
        raise HTTPException(404, "Sale not found")
    try:
        note = create_credit_note(db, original, admin, body.reason)
    except BusinessError as exc:
        db.rollback()
        raise HTTPException(exc.status_code, exc.message)
    db.commit()
    return SaleOut.model_validate(note)
