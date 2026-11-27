"""Command line helpers.

  python -m app.cli create-admin          create the first admin user (prompts for a password)
  python -m app.cli create-user           add a cashier (or another admin or auditor) who can sign in
  python -m app.cli reset-password        set a new password for a user who forgot theirs
  python -m app.cli backup-now            make the weekly backup right now (and email it if email is set up)
  python -m app.cli demo-data             fill an empty database with sample products and sales, for trying it out
"""
import getpass
import sys

from sqlalchemy import select


def create_admin() -> None:
    from app.audit import write_audit
    from app.main import init_db
    from app.db import SessionLocal
    from app.models import Role, User
    from app.security import hash_password, validate_password_strength

    init_db()
    username = input("Admin username: ").strip()
    password = getpass.getpass("Password (10+ chars, letters and digits): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        sys.exit(str(exc))
    with SessionLocal() as db:
        if db.execute(select(User).where(User.username == username)).scalar_one_or_none():
            sys.exit("That username already exists")
        user = User(username=username, password_hash=hash_password(password), role=Role.ADMIN)
        db.add(user)
        db.flush()
        write_audit(db, "cli", "admin_created", "user", user.id, {"username": username})
        db.commit()
    print(f"Admin '{username}' created.")


def create_user() -> None:
    from app.audit import write_audit
    from app.db import SessionLocal
    from app.main import init_db
    from app.models import Role, User
    from app.security import hash_password, validate_password_strength

    init_db()
    username = input("New username: ").strip()
    role = input("Role (cashier / admin / auditor) [cashier]: ").strip().lower() or Role.CASHIER
    if role not in Role.ALL:
        sys.exit("Role must be cashier, admin or auditor")
    password = getpass.getpass("Password (10+ chars, letters and digits): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        sys.exit(str(exc))
    if not username:
        sys.exit("Username is required")
    with SessionLocal() as db:
        if db.execute(select(User).where(User.username == username)).scalar_one_or_none():
            sys.exit("That username already exists")
        user = User(username=username, password_hash=hash_password(password), role=role)
        db.add(user)
        db.flush()
        write_audit(db, "cli", "user_created_cli", "user", user.id, {"username": username, "role": role})
        db.commit()
    print(f"{role.capitalize()} '{username}' created.")


def reset_password() -> None:
    from app.audit import write_audit
    from app.db import SessionLocal
    from app.main import init_db
    from app.models import User
    from app.security import hash_password, validate_password_strength

    init_db()
    username = input("Username: ").strip()
    password = getpass.getpass("New password (10+ chars, letters and digits): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        sys.exit(str(exc))
    with SessionLocal() as db:
        user = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if user is None:
            sys.exit("No such user")
        user.password_hash = hash_password(password)
        user.token_version += 1  # signs out every open session
        user.failed_attempts = 0
        user.locked_until = None
        user.is_active = True
        write_audit(db, "cli", "password_reset_cli", "user", user.id, {"username": username})
        db.commit()
    print(f"Password for '{username}' updated.")


def backup_now() -> None:
    from app.backup import run_backup
    from app.db import SessionLocal
    from app.main import init_db

    init_db()
    r = run_backup(SessionLocal, actor="cli")
    print("Saved:", r["file"] if r["saved"] else "no")
    print("Emailed to:", ", ".join(r["emailed_to"]) or "nobody (email is not set up)")
    if r["error"]:
        sys.exit("Problem: " + r["error"])


def demo_data() -> None:
    """Sample data so the app can be shown without typing anything. Refuses to touch a database that already has sales."""
    from datetime import date, timedelta
    from decimal import Decimal

    from app.db import SessionLocal
    from app.main import init_db
    from app.models import Expense, Product, Role, Sale, User
    from app.schemas import SaleIn
    from app.services import create_sale
    from app.timeutil import eat_today, utcnow

    init_db()
    with SessionLocal() as db:
        if db.execute(select(Sale)).first() or db.execute(select(Product)).first():
            sys.exit("This database already has data. Demo data is only for an empty one.")
        admin = db.execute(select(User).where(User.role == Role.ADMIN)).scalars().first()
        if admin is None:
            sys.exit("Create the admin first: python -m app.cli create-admin")
        prods = {}
        for sku, name, unit, price, stock in (("JERRY20", "20L jerrycan refill", "jerrycan", "50", "400"), ("BULK1000", "1,000 litres by truck", "1000 L", "2500", "60"), ("BOTTLE5", "5L bottled water", "bottle", "120", "80")):
            p = Product(sku=sku, name=name, unit=unit, price=Decimal(price), stock_qty=Decimal(stock))
            db.add(p); db.flush(); prods[sku] = p.id
        n = 0
        def sell(**kw):
            nonlocal n
            n += 1
            kw["items"] = [{"product_id": prods[k], "qty": q} for k, q in kw["items"]]
            create_sale(db, admin, SaleIn(**kw))
        for i in range(6):
            sell(channel="counter", payment_method="cash", items=[("JERRY20", str(8 + i))])
        sell(channel="truck", payment_method="mpesa", mpesa_code="QKT1DEMO01", vehicle_reg="KCB 123A", customer_name="Mwangi Builders", items=[("BULK1000", "2")])
        sell(channel="truck", payment_method="mpesa", mpesa_code="QKT1DEMO02", vehicle_reg="KDA 456B", customer_name="Otieno Hardware", items=[("BULK1000", "1")])
        sell(channel="counter", payment_method="credit", customer_name="Mama Achieng", customer_phone="0712345678", items=[("JERRY20", "10"), ("BOTTLE5", "2")])
        sell(channel="truck", payment_method="credit", customer_name="Kamau Constructions", vehicle_reg="KCD 789C", items=[("BULK1000", "1")])
        for cat, amt, note, back in (("electricity", "1800", "token", 1), ("repairs", "950", "pump belt", 2), ("electricity", "1500", "token", 6)):
            db.add(Expense(spent_on=eat_today() - timedelta(days=back), category=cat, amount=Decimal(amt), note=note, created_by_id=admin.id))
        db.commit()
    print("Demo data added: 3 products, 10 sales (2 still owed), 3 costs. Sign in and open Sales and Money.")


if __name__ == "__main__":
    cmds = {"create-admin": create_admin, "create-user": create_user, "reset-password": reset_password, "backup-now": backup_now, "demo-data": demo_data}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[sys.argv[1]]()
