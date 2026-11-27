import re
import uuid
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User
from app.timeutil import utcnow

_ph = PasswordHasher()
_bearer = HTTPBearer(auto_error=False)
# Used to burn the same time when the username does not exist (no user enumeration by timing).
DUMMY_HASH = _ph.hash("not-a-real-password-0")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def validate_password_strength(password: str) -> None:
    if len(password) < 10 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError("Password must be at least 10 characters with letters and digits")


def create_token(user: User) -> tuple[str, int]:
    s = get_settings()
    expires = timedelta(minutes=s.jwt_expire_minutes)
    now = utcnow()
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "tv": user.token_version,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + expires,
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256"), int(expires.total_seconds())


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)
) -> User:
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    if creds is None:
        raise unauthorized
    try:
        data = jwt.decode(creds.credentials, get_settings().jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.PyJWTError:
        raise unauthorized
    user = db.get(User, int(data["sub"]))
    # The role always comes from the database, never from the token, and revoked tokens fail here.
    if user is None or not user.is_active or data.get("tv") != user.token_version:
        raise unauthorized
    return user


def require_roles(*roles: str):
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")
        return user

    return dep


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""
