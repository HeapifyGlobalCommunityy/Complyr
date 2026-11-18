"""Import PDFs a user has downloaded manually from an RBI page."""

import argparse
from pathlib import Path

from app.crawler import Candidate, process_pdf_content
from app.db import init_db


def main():
    parser = argparse.ArgumentParser(description="Import a locally downloaded RBI PDF into Complyr.")
    parser.add_argument("pdf", help="Path to one PDF mounted into this container")
    parser.add_argument("--source-url", required=True, help="Original RBI URL for traceability")
    parser.add_argument("--title", required=True, help="Document title shown in the index")
    args = parser.parse_args()

    path = Path(args.pdf)
    if not path.is_file() or path.suffix.lower() != ".pdf":
        parser.error("The supplied path must point to an existing .pdf file")
    init_db()
    candidate = Candidate(
        url=args.source_url,
        title=args.title,
        source_name="manual_rbi_pdf",
        listing_url=args.source_url,
    )
    result = process_pdf_content(candidate, path.read_bytes(), "application/pdf")
    print(f"Import result: {result}; file: {path.name}")


if __name__ == "__main__":
    main()
