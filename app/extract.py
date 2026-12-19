import io
import re
import unicodedata

import fitz

from app.config import settings
from app.security import MAX_PDF_BYTES

MAX_PDF_PAGES = 500
MAX_PIXMAP_PIXELS = 25_000_000  # ~5000 x 5000 px
OCR_TIMEOUT_SECONDS = 30


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\t\u00a0 ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf(content: bytes):
    if len(content) > MAX_PDF_BYTES:
        raise ValueError(f"PDF exceeds maximum allowed size ({MAX_PDF_BYTES} bytes)")

    with fitz.open(stream=content, filetype="pdf") as pdf:
        if pdf.is_encrypted:
            raise ValueError("Encrypted PDFs are not accepted")
        if len(pdf) > MAX_PDF_PAGES:
            raise ValueError(f"PDF exceeds maximum page count ({MAX_PDF_PAGES})")

        pages = []
        quality = []
        used_ocr = False
        for page_index, page in enumerate(pdf):
            text = page.get_text("text").strip()
            page_used_ocr = False
            if settings.ocr_enabled and len(text) < 30:
                try:
                    import pytesseract
                    from PIL import Image

                    Image.MAX_IMAGE_PIXELS = MAX_PIXMAP_PIXELS
                    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                    if pix.width * pix.height > MAX_PIXMAP_PIXELS:
                        raise ValueError(f"Page {page_index + 1} exceeds safe OCR pixel limit")
                    image = Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_text = pytesseract.image_to_string(
                        image, lang="eng", timeout=OCR_TIMEOUT_SECONDS
                    )
                    page_used_ocr = True
                    if len(ocr_text.strip()) > len(text):
                        text = ocr_text
                        used_ocr = True
                except Exception as exc:
                    raise RuntimeError(f"OCR was needed but Tesseract could not run: {exc}") from exc
            normalized = normalize(text)
            pages.append((page_index + 1, normalized))
            quality.append({
                "page_number": page_index + 1,
                "character_count": len(normalized),
                "ocr_used": page_used_ocr,
                "low_text": len(normalized) < 80,
            })
        return pages, ("pymupdf+tesseract" if used_ocr else "pymupdf"), len(pdf), quality


def make_chunks(pages, max_chars=1400):
    chunks = []
    full_text_parts = []
    offset = 0
    heading_re = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+|[A-Z][.)]\s+|CHAPTER\s+\w+)")
    for page_number, text in pages:
        if not text:
            continue
        full_text_parts.append(text)
        page_offset = 0
        for paragraph in re.split(r"\n\s*\n", text):
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            paragraph_start = text.find(paragraph, page_offset)
            if paragraph_start < 0:
                paragraph_start = page_offset
            page_offset = paragraph_start + len(paragraph)
            heading = paragraph[:500] if heading_re.match(paragraph) and len(paragraph) < 500 else None
            start = 0
            while start < len(paragraph):
                end = min(start + max_chars, len(paragraph))
                if end < len(paragraph):
                    boundary = paragraph.rfind(" ", start, end)
                    if boundary > start + max_chars // 2:
                        end = boundary
                content = paragraph[start:end].strip()
                if content:
                    chunks.append({
                        "page_number": page_number,
                        "section_heading": heading,
                        "content": content,
                        "char_start": offset + paragraph_start + start,
                        "char_end": offset + paragraph_start + end,
                    })
                start = end
        offset += len(text) + 2
    return "\n\n".join(full_text_parts), chunks
