from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import get_settings

# Behind a reverse proxy, run uvicorn with --proxy-headers so the real client IP is used.
limiter = Limiter(key_func=get_remote_address, enabled=get_settings().rate_limit_enabled)
