"""Bounded, local parsing. Heuristic proposals are explicit, never model findings."""
import csv
import io
from pathlib import Path
import re
import zipfile

PARSER_VERSION = "atlas-local/1.0"
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLS = 40
MAX_TEXT = 500_000
SUFFIXES = {".csv", ".xlsx", ".pdf", ".txt", ".png", ".jpg", ".jpeg"}
ALIASES = {
    "title": {"control", "control name", "control description", "name", "description", "risk description"},
    "owner": {"owner", "control owner", "responsible", "responsible team"},
    "risk": {"risk", "risk rating", "severity", "inherent risk", "risk level"},
    "system": {"system", "application", "platform"},
    "product": {"product", "products"}, "journey": {"journey", "process", "business process"},
    "vendor": {"vendor", "vendor name", "lsp"}, "policy": {"policy", "policy name"},
    "data_elements": {"data elements", "data categories"},
    "exceptions": {"exception", "exceptions"}, "evidence": {"evidence", "evidence ref", "evidence reference"},
}


def validate_upload(filename, content):
    if not filename or len(filename) > 200 or "/" in filename or "\\" in filename:
        raise ValueError("Supply a simple filename of at most 200 characters")
    if Path(filename).suffix.lower() not in SUFFIXES:
        raise ValueError("Supported formats: CSV, XLSX, PDF, TXT, PNG and JPEG")
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Upload must be nonempty and at most 10 MiB")


def _header(value):
    return re.sub(r"\s+", " ", str(value or "").strip().lower().replace("_", " ").replace("-", " "))


def _records(rows, location, redactor):
    """Find a recognizable header in the first 20 rows; never silently drop data."""
    headers = None
    records = []
    scanned = 0
    for index, row in enumerate(rows, 1):
        scanned += 1
        if scanned > MAX_ROWS + 20:
            raise ValueError("Spreadsheet exceeds the 1,000-row intake limit")
        if len(row) > MAX_COLS:
            raise ValueError("Spreadsheet exceeds the 40-column limit")
        if headers is None:
            normalized = [_header(cell) for cell in row]
            if set(normalized) & ALIASES["title"]:
                nonempty = [h for h in normalized if h]
                if len(nonempty) != len(set(nonempty)):
                    raise ValueError("Duplicate column headers require correction before intake")
                headers = normalized
                for aliases in ALIASES.values():
                    if len(set(headers) & aliases) > 1:
                        raise ValueError("Ambiguous duplicate-meaning columns require correction")
            elif index >= 20:
                raise ValueError("Could not identify a control/name header in the first 20 rows")
            continue
        if not any(cell is not None and str(cell).strip() for cell in row):
            continue
        if any(not h and i < len(row) and row[i] is not None and str(row[i]).strip() for i, h in enumerate(headers)):
            raise ValueError("Nonempty data under an unnamed header requires correction")
        raw = {h: str(row[i] if i < len(row) and row[i] is not None else "").strip()
               for i, h in enumerate(headers) if h}
        if any(len(value) > 4000 for value in raw.values()):
            raise ValueError("A spreadsheet cell exceeds 4,000 characters")
        if any(cell is not None and str(cell).strip() for cell in row[len(headers):]):
            raise ValueError("Data exists beyond the header columns")
        formula = any(v.startswith(("=", "+", "@")) for v in raw.values())
        safe = {h: redactor.redact(v).redacted_text for h, v in raw.items()}
        fields = {key: next((safe[h] for h in headers if h in aliases), "") for key, aliases in ALIASES.items()}
        missing_title = not fields["title"]
        fields["title"] = fields["title"] or f"Unmapped row {index}"
        confidence = 0.85 if fields["owner"] and not missing_title else 0.45
        warnings = ["Column meanings inferred from headers; score is a heuristic, not calibrated accuracy"]
        if formula:
            confidence = 0.25
            warnings.append("Formula-like cells were not evaluated; review their literal text")
        if missing_title:
            warnings.append("Missing control title; human correction required")
        records.append({"fields": fields, "source": {**location, "row": index, "columns": safe},
                        "confidence": confidence, "warnings": warnings, "method": "header_heuristic"})
        if len(records) > MAX_ROWS:
            raise ValueError("More than 1,000 candidate mappings; split the upload")
    if not headers or not records:
        raise ValueError("No nonempty control records found")
    return records


def _paragraphs(text, source, redactor, *, method):
    records = []
    for paragraph in re.split(r"\n\s*\n", text):
        if not paragraph.strip():
            continue
        # Long blocks are rejected, not truncated or split into invented clauses.
        if len(paragraph) > 4000:
            raise ValueError("Text block exceeds 4,000 characters; split the document")
        safe = redactor.redact(paragraph.strip()).redacted_text
        records.append({"fields": {"title": safe[:150], "description": safe},
                        "source": {**source, "quote": safe}, "confidence": 0.35,
                        "warnings": ["Text block candidate only: no semantic clause or entity interpretation performed"],
                        "method": method})
    return records


def parse_document(filename, content, redactor):
    validate_upload(filename, content)
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        text = content.decode("utf-8-sig")
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
        return _records(csv.reader(io.StringIO(text), dialect), {"format": "csv"}, redactor)
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            infos = archive.infolist()
            if len(infos) > 1000 or sum(i.file_size for i in infos) > 30 * 1024 * 1024:
                raise ValueError("Workbook exceeds safe expanded-size limits")
            if any("vbaProject" in i.filename or "externalLinks/" in i.filename for i in infos):
                raise ValueError("Macro or external-link workbooks are not accepted")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if len(workbook.worksheets) > 10:
                raise ValueError("Workbook exceeds 10-sheet limit")
            records = []
            for sheet in workbook.worksheets:
                if sheet.sheet_state != "visible":
                    raise ValueError("Hidden worksheets require explicit cleanup before intake")
                sheet.reset_dimensions()  # Do not trust attacker-controlled worksheet dimensions.
                records.extend(_records(sheet.iter_rows(values_only=True), {"format": "xlsx", "sheet": sheet.title}, redactor))
                if len(records) > MAX_ROWS:
                    raise ValueError("Workbook exceeds 1,000 candidate mappings")
            return records
        finally:
            workbook.close()
    if suffix == ".txt":
        text = content.decode("utf-8-sig")
        if len(text) > MAX_TEXT:
            raise ValueError("Text exceeds 500,000 characters")
        return _paragraphs(text, {"format": "txt"}, redactor, method="text_paragraph")
    if suffix == ".pdf":
        import fitz
        from app.extract import extract_pdf
        with fitz.open(stream=content, filetype="pdf") as pdf:
            if len(pdf) > 20:
                raise ValueError("Atlas PDFs are limited to 20 pages per upload")
        pages, method, _, quality = extract_pdf(content)
        records = []
        with fitz.open(stream=content, filetype="pdf") as pdf:
            for page_number, text in pages:
                if quality[page_number - 1]["ocr_used"]:
                    records.extend(_paragraphs(text, {"format": "pdf", "page": page_number}, redactor, method=method))
                else:
                    for block in pdf[page_number - 1].get_text("blocks", sort=True):
                        if block[6] == 0:
                            records.extend(_paragraphs(block[4], {"format": "pdf", "page": page_number,
                                                                  "bbox": list(block[:4])}, redactor, method="pdf_layout_block"))
        if len(records) > MAX_ROWS:
            raise ValueError("PDF exceeds 1,000 text-block candidates")
        return records
    import pytesseract
    from PIL import Image
    with Image.open(io.BytesIO(content)) as image:
        if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Screenshot must be one frame and at most 12 megapixels")
        image.load()
        text = pytesseract.image_to_string(image, lang="eng", timeout=30)
    return _paragraphs(text, {"format": "image"}, redactor, method="tesseract_ocr_not_vision")
