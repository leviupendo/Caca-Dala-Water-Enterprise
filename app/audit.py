import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Counter, User
from app.timeutil import utcnow

GENESIS = "0" * 64


def _canon(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def _digest(prev: str, rec: AuditLog) -> str:
    raw = "|".join(
        [prev, rec.ts.isoformat(), str(rec.user_id), rec.username, rec.action, rec.entity, rec.entity_id, rec.detail, rec.ip]
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def lock_counter(db: Session, name: str) -> Counter:
    """Fetch a counter row with a row lock, creating it if needed.

    LOCK ORDER RULE: every request that writes takes lock_counter(db, "audit") before it touches any
    other row. All writers then queue up behind one lock instead of grabbing product, sale and counter
    rows in different orders, which is what causes PostgreSQL deadlocks. It costs nothing at this shop's
    volume. Never call a slow network service while holding it.
    """
    row = db.execute(select(Counter).where(Counter.name == name).with_for_update()).scalar_one_or_none()
    if row is None:
        row = Counter(name=name, value=0)
        db.add(row)
        db.flush()
    return row


def write_audit(
    db: Session,
    actor: User | str | None,
    action: str,
    entity: str = "",
    entity_id: str | int = "",
    detail: dict | None = None,
    ip: str = "",
) -> AuditLog:
    # Serialise writers so two concurrent requests cannot fork the chain.
    lock_counter(db, "audit")
    last = db.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).scalar_one_or_none()
    prev = last.hash if last else GENESIS
    if isinstance(actor, User):
        user_id, username = actor.id, actor.username
    else:
        user_id, username = None, (actor or "system")[:64]
    rec = AuditLog(
        ts=utcnow(),
        user_id=user_id,
        username=username,
        action=action,
        entity=entity,
        entity_id=str(entity_id),
        detail=_canon(detail or {}),
        ip=ip[:45],
        prev_hash=prev,
    )
    rec.hash = _digest(prev, rec)
    db.add(rec)
    db.flush()
    return rec


def verify_chain(db: Session) -> dict:
    prev = GENESIS
    count = 0
    for rec in db.execute(select(AuditLog).order_by(AuditLog.id)).scalars():
        count += 1
        if rec.prev_hash != prev or rec.hash != _digest(prev, rec):
            return {"ok": False, "checked": count, "first_bad_id": rec.id}
        prev = rec.hash
    return {"ok": True, "checked": count, "first_bad_id": None}
