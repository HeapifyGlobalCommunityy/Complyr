import argparse

from sqlalchemy import select

from app.db import SessionLocal, init_db
from app.extract import extract_pdf
from app.models import DocumentVersion
from app.storage import read_pdf


def main():
    parser = argparse.ArgumentParser(description="Add per-page extraction quality signals to existing PDF versions.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum versions to process; 0 means all")
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be zero or greater")

    init_db()
    with SessionLocal() as session:
        statement = select(DocumentVersion).where(DocumentVersion.page_quality.is_(None)).order_by(DocumentVersion.id)
        if args.limit:
            statement = statement.limit(args.limit)
        versions = session.scalars(statement).all()
        version_ids = [version.id for version in versions]

    succeeded = failed = 0
    for version_id in version_ids:
        try:
            with SessionLocal() as session:
                version = session.get(DocumentVersion, version_id)
                if version is None or version.page_quality is not None:
                    continue
                content = read_pdf(version.object_key)
                _, _, _, quality = extract_pdf(content)
                version.page_quality = quality
                session.commit()
                review_count = sum(bool(page["low_text"]) for page in quality)
                print(f"Version {version_id}: quality saved; {review_count} page(s) flagged")
                succeeded += 1
        except Exception as exc:
            print(f"Version {version_id}: failed: {exc}")
            failed += 1
    print({"updated": succeeded, "failed": failed})
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
