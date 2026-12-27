import os
from contextlib import contextmanager

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


_is_sqlite = settings.database_url.startswith("sqlite")
_engine_kwargs = {"pool_pre_ping": True}
if not _is_sqlite:
    _engine_kwargs.update(
        {
            "pool_size": int(os.getenv("DB_POOL_SIZE", "10")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "20")),
            "pool_timeout": int(os.getenv("DB_POOL_TIMEOUT", "30")),
            "pool_recycle": int(os.getenv("DB_POOL_RECYCLE", "1800")),
        }
    )

engine = create_engine(settings.database_url, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def set_tenant_context(session, tenant_id: str) -> None:
    """Bind ``app.tenant_id`` locally for the current PostgreSQL transaction (RLS enforcement).

    Safely no-ops on non-PostgreSQL engines (e.g. SQLite unit tests).
    """
    tid = (tenant_id or "").strip()
    if not tid:
        raise ValueError("tenant_id must be a non-empty string for RLS context")
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": tid})


@contextmanager
def tenant_session(tenant_id: str, session_factory=None):
    """Yield a SQLAlchemy session with PostgreSQL RLS ``app.tenant_id`` bound locally."""
    factory = session_factory or SessionLocal
    with factory() as session:
        set_tenant_context(session, tenant_id)
        yield session

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ALEMBIC_INI = os.path.join(_PROJECT_ROOT, "alembic.ini")


def init_db():
    """Run Alembic migrations to head (replaces create_all / ad-hoc ALTER TABLE)."""
    from app import models  # noqa: F401
    from app.atlas import models as atlas_models  # noqa: F401
    from app.obligation_graph import models as obligation_graph_models  # noqa: F401
    from app.semantic_diff import models as semantic_diff_models  # noqa: F401
    from regulatory import orm_models as regulatory_orm_models  # noqa: F401
    from app.market_standard import orm_models as market_standard_orm_models  # noqa: F401
    from app.assurance_portal import orm_models as assurance_portal_orm_models  # noqa: F401
    from app import alerts_dlq_orm  # noqa: F401
    from app.kyc import orm_models as kyc_orm_models  # noqa: F401

    if os.path.exists(_ALEMBIC_INI):
        alembic_cfg = Config(_ALEMBIC_INI)
        alembic_cfg.set_main_option("script_location", os.path.join(_PROJECT_ROOT, "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", settings.database_url)
        command.upgrade(alembic_cfg, "head")
    else:
        Base.metadata.create_all(bind=engine)
