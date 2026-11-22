from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db():
    from app import models  # noqa: F401
    from app.semantic_diff import models as semantic_diff_models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    # create_all does not add columns to tables created by earlier app versions.
    with engine.begin() as connection:
        connection.execute(text(
            "ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS page_quality JSONB"
        ))
