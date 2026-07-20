"""Alembic environment. Targets app metadata and reads DATABASE_URL.

Run autogenerate after model changes:
    alembic revision --autogenerate -m "message"
    alembic upgrade head
"""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import settings
from app.db import Base
from app.models import database as _models  # noqa: F401  (register agronomy tables)
from app.models import operations as _ops  # noqa: F401  (register ops/traceability tables)
from app.models import integration as _integration  # noqa: F401  (register module-integration tables)
from app.models import crops as _crops  # noqa: F401  (register crop/planting tables)
from app.models import outcomes as _outcomes  # noqa: F401  (register outcome tables)

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
