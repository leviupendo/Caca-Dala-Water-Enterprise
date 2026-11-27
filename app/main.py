import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.audit import lock_counter
from app.config import get_settings
from app.db import SessionLocal
from app.ratelimit import limiter
from app.routers import auth, backup, expenses, products, reports, sales

log = logging.getLogger("water")
settings = get_settings()


def run_migrations() -> None:
    """Bring the database up to the latest schema (creates it on a brand new install)."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(Path(__file__).resolve().parent.parent / "alembic.ini")), "head")


def seed_counters() -> None:
    with SessionLocal() as db:
        lock_counter(db, "invoice")
        lock_counter(db, "audit")
        db.commit()


def init_db() -> None:
    run_migrations()
    seed_counters()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.assert_safe_for_environment()
    if settings.auto_migrate:
        run_migrations()
    seed_counters()
    scheduler = None
    if settings.scheduler_enabled:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger

        from app.timeutil import EAT
        from app.worker import catch_up_backup, daily_close, weekly_backup

        scheduler = BackgroundScheduler(timezone=EAT)
        scheduler.add_job(daily_close, CronTrigger(hour=23, minute=55, timezone=EAT), args=[SessionLocal], id="daily_close")
        # Every Sunday evening: save a backup and email it.
        scheduler.add_job(weekly_backup, CronTrigger(day_of_week="sun", hour=20, minute=0, timezone=EAT), args=[SessionLocal],
                          id="weekly_backup", misfire_grace_time=6 * 3600, coalesce=True)
        # The shop computer may have been off on Sunday: two minutes after start-up, make one if the last is over a week old.
        from datetime import datetime, timedelta

        scheduler.add_job(catch_up_backup, "date", run_date=datetime.now(EAT) + timedelta(minutes=2), args=[SessionLocal], id="backup_catch_up")
        scheduler.start()
        log.info("Scheduler started")
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title=f"{settings.business_name} - Water Sales",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

if settings.cors_list:
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_list, allow_methods=["GET", "POST", "PATCH"],
        allow_headers=["Authorization", "Content-Type"], allow_credentials=False,
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    if request.url.path.startswith("/ui"):
        # The front end loads nothing from outside this server, so say so to the browser.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
    if settings.is_production:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


@app.get("/health", tags=["health"])
def health():
    return {"status": "ok"}


for r in (auth.router, products.router, sales.router, expenses.router, backup.router, reports.router):
    app.include_router(r)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/")


app.mount("/ui", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")
