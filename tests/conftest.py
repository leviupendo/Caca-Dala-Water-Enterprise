import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ.update(
    # set TEST_DATABASE_URL=postgresql+psycopg://... to run the whole suite on PostgreSQL
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", f"sqlite:///{_tmp}/test.db"),
    JWT_SECRET="test-secret-test-secret-test-secret-123456",
    RATE_LIMIT_ENABLED="false",
    SCHEDULER_ENABLED="false",
    AUTO_MIGRATE="false",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app, seed_counters  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "Str0ngPassw0rd!"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    seed_counters()
    with SessionLocal() as db:
        for name, role in (("boss", Role.ADMIN), ("cash1", Role.CASHIER), ("cash2", Role.CASHIER), ("aud", Role.AUDITOR)):
            db.add(User(username=name, password_hash=hash_password(PASSWORD), role=role))
        db.commit()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(client, username, password=PASSWORD):
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def admin(client):
    return login(client, "boss")


@pytest.fixture
def cashier(client):
    return login(client, "cash1")


@pytest.fixture
def auditor(client):
    return login(client, "aud")


@pytest.fixture
def products(client, admin):
    """A jerrycan and a bulk litre product, both stocked."""
    out = {}
    for sku, name, price, stock in (("JERRY20", "20L Jerrycan refill", "50.00", "100"), ("BULK1000", "1000 litres bulk", "2500.00", "20")):
        r = client.post("/products", headers=admin, json={"sku": sku, "name": name, "price": price})
        assert r.status_code == 201, r.text
        pid = r.json()["id"]
        r = client.post("/stock/adjust", headers=admin, json={"product_id": pid, "qty_change": stock, "reason": "restock", "note": "opening"})
        assert r.status_code == 200, r.text
        out[sku] = pid
    return out
