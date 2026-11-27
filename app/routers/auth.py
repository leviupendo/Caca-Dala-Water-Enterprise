from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.config import get_settings
from app.db import get_db
from app.models import Role, User
from app.ratelimit import limiter
from app.schemas import LoginIn, PasswordChange, TokenOut, UserCreate, UserOut, UserUpdate
from app.security import (
    DUMMY_HASH,
    client_ip,
    create_token,
    get_current_user,
    hash_password,
    require_roles,
    validate_password_strength,
    verify_password,
)
from app.timeutil import utcnow
from datetime import timedelta

router = APIRouter(prefix="/auth", tags=["auth"])

BAD_LOGIN = HTTPException(401, "Invalid credentials, or the account is locked or disabled")


@router.post("/login", response_model=TokenOut)
@limiter.limit("10/minute")
def login(request: Request, body: LoginIn, db: Session = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request)
    user = db.execute(select(User).where(User.username == body.username)).scalar_one_or_none()

    if user is None:
        verify_password(DUMMY_HASH, body.password)  # same cost whether or not the user exists
        write_audit(db, body.username, "login_failed", "user", "", {"reason": "unknown_user"}, ip)
        db.commit()
        raise BAD_LOGIN

    now = utcnow()
    if user.locked_until and user.locked_until > now:
        write_audit(db, user, "login_blocked", "user", user.id, {"reason": "locked"}, ip)
        db.commit()
        raise BAD_LOGIN

    if not user.is_active or not verify_password(user.password_hash, body.password):
        user.failed_attempts += 1
        detail = {"reason": "bad_password" if user.is_active else "disabled", "attempts": user.failed_attempts}
        if user.failed_attempts >= s.max_failed_logins:
            user.locked_until = now + timedelta(minutes=s.lockout_minutes)
            user.failed_attempts = 0
            detail["locked_for_minutes"] = s.lockout_minutes
        write_audit(db, user, "login_failed", "user", user.id, detail, ip)
        db.commit()
        raise BAD_LOGIN

    user.failed_attempts = 0
    user.locked_until = None
    token, expires_in = create_token(user)
    write_audit(db, user, "login_ok", "user", user.id, {}, ip)
    db.commit()
    return TokenOut(access_token=token, expires_in=expires_in, role=user.role)


@router.get("/info")
def info(_: User = Depends(get_current_user)):
    return {"business_name": get_settings().business_name}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post("/change-password", status_code=204)
def change_password(
    request: Request, body: PasswordChange, user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(400, "Current password is incorrect")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1  # signs out every existing session
    write_audit(db, user, "password_changed", "user", user.id, {}, client_ip(request))
    db.commit()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    request: Request, body: UserCreate, admin: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)
):
    try:
        validate_password_strength(body.password)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if db.execute(select(User).where(User.username == body.username)).scalar_one_or_none():
        raise HTTPException(409, "Username already exists")
    user = User(username=body.username, password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    db.flush()
    write_audit(db, admin, "user_created", "user", user.id, {"username": user.username, "role": user.role}, client_ip(request))
    db.commit()
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(_: User = Depends(require_roles(Role.ADMIN)), db: Session = Depends(get_db)):
    return db.execute(select(User).order_by(User.id)).scalars().all()


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    request: Request,
    body: UserUpdate,
    admin: User = Depends(require_roles(Role.ADMIN)),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    changes = {}
    if body.role is not None and body.role != user.role:
        if user.id == admin.id:
            raise HTTPException(400, "You cannot change your own role")
        user.role = body.role
        changes["role"] = body.role
        user.token_version += 1
    if body.is_active is not None and body.is_active != user.is_active:
        if user.id == admin.id:
            raise HTTPException(400, "You cannot disable your own account")
        user.is_active = body.is_active
        changes["is_active"] = body.is_active
        user.token_version += 1
    if body.password is not None:
        try:
            validate_password_strength(body.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        user.password_hash = hash_password(body.password)
        user.token_version += 1
        user.failed_attempts = 0
        user.locked_until = None
        changes["password"] = "reset"
    write_audit(db, admin, "user_updated", "user", user.id, changes, client_ip(request))
    db.commit()
    return user
