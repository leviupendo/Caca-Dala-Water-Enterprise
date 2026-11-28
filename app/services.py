from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import lock_counter, write_audit
from app.models import Product, Role, Sale, SaleLine, StockMovement, User
from app.schemas import SaleIn
from app.timeutil import eat_day_bounds, eat_today, to_eat, utcnow


class BusinessError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def money(x) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def next_invoice_no(db: Session) -> int:
    row = lock_counter(db, "invoice")
    row.value += 1
    db.flush()
    return row.value


MAX_BACKDATE_DAYS = 60


def resolve_when(user: User, day: date | None) -> datetime | None:
    """Only the owner may record something on an earlier day. Returns the moment to record, or None for 'now'."""
    if day is None or day == eat_today():
        return None
    if user.role != Role.ADMIN:
        raise BusinessError(403, "Only the owner can record a sale on an earlier date")
    if day > eat_today():
        raise BusinessError(422, "The date cannot be in the future")
    if (eat_today() - day).days > MAX_BACKDATE_DAYS:
        raise BusinessError(422, f"The date cannot be more than {MAX_BACKDATE_DAYS} days ago")
    return eat_day_bounds(day)[0] + timedelta(hours=12)  # midday on that day, Kenya time


def check_code_unused(db: Session, code: str) -> None:
    """The same M-Pesa code can never be used twice (a cashier cannot reuse one customer's code)."""
    used = db.execute(select(Sale).where(Sale.mpesa_receipt == code)).scalars().first()
    if used is not None:
        raise BusinessError(409, f"M-Pesa code {code} was already used on invoice #{used.invoice_no}")


def create_sale(db: Session, user: User, data: SaleIn) -> Sale:
    """Record a sale. Cash and M-Pesa are paid on the spot; 'credit' is owed until marked paid."""
    lock_counter(db, "audit")  # first lock of the request, see audit.py
    when = resolve_when(user, data.sale_date)
    if data.channel == "truck" and not data.vehicle_reg.strip():
        raise BusinessError(422, "vehicle_reg is required for truck sales")
    if data.payment_method == "mpesa":
        if not data.mpesa_code:
            raise BusinessError(422, "Type the M-Pesa code from the SMS")
        check_code_unused(db, data.mpesa_code)
    elif data.mpesa_code:
        raise BusinessError(422, "An M-Pesa code only goes with an M-Pesa payment")
    if data.payment_method == "credit" and not data.customer_name.strip():
        raise BusinessError(422, "Pay-later sales need the customer's name")

    if data.agreed_total is not None and user.role != Role.ADMIN:
        raise BusinessError(403, "Only the owner can set an agreed price")

    sale = Sale(
        channel=data.channel,
        payment_method=data.payment_method,
        customer_name=data.customer_name.strip(),
        customer_pin=data.customer_pin,
        customer_phone=data.customer_phone,
        vehicle_reg=data.vehicle_reg.strip().upper(),
        driver_name=data.driver_name.strip(),
        cashier_id=user.id,
        total=Decimal("0"),
    )
    if when:
        sale.created_at = when
    # Prices ALWAYS come from the database, never from the client.
    merged: dict[int, Decimal] = {}
    for it in data.items:
        merged[it.product_id] = merged.get(it.product_id, Decimal("0")) + it.qty
    total = Decimal("0")
    for product_id, qty in merged.items():
        product = db.get(Product, product_id)
        if product is None or not product.active:
            raise BusinessError(404, f"Product {product_id} not found or inactive")
        line_total = money(product.price * qty)
        sale.lines.append(
            SaleLine(
                product_id=product.id, product_name=product.name, qty=qty,
                unit_price=product.price, line_total=line_total,
            )
        )
        total += line_total
    sale.total = money(total)
    if data.agreed_total is not None:
        sale.total = money(data.agreed_total)  # the price agreed with the customer; the lines keep the list prices
    db.add(sale)
    db.flush()
    return finalize_sale(db, sale, user, data.mpesa_code or None, when)


def finalize_sale(db: Session, sale: Sale, actor: User, mpesa_code: str | None = None, when: datetime | None = None) -> Sale:
    """Take the stock, number the invoice, and record whether the money is in or owed."""
    lock_counter(db, "audit")  # no-op if this request already holds it
    products = {}
    for line in sale.lines:
        if line.product_id in products:
            continue
        p = db.execute(select(Product).where(Product.id == line.product_id).with_for_update()).scalar_one()
        products[p.id] = p
    for line in sale.lines:
        p = products[line.product_id]
        if p.stock_qty < line.qty:
            raise BusinessError(409, f"Insufficient stock for {p.name} (have {p.stock_qty}, need {line.qty})")

    sale.invoice_no = next_invoice_no(db)
    for line in sale.lines:
        p = products[line.product_id]
        p.stock_qty -= line.qty
        db.add(StockMovement(product_id=p.id, qty_change=-line.qty, reason="sale", ref=f"INV-{sale.invoice_no}", user_id=actor.id, created_at=when or utcnow()))
    if sale.payment_method == "credit":
        sale.status = "credit"
        action = "sale_on_credit"
    else:
        sale.status = "paid"
        sale.paid_at = when or utcnow()
        sale.collected_by_id = actor.id
        sale.mpesa_receipt = mpesa_code or None
        action = "sale_paid"
    db.flush()
    write_audit(
        db, actor, action, "sale", sale.id,
        {"invoice_no": sale.invoice_no, "total": str(sale.total), "method": sale.payment_method, "mpesa_code": mpesa_code or "", "customer": sale.customer_name,
         **({"entered_late_for": to_eat(when).date().isoformat()} if when else {})},
    )
    return sale


def mark_paid(db: Session, sale: Sale, actor: User, method: str, mpesa_code: str, paid_on: date | None = None) -> Sale:
    """A customer who bought on credit has now paid."""
    lock_counter(db, "audit")
    when = resolve_when(actor, paid_on)
    db.refresh(sale, with_for_update=True)
    if sale.status != "credit" or sale.is_credit_note:
        raise BusinessError(409, "Only a sale that is still owed can be marked paid")
    if method == "mpesa":
        if not mpesa_code:
            raise BusinessError(422, "Type the M-Pesa code from the SMS")
        check_code_unused(db, mpesa_code)
    elif mpesa_code:
        raise BusinessError(422, "An M-Pesa code only goes with an M-Pesa payment")
    sale.status = "paid"
    sale.payment_method = method
    sale.paid_at = when or utcnow()
    sale.collected_by_id = actor.id
    sale.mpesa_receipt = mpesa_code or None
    db.flush()
    write_audit(
        db, actor, "credit_paid", "sale", sale.id,
        {"invoice_no": sale.invoice_no, "total": str(sale.total), "method": method, "mpesa_code": mpesa_code,
         **({"entered_late_for": to_eat(when).date().isoformat()} if when else {})},
    )
    return sale


def create_credit_note(db: Session, original: Sale, actor: User, reason: str) -> Sale:
    """Reverse a sale. If it was paid, the money goes back (a refund); if it was still owed, the debt is cancelled."""
    lock_counter(db, "audit")
    db.refresh(original, with_for_update=True)
    if original.status not in ("paid", "credit") or original.is_credit_note:
        raise BusinessError(409, "Only a paid or owed original sale can be reversed")
    was_paid = original.status == "paid"
    note = Sale(
        channel=original.channel,
        payment_method=original.payment_method if was_paid else "credit",
        status="paid",
        customer_name=original.customer_name,
        customer_pin=original.customer_pin,
        customer_phone=original.customer_phone,
        vehicle_reg=original.vehicle_reg,
        driver_name=original.driver_name,
        total=original.total,
        cashier_id=actor.id,
        collected_by_id=actor.id,
        is_credit_note=True,
        original_sale_id=original.id,
        reason=reason,
    )
    for line in original.lines:
        note.lines.append(SaleLine(
            product_id=line.product_id, product_name=line.product_name,
            qty=line.qty, unit_price=line.unit_price, line_total=line.line_total,
        ))
    db.add(note)
    db.flush()

    note.invoice_no = next_invoice_no(db)
    for line in note.lines:
        p = db.execute(select(Product).where(Product.id == line.product_id).with_for_update()).scalar_one()
        p.stock_qty += line.qty
        db.add(StockMovement(
            product_id=p.id, qty_change=line.qty, reason="credit_note",
            ref=f"CN-{note.invoice_no} for INV-{original.invoice_no}", user_id=actor.id,
        ))
    # paid_at is only set for a real refund, so an owed sale being cancelled never counts as money going out
    note.paid_at = utcnow() if was_paid else None
    original.status = "reversed"
    db.flush()
    write_audit(
        db, actor, "credit_note_issued", "sale", note.id,
        {"original_sale": original.id, "original_invoice": original.invoice_no, "reason": reason, "total": str(note.total), "refund": was_paid},
    )
    return note
