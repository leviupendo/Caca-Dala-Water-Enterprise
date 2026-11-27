from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.db import Base

ROOT = Path(__file__).resolve().parent.parent


def test_migrations_build_exactly_the_schema_the_models_describe(tmp_path):
    url = f"sqlite:///{tmp_path}/m.db"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert {"users", "products", "sales", "sale_lines", "audit_log", "alembic_version"} <= tables

    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    # If this fails, a model changed without a migration: run  alembic revision --autogenerate -m "what changed"
    assert diff == [], diff
