from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import lock_counter, write_audit
from app.db import get_db
from app.models import Product, Role, StockMovement, User
from app.schemas import ProductIn, ProductOut, ProductUpdate, StockAdjust, StockMovementOut
from app.security import client_ip, get_current_user, require_roles

router = APIRouter(tags=["products & stock"])


@router.get("/products", response_model=list[ProductOut])
def list_products(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.execute(select(Product).order_by(Product.id)).scalars().all()


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(
    request: Request, body: ProductIn, admin: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)
):
    lock_counter(db, "audit")
    if db.execute(select(Product).where(Product.sku == body.sku)).scalar_one_or_none():
        raise HTTPException(409, "SKU already exists")
    p = Product(**body.model_dump(), stock_qty=Decimal("0"))
    db.add(p)
    db.flush()
    write_audit(db, admin, "product_created", "product", p.id, {"sku": p.sku, "price": str(p.price)}, client_ip(request))
    db.commit()
    return p


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(
    product_id: int,
    request: Request,
    body: ProductUpdate,
    admin: User = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
):
    lock_counter(db, "audit")
    p = db.get(Product, product_id)
    if p is None:
        raise HTTPException(404, "Product not found")
    changes = body.model_dump(exclude_unset=True)
    old = {k: str(getattr(p, k)) for k in changes}
    for k, v in changes.items():
        setattr(p, k, v)
    write_audit(db, admin, "product_updated", "product", p.id, {"old": old, "new": {k: str(v) for k, v in changes.items()}}, client_ip(request))
    db.commit()
    return p


@router.post("/stock/adjust", response_model=ProductOut)
def adjust_stock(
    request: Request, body: StockAdjust, admin: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)
):
    lock_counter(db, "audit")
    p = db.execute(select(Product).where(Product.id == body.product_id).with_for_update()).scalar_one_or_none()
    if p is None:
        raise HTTPException(404, "Product not found")
    if p.stock_qty + body.qty_change < 0:
        raise HTTPException(409, "Adjustment would make stock negative")
    p.stock_qty += body.qty_change
    db.add(StockMovement(product_id=p.id, qty_change=body.qty_change, reason=body.reason, ref=body.note, user_id=admin.id))
    write_audit(db, admin, "stock_adjusted", "product", p.id, {"change": str(body.qty_change), "reason": body.reason, "note": body.note}, client_ip(request))
    db.commit()
    return p


@router.get("/stock/movements", response_model=list[StockMovementOut])
def stock_movements(
    product_id: int | None = None,
    limit: int = 100,
    _: User = Depends(require_roles(Role.ADMIN, Role.AUDITOR)),
    db: Session = Depends(get_db),
):
    q = select(StockMovement).order_by(StockMovement.id.desc()).limit(min(max(limit, 1), 500))
    if product_id:
        q = q.where(StockMovement.product_id == product_id)
    return db.execute(q).scalars().all()
