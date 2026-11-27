from app.audit import verify_chain
from app.db import SessionLocal
from app.models import AuditLog
from tests.conftest import PASSWORD, login


def test_requires_authentication(client):
    assert client.get("/products").status_code == 401
    assert client.get("/sales").status_code == 401
    assert client.get("/audit").status_code == 401
    assert client.get("/products", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_roles_are_enforced(client, cashier, auditor, products):
    new_user = {"username": "mallory", "password": PASSWORD, "role": "admin"}
    assert client.post("/auth/users", headers=cashier, json=new_user).status_code == 403
    assert client.post("/products", headers=cashier, json={"sku": "X", "name": "x", "price": "1"}).status_code == 403
    assert client.post("/stock/adjust", headers=cashier, json={"product_id": 1, "qty_change": "5", "reason": "restock"}).status_code == 403
    assert client.get("/audit", headers=cashier).status_code == 403
    assert client.get("/reports/money", headers=cashier).status_code == 403
    # auditors can read but never sell
    assert client.get("/reports/money", headers=auditor).status_code == 200
    sale = {"channel": "counter", "payment_method": "cash", "items": [{"product_id": products["JERRY20"], "qty": "1"}]}
    assert client.post("/sales", headers=auditor, json=sale).status_code == 403


def test_lockout_after_repeated_failures(client):
    for _ in range(5):
        assert client.post("/auth/login", json={"username": "cash1", "password": "wrong-password-1"}).status_code == 401
    # even the right password is refused while locked
    assert client.post("/auth/login", json={"username": "cash1", "password": PASSWORD}).status_code == 401
    # other users are unaffected
    assert client.post("/auth/login", json={"username": "boss", "password": PASSWORD}).status_code == 200


def test_unknown_user_looks_the_same_as_bad_password(client):
    a = client.post("/auth/login", json={"username": "nobody", "password": "whatever-123"})
    b = client.post("/auth/login", json={"username": "cash1", "password": "whatever-123"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_disabling_user_revokes_existing_token(client, admin, cashier):
    uid = next(u["id"] for u in client.get("/auth/users", headers=admin).json() if u["username"] == "cash1")
    assert client.get("/auth/me", headers=cashier).status_code == 200
    assert client.patch(f"/auth/users/{uid}", headers=admin, json={"is_active": False}).status_code == 200
    assert client.get("/auth/me", headers=cashier).status_code == 401


def test_password_change_signs_out_old_sessions(client, cashier):
    r = client.post("/auth/change-password", headers=cashier, json={"current_password": PASSWORD, "new_password": "BrandNewPass99"})
    assert r.status_code == 204
    assert client.get("/auth/me", headers=cashier).status_code == 401
    login(client, "cash1", "BrandNewPass99")


def test_weak_password_rejected(client, admin):
    r = client.post("/auth/users", headers=admin, json={"username": "weak", "password": "short1", "role": "cashier"})
    assert r.status_code == 422


def test_audit_chain_detects_tampering(client, admin, cashier, products):
    sale = {"channel": "counter", "payment_method": "cash", "items": [{"product_id": products["JERRY20"], "qty": "2"}]}
    assert client.post("/sales", headers=cashier, json=sale).status_code == 201
    assert client.get("/audit/verify", headers=admin).json()["ok"] is True

    with SessionLocal() as db:
        row = db.query(AuditLog).filter(AuditLog.action == "sale_paid").one()
        row.detail = '{"total":"1.00"}'  # someone edits history directly in the database
        db.commit()
    result = client.get("/audit/verify", headers=admin).json()
    assert result["ok"] is False
    with SessionLocal() as db:
        assert verify_chain(db)["first_bad_id"] == result["first_bad_id"]


def test_front_end_is_served_with_a_strict_content_policy(client):
    r = client.get("/ui/", follow_redirects=False)
    assert r.status_code == 200 and "Caca Dala Water Enterprise" in r.text
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
    assert client.get("/", follow_redirects=False).headers["location"] == "/ui/"
    # no inline scripts or inline styles anywhere in the page
    assert "<script>" not in r.text and "style=" not in r.text


def test_business_name_needs_a_login(client, cashier):
    assert client.get("/auth/info").status_code == 401
    assert client.get("/auth/info", headers=cashier).json()["business_name"]
