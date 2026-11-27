import io
import smtplib
import zipfile
from datetime import timedelta

import pytest

from app import backup
from app.config import Settings
from app.db import SessionLocal
from app.models import AuditLog
from tests.test_sales_flow import cash_sale, credit_sale, mpesa_sale

SECRET = "x" * 40


def make_settings(tmp_path, **kw):
    base = dict(_env_file=None, jwt_secret=SECRET, backup_dir=str(tmp_path / "b"))
    base.update(kw)
    return Settings(**base)


EMAIL = dict(backup_email_to="edmond@example.com", smtp_host="smtp.example.com", smtp_user="sender@example.com", smtp_password="app-password-1234")


@pytest.fixture
def data(client, cashier, admin, products):
    cash_sale(client, cashier, products["JERRY20"], "3")
    mpesa_sale(client, cashier, products["BULK1000"], "1")
    credit_sale(client, cashier, products["JERRY20"], "2", name="=HYPERLINK(\"http://evil\")")
    client.post("/expenses", headers=admin, json={"category": "electricity", "amount": "500"})


def open_zip(raw):
    return zipfile.ZipFile(io.BytesIO(raw))


def test_backup_zip_has_the_data_and_no_password_hashes(data):
    with SessionLocal() as db:
        name, raw, text = backup.build_backup(db)
    z = open_zip(raw)
    assert name.startswith("weekly-backup-") and name.endswith(".zip")
    assert {"summary.txt", "sales.csv", "sale_lines.csv", "expenses.csv", "stock_now.csv", "users.csv", "activity_log.csv"} <= set(z.namelist())
    assert "Cash you kept:   KES 2150.00" in text and "QKT1ABC234" in text
    assert z.read("sales.csv").decode("utf-8-sig").count("\n") >= 4
    everything = b"".join(z.read(n) for n in z.namelist())
    assert b"argon2" not in everything and b"password_hash" not in everything
    assert b"boss" in z.read("users.csv")  # usernames only


def test_csv_cells_cannot_run_as_spreadsheet_formulas(data):
    with SessionLocal() as db:
        _, raw, _ = backup.build_backup(db)
    sales = open_zip(raw).read("sales.csv").decode("utf-8-sig")
    assert "'=HYPERLINK" in sales and ",=HYPERLINK" not in sales


def test_saves_locally_and_keeps_only_the_latest(tmp_path):
    s = make_settings(tmp_path, backup_keep=3)
    for d in range(1, 6):
        backup.save_local(s, f"weekly-backup-2026-01-0{d}.zip", b"x")
    names = sorted(p.name for p in (tmp_path / "b").iterdir())
    assert names == [f"weekly-backup-2026-01-0{d}.zip" for d in (3, 4, 5)]


def test_run_backup_emails_the_zip(tmp_path, data, monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None): sent["host"] = (host, port)
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): sent["tls"] = True
        def login(self, u, p): sent["login"] = u
        def send_message(self, msg): sent["msg"] = msg

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    r = backup.run_backup(SessionLocal, settings=make_settings(tmp_path, **EMAIL))
    assert r["error"] is None and r["emailed_to"] == ["edmond@example.com"] and r["saved"]
    msg = sent["msg"]
    assert sent["tls"] and sent["login"] == "sender@example.com" and msg["To"] == "edmond@example.com"
    att = list(msg.iter_attachments())[0]
    assert att.get_filename() == r["file"] and "Cash you kept" in msg.get_body().get_content()
    assert (tmp_path / "b" / r["file"]).exists()
    with SessionLocal() as db:
        assert db.query(AuditLog).filter_by(action="backup_emailed").count() == 1


def test_email_failure_is_reported_but_the_local_copy_is_kept(tmp_path, data, monkeypatch):
    class Boom:
        def __init__(self, *a, **k): raise OSError("network down")
    monkeypatch.setattr(smtplib, "SMTP", Boom)
    r = backup.run_backup(SessionLocal, settings=make_settings(tmp_path, **EMAIL))
    assert r["saved"] and r["error"] and "network down" in r["error"]
    assert "app-password-1234" not in r["error"]
    with SessionLocal() as db:
        assert db.query(AuditLog).filter_by(action="backup_failed").count() == 1


def test_without_email_settings_it_only_saves(tmp_path, data):
    r = backup.run_backup(SessionLocal, settings=make_settings(tmp_path))
    assert r["saved"] and r["emailed_to"] == [] and r["error"] is None
    with SessionLocal() as db:
        assert db.query(AuditLog).filter_by(action="backup_saved").count() == 1


def test_catch_up_is_due_only_when_the_last_backup_is_old(tmp_path, data):
    with SessionLocal() as db:
        assert backup.needs_catch_up(db)
    backup.run_backup(SessionLocal, settings=make_settings(tmp_path))
    with SessionLocal() as db:
        assert not backup.needs_catch_up(db)
        last = db.query(AuditLog).filter_by(action="backup_saved").one()
        last.ts = last.ts - timedelta(days=9)
        db.commit()
        assert backup.needs_catch_up(db)


def test_backup_endpoints_are_owner_only(client, admin, cashier, auditor, data, monkeypatch, tmp_path):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "ep"))
    from app.config import get_settings
    get_settings.cache_clear()
    try:
        for who in (cashier, auditor):
            assert client.get("/backup/status", headers=who).status_code == 403
            assert client.post("/backup/run", headers=who).status_code == 403
        assert client.get("/backup/status", headers=admin).json()["email_configured"] is False
        r = client.post("/backup/run", headers=admin)
        assert r.status_code == 200 and r.json()["saved"] and r.json()["error"] is None
        assert client.get("/backup/status", headers=admin).json()["last"]["action"] == "backup_saved"
        assert client.get("/audit/verify", headers=admin).json()["ok"] is True
    finally:
        get_settings.cache_clear()


def test_demo_data_command(client, admin, monkeypatch):
    from app import cli, main
    monkeypatch.setattr(main, "init_db", main.seed_counters)  # the test database is already built
    cli.demo_data()
    rep = client.get("/reports/money", headers=admin).json()
    assert rep["owed"]["count"] == 2 and rep["sales"]["count"] == 10
    with pytest.raises(SystemExit):
        cli.demo_data()  # refuses to run on a database that already has data


def test_create_user_command(client, monkeypatch):
    from app import cli, main
    from app.db import SessionLocal
    from app.models import User
    monkeypatch.setattr(main, "init_db", main.seed_counters)
    answers = iter(["till2", "cashier"])
    monkeypatch.setattr("builtins.input", lambda _="": next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _="": "Cashier12345pw")
    cli.create_user()
    with SessionLocal() as db:
        u = db.query(User).filter_by(username="till2").one()
        assert u.role == "cashier"
    assert client.post("/auth/login", json={"username": "till2", "password": "Cashier12345pw"}).status_code == 200
