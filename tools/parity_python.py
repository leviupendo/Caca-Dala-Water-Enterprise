"""Run tools/parity_scenario.json through the real Python server and print normalised results as JSON."""
import json, os, re, sys, tempfile
from datetime import date, datetime, timedelta, timezone

tmp = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite:///{tmp}/p.db", JWT_SECRET="p" * 40, SCHEDULER_ENABLED="false", RATE_LIMIT_ENABLED="false", BACKUP_DIR=f"{tmp}/b")
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Role, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from tools.parity_common import run  # noqa: E402

EAT = timezone(timedelta(hours=3))
with TestClient(app) as c:
    with SessionLocal() as db:
        db.add(User(username="owner", password_hash=hash_password("Owner12345pw"), role=Role.ADMIN)); db.commit()
    tok = c.post("/auth/login", json={"username": "owner", "password": "Owner12345pw"}).json()["access_token"]
    H = {"Authorization": "Bearer " + tok}

    def call(m, path, body):
        r = c.request(m, path, headers=H, json=body) if body is not None else c.request(m, path, headers=H)
        try: data = r.json()
        except Exception: data = None
        return r.status_code, data

    json.dump(run(call, datetime.now(EAT).date()), sys.stdout, indent=1, sort_keys=True)
