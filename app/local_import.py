"""Import PDFs a user has downloaded manually from an RBI page."""

import argparse
import csv
from pathlib import Path
import sys

from app.crawler import Candidate, parse_date, process_pdf_content
from app.db import init_db
from app.security import MAX_PDF_BYTES, validate_rbi_url

INCOMING_DIR = Path("/incoming").resolve()


def resolve_incoming_file(filename: str, *, require_pdf=True) -> Path:
    requested = Path(filename)
    path = (requested if requested.is_absolute() else INCOMING_DIR / requested).resolve()
    try:
        path.relative_to(INCOMING_DIR)
    except ValueError as exc:
        raise ValueError(f"File must be inside {INCOMING_DIR}: {filename}") from exc
    if not path.is_file():
        raise ValueError(f"File does not exist: {filename}")
    if require_pdf and path.suffix.lower() != ".pdf":
        raise ValueError(f"File is not a PDF: {filename}")
    return path


def import_one(path: Path, source_url: str, title: str, publication_date=None):
    validated_url = validate_rbi_url(source_url, resolve_dns=False)
    size = path.stat().st_size
    if size == 0 or size > MAX_PDF_BYTES:
        raise ValueError(f"Invalid PDF size ({size} bytes): {path.name}")
    candidate = Candidate(
        url=validated_url,
        title=title.strip()[:1000],
        source_name="manual_rbi_pdf",
        listing_url=validated_url,
        publication_date=publication_date,
    )
    result = process_pdf_content(candidate, path.read_bytes(), "application/pdf")
    return result


def main():
    parser = argparse.ArgumentParser(description="Import a locally downloaded RBI PDF into Complyr.")
    parser.add_argument("pdf", nargs="?", help="One PDF path inside /incoming")
    parser.add_argument("--source-url", help="Original RBI URL for single-file import")
    parser.add_argument("--title", help="Document title for single-file import")
    parser.add_argument("--manifest", help="CSV inside /incoming with filename, source_url, title, and optional publication_date columns")
    args = parser.parse_args()

    if bool(args.pdf) == bool(args.manifest):
        parser.error("Provide exactly one PDF path or --manifest")
    if args.pdf and (not args.source_url or not args.title):
        parser.error("Single-file import requires both --source-url and --title")

    init_db()
    if args.pdf:
        try:
            path = resolve_incoming_file(args.pdf)
            result = import_one(path, args.source_url, args.title)
            print(f"Import result: {result}; file: {path.name}")
        except Exception as exc:
            print(f"Import failed: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        return

    try:
        manifest_path = resolve_incoming_file(args.manifest, require_pdf=False)
        if manifest_path.suffix.lower() != ".csv":
            parser.error("Manifest path must end in .csv")
    except ValueError as exc:
        parser.error(str(exc))
    counts = {"ingested": 0, "unchanged": 0, "metadata_updated": 0, "failed": 0}
    with manifest_path.open("r", encoding="utf-8-sig", newline="") as manifest_file:
        rows = csv.DictReader(manifest_file)
        required = {"filename", "source_url", "title"}
        if not rows.fieldnames or not required.issubset(set(rows.fieldnames)):
            parser.error("Manifest must include filename, source_url, and title columns")
        for row_number, row in enumerate(rows, start=2):
            try:
                path = resolve_incoming_file((row.get("filename") or "").strip())
                source_url = (row.get("source_url") or "").strip()
                title = (row.get("title") or "").strip()
                if not source_url or not title:
                    raise ValueError("source_url and title cannot be blank")
                result = import_one(path, source_url, title, parse_date(row.get("publication_date")))
                counts[result] += 1
                print(f"Row {row_number}: {path.name}: {result}")
            except Exception as exc:
                counts["failed"] += 1
                print(f"Row {row_number}: import failed: {exc}", file=sys.stderr)
    print(f"Import summary: {counts}")
    if counts["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
