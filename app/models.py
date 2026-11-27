from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.timeutil import utcnow

Money = Numeric(14, 2)
Qty = Numeric(14, 3)

# The only costs Edmond wants the system to track. To add one, add it here AND to ExpenseIn in schemas.py.
EXPENSE_CATEGORIES = ("electricity", "repairs")


class Role:
    ADMIN = "admin"
    CASHIER = "cashier"
    AUDITOR = "auditor"
    ALL = (ADMIN, CASHIER, AUDITOR)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(default=True)
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(default=None)
    token_version: Mapped[int] = mapped_column(default=0)  # bump to revoke all tokens
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Counter(Base):
    """Named counters (invoice numbers) and the lock that serialises the audit chain."""

    __tablename__ = "counters"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(default=0)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(16), default="unit")
    price: Mapped[Decimal] = mapped_column(Money)
    stock_qty: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    active: Mapped[bool] = mapped_column(default=True)


class StockMovement(Base):
    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    qty_change: Mapped[Decimal] = mapped_column(Qty)
    reason: Mapped[str] = mapped_column(String(32))  # sale | credit_note | adjustment | restock
    ref: Mapped[str] = mapped_column(String(80), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Sale(Base):
    """A sale, or a credit note (is_credit_note) that reverses one.

    created_at = the day the water was sold (this is what counts as earnings).
    paid_at    = the day the money actually arrived (this is what counts as cashflow);
                 empty while a pay-later sale is still owed.
    """

    __tablename__ = "sales"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_no: Mapped[int | None] = mapped_column(unique=True, default=None)
    channel: Mapped[str] = mapped_column(String(10))  # counter | truck
    payment_method: Mapped[str] = mapped_column(String(10))  # cash | mpesa | credit (credit = owed, changes when paid)
    status: Mapped[str] = mapped_column(String(20), default="paid", index=True)  # paid | credit | reversed

    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_pin: Mapped[str] = mapped_column(String(11), default="")
    customer_phone: Mapped[str] = mapped_column(String(15), default="")
    vehicle_reg: Mapped[str] = mapped_column(String(20), default="")
    driver_name: Mapped[str] = mapped_column(String(80), default="")

    total: Mapped[Decimal] = mapped_column(Money)

    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    collected_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    paid_at: Mapped[datetime | None] = mapped_column(default=None, index=True)

    # The code the cashier types from the M-Pesa SMS. Unique, so the same code can never be used twice.
    mpesa_receipt: Mapped[str | None] = mapped_column(String(32), unique=True, default=None)

    is_credit_note: Mapped[bool] = mapped_column(default=False)
    original_sale_id: Mapped[int | None] = mapped_column(ForeignKey("sales.id"), default=None)
    reason: Mapped[str] = mapped_column(String(255), default="")

    lines: Mapped[list["SaleLine"]] = relationship(order_by="SaleLine.id", lazy="selectin")


class SaleLine(Base):
    __tablename__ = "sale_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    # snapshot of the product at the time of sale: a sale never changes afterwards
    product_name: Mapped[str] = mapped_column(String(120))
    qty: Mapped[Decimal] = mapped_column(Qty)
    unit_price: Mapped[Decimal] = mapped_column(Money)
    line_total: Mapped[Decimal] = mapped_column(Money)


class Expense(Base):
    """Money going out. Never deleted: a mistake is voided (with a reason) and stays on record."""

    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    spent_on: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(24))
    amount: Mapped[Decimal] = mapped_column(Money)
    note: Mapped[str] = mapped_column(String(255), default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    voided_at: Mapped[datetime | None] = mapped_column(default=None)
    void_reason: Mapped[str] = mapped_column(String(255), default="")


class CashClose(Base):
    __tablename__ = "cash_closes"
    __table_args__ = (UniqueConstraint("business_date", "cashier_id", name="uq_cashclose_day_cashier"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_date: Mapped[str] = mapped_column(String(10))
    cashier_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expected_cash: Mapped[Decimal] = mapped_column(Money)
    counted_cash: Mapped[Decimal] = mapped_column(Money)
    variance: Mapped[Decimal] = mapped_column(Money)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditLog(Base):
    """Append-only, hash-chained. Editing or deleting any row breaks the chain."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    user_id: Mapped[int | None] = mapped_column(default=None)
    username: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(48), index=True)
    entity: Mapped[str] = mapped_column(String(32), default="")
    entity_id: Mapped[str] = mapped_column(String(32), default="")
    detail: Mapped[str] = mapped_column(Text, default="{}")
    ip: Mapped[str] = mapped_column(String(45), default="")
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), default="")
