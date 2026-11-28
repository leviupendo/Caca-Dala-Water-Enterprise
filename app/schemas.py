import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


PIN_RE = re.compile(r"^[AP]\d{9}[A-Z]$")  # customer tax PIN: letter, 9 digits, letter
MPESA_CODE_RE = re.compile(r"^[A-Z0-9]{10}$")  # as in the M-Pesa SMS, for example QKT1ABC234


def clean_mpesa_code(value: str) -> str:
    code = re.sub(r"\s+", "", value or "").upper()
    if code and not MPESA_CODE_RE.match(code):
        raise ValueError("M-Pesa code must be 10 letters and digits, like QKT1ABC234")
    return code


def normalize_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 10 and digits[0] == "0":
        digits = "254" + digits[1:]
    elif len(digits) == 9 and digits[0] in "17":
        digits = "254" + digits
    if not (len(digits) == 12 and digits.startswith("254")):
        raise ValueError("Phone must be a valid Kenyan number, e.g. 0712345678")
    return digits


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- auth ----------
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(max_length=128)
    role: Literal["admin", "cashier", "auditor"]


class UserUpdate(BaseModel):
    role: Literal["admin", "cashier", "auditor"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=128)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class UserOut(ORM):
    id: int
    username: str
    role: str
    is_active: bool
    created_at: datetime


# ---------- products / stock ----------
class ProductIn(BaseModel):
    sku: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(default="unit", max_length=16)
    price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    price: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    active: bool | None = None


class ProductOut(ORM):
    id: int
    sku: str
    name: str
    unit: str
    price: Decimal
    stock_qty: Decimal
    active: bool


class StockAdjust(BaseModel):
    product_id: int
    qty_change: Decimal = Field(max_digits=14, decimal_places=3)
    reason: Literal["restock", "adjustment"]
    note: str = Field(default="", max_length=80)

    @field_validator("qty_change")
    @classmethod
    def _nonzero(cls, v: Decimal) -> Decimal:
        if v == 0:
            raise ValueError("qty_change cannot be zero")
        return v


class StockMovementOut(ORM):
    id: int
    product_id: int
    qty_change: Decimal
    reason: str
    ref: str
    user_id: int | None
    created_at: datetime


# ---------- sales ----------
class ItemIn(BaseModel):
    product_id: int
    qty: Decimal = Field(gt=0, le=1_000_000, max_digits=14, decimal_places=3)


class SaleIn(BaseModel):
    channel: Literal["counter", "truck"]
    payment_method: Literal["cash", "mpesa", "credit"]  # credit = the customer pays later
    items: list[ItemIn] = Field(min_length=1, max_length=50)
    mpesa_code: str = ""  # required for M-Pesa: the code from the SMS
    sale_date: date | None = None  # owner only: record a sale that happened on an earlier day
    agreed_total: Decimal | None = Field(default=None, gt=0, le=100_000_000, max_digits=14, decimal_places=2)  # owner only: the price agreed with the customer
    customer_name: str = Field(default="", max_length=120)
    customer_pin: str = ""
    customer_phone: str = ""
    vehicle_reg: str = Field(default="", max_length=20)
    driver_name: str = Field(default="", max_length=80)

    @field_validator("customer_pin")
    @classmethod
    def _pin(cls, v: str) -> str:
        v = v.strip().upper()
        if v and not PIN_RE.match(v):
            raise ValueError("customer_pin must look like A123456789Z")
        return v

    @field_validator("customer_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_phone(v) if v.strip() else ""

    @field_validator("mpesa_code")
    @classmethod
    def _code(cls, v: str) -> str:
        return clean_mpesa_code(v)


class MarkPaidIn(BaseModel):
    method: Literal["cash", "mpesa"]
    mpesa_code: str = ""
    paid_on: date | None = None  # owner only: the day the customer really paid

    @field_validator("mpesa_code")
    @classmethod
    def _code(cls, v: str) -> str:
        return clean_mpesa_code(v)


class CreditNoteIn(BaseModel):
    reason: str = Field(min_length=5, max_length=255)


class SaleLineOut(ORM):
    product_id: int
    product_name: str
    qty: Decimal
    unit_price: Decimal
    line_total: Decimal


class SaleOut(ORM):
    id: int
    invoice_no: int | None
    channel: str
    payment_method: str
    status: str
    customer_name: str
    customer_pin: str
    customer_phone: str
    vehicle_reg: str
    driver_name: str
    total: Decimal
    created_at: datetime
    paid_at: datetime | None
    mpesa_receipt: str | None
    is_credit_note: bool
    original_sale_id: int | None
    reason: str
    lines: list[SaleLineOut]


# ---------- expenses ----------
class ExpenseIn(BaseModel):
    category: Literal["electricity", "repairs"]
    amount: Decimal = Field(gt=0, le=100_000_000, max_digits=14, decimal_places=2)
    spent_on: date | None = None  # defaults to today
    note: str = Field(default="", max_length=255)


class ExpenseVoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


class ExpenseOut(ORM):
    id: int
    spent_on: date
    category: str
    amount: Decimal
    note: str
    created_at: datetime
    voided_at: datetime | None
    void_reason: str


class CashCloseIn(BaseModel):
    counted_cash: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    business_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
