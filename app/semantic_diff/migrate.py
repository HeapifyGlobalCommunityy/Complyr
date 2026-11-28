"""Idempotent migration of existing semantic diff text columns.

Run: python -m app.semantic_diff.migrate
"""
from sqlalchemy import text
from app.db import engine


def migrate():
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE semantic_diff_items "
                                "ALTER COLUMN clause_reference TYPE TEXT, "
                                "ALTER COLUMN title TYPE TEXT"))


if __name__ == "__main__":
    migrate()
    print("Semantic diff text-column migration completed.")
