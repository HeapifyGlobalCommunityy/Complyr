"""Atheris-compatible fuzzing harness for Complyr's PDF extraction pipeline.

Run on Linux CI with:
    pip install atheris
    python tests/fuzz_pdf_parser.py -atheris_runs=10000
"""
from __future__ import annotations

import sys


def test_one_input(data: bytes) -> None:
    from app.extract import extract_pdf

    try:
        extract_pdf(data)
    except (ValueError, RuntimeError):
        # Expected rejections: malformed PDF, encrypted PDF, size/page caps.
        pass


def main() -> None:
    try:
        import atheris
    except ImportError:
        print("atheris not installed; running deterministic sanity fuzz cases instead.")
        for sample in (b"", b"%PDF-1.7\n", b"\x00" * 2048, b"<html>captcha</html>"):
            test_one_input(sample)
        print("Sanity fuzz checks passed.")
        return

    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
