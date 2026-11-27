from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backup import DONE_ACTIONS, run_backup
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import AuditLog, Role, User
from app.security import require_roles

router = APIRouter(prefix="/backup", tags=["backup"])


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    return (name[:1] + "***@" + domain) if domain else "***"


@router.get("/status")
def status(_: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)):
    s = get_settings()
    last = db.execute(select(AuditLog).where(AuditLog.action.in_(DONE_ACTIONS + ("backup_failed",))).order_by(AuditLog.id.desc()).limit(1)).scalar_one_or_none()
    return {
        "email_configured": s.email_configured,
        "email_to": [_mask(e) for e in s.backup_recipients],
        "last": {"ts": last.ts, "action": last.action, "detail": last.detail} if last else None,
    }


@router.post("/run")
def run_now(user: User = Depends(require_roles(Role.ADMIN))):
    """Make a backup right now, save it, and email it if email is set up."""
    r = run_backup(SessionLocal, actor=user)
    return {**r, "emailed_to": [_mask(e) for e in r["emailed_to"]]}
