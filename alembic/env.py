from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import settings
from app.db import Base
from app import models  # noqa: F401
from app.atlas import models as atlas_models  # noqa: F401
from app.obligation_graph import models as obligation_graph_models  # noqa: F401
from app.semantic_diff import models as semantic_diff_models  # noqa: F401
from regulatory import orm_models as regulatory_orm_models  # noqa: F401
from app.market_standard import orm_models as market_standard_orm_models  # noqa: F401
from app.assurance_portal import orm_models as assurance_portal_orm_models  # noqa: F401
from app import alerts_dlq_orm  # noqa: F401
from app.kyc import orm_models as kyc_orm_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", settings.database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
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
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
