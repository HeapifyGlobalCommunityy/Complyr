"""
PDF and Regulatory Text Extractor
Extracts text from uploaded PDF files using pure Python decompression.
Segments regulatory documents into numbered clauses, extracts applicability conditions,
identifies exclusions/exceptions, and extracts obligations.
"""

import re
import zlib
from typing import List, Dict, Any, Tuple


class RegulatoryTextExtractor:
    """
    Parses PDF bytes or plain regulatory text, identifying clauses, applicability criteria,
    exceptions, and obligations with page tracking.
    """

    @staticmethod
    def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> Tuple[bool, str, List[Dict[str, Any]]]:
        """
        Extracts readable text from PDF bytes.
        Returns (success: bool, raw_text_or_error: str, pages: list of {page_number, text}).
        """
        if not pdf_bytes.startswith(b"%PDF"):
            return (False, "File is not a valid PDF document (missing %PDF signature).", [])

        pages: List[Dict[str, Any]] = []
        raw_text_parts: List[str] = []

        try:
            # Locate all streams in the PDF
            stream_regex = re.compile(rb"stream[\r\n]+(.*?)[\r\n]+endstream", re.DOTALL)
            streams = stream_regex.findall(pdf_bytes)

            page_number = 1
            current_page_text = []

            for stream_data in streams:
                decompressed = None
                # Try zlib FlateDecode decompression
                try:
                    decompressed = zlib.decompress(stream_data)
                except Exception:
                    # Might be uncompressed text stream
                    decompressed = stream_data

                if decompressed:
                    text_extracted = RegulatoryTextExtractor._extract_text_tokens(decompressed)
                    if text_extracted.strip():
                        current_page_text.append(text_extracted.strip())

                # Group into logical pages based on stream blocks
                if len(current_page_text) >= 2 or len(" ".join(current_page_text)) > 800:
                    page_content = "\n\n".join(current_page_text)
                    pages.append({"page_number": page_number, "text": page_content})
                    raw_text_parts.append(page_content)
                    current_page_text = []
                    page_number += 1

            if current_page_text:
                page_content = "\n\n".join(current_page_text)
                pages.append({"page_number": page_number, "text": page_content})
                raw_text_parts.append(page_content)

            full_text = "\n\n".join(raw_text_parts).strip()

            if not full_text:
                return (
                    False,
                    "Document text extraction yielded no readable text. The document may be a scanned image without an OCR layer.",
                    []
                )

            return (True, full_text, pages)

        except Exception as e:
            return (False, f"Error reading PDF content: {str(e)}", [])

    @staticmethod
    def _extract_text_tokens(stream_bytes: bytes) -> str:
        """Extracts characters from PDF Tj, TJ, and quote operators."""
        text_output = []
        # Match (string) Tj or [(str1) num (str2)] TJ
        tj_regex = re.compile(rb"\((.*?)\)\s*Tj", re.DOTALL)
        for match in tj_regex.finditer(stream_bytes):
            try:
                decoded = match.group(1).decode("latin-1", errors="ignore")
                text_output.append(decoded)
            except Exception:
                pass

        # Match array strings: [(text) 20 (more text)] TJ
        array_regex = re.compile(rb"\[(.*?)\]\s*TJ", re.DOTALL)
        for match in array_regex.finditer(stream_bytes):
            sub_strs = re.findall(rb"\((.*?)\)", match.group(1), re.DOTALL)
            line = "".join(s.decode("latin-1", errors="ignore") for s in sub_strs)
            if line:
                text_output.append(line)

        # Fallback for plain ASCII text streams
        if not text_output:
            try:
                decoded = stream_bytes.decode("utf-8", errors="ignore")
                words = [w for w in decoded.split() if w.isalnum() and len(w) > 1]
                if len(words) > 10:
                    text_output.append(" ".join(words))
            except Exception:
                pass

        return " ".join(text_output)

    @staticmethod
    def segment_text_into_clauses(
        raw_text: str,
        regulation_id: str = "REG-UPLOAD"
    ) -> List[Dict[str, Any]]:
        """
        Parses raw regulatory text into structured clauses with criteria, exceptions, and obligations.
        """
        clauses: List[Dict[str, Any]] = []

        # Split on common clause patterns: "Clause X.Y", "Section X", "1.1", "2.1", etc.
        clause_pattern = re.compile(
            r"(?:^|\n)(Clause\s+\d+(?:\.\d+)*|Section\s+\d+(?:\.\d+)*|\d+\.\d+(?:\.\d+)*)\s*[:\-–\.]?\s*([^\n]+)?",
            re.IGNORECASE
        )

        matches = list(clause_pattern.finditer(raw_text))

        if not matches:
            # Fallback: Segment by double newlines into logical paragraphs
            paragraphs = [p.strip() for p in raw_text.split("\n\n") if len(p.strip()) > 40]
            for i, p in enumerate(paragraphs):
                clause_id = f"{regulation_id}-C{i+1}"
                heading = p.split(".")[0][:60]
                analysis = RegulatoryTextExtractor.analyze_clause_text(p)
                clauses.append({
                    "clause_id": clause_id,
                    "clause_number": f"Paragraph {i+1}",
                    "heading": heading or f"Paragraph {i+1}",
                    "page_number": 1,
                    "text": p,
                    "criteria": analysis["criteria"],
                    "is_ambiguous": analysis["is_ambiguous"],
                    "ambiguity_reason": analysis["ambiguity_reason"],
                    "exceptions": analysis["exceptions"],
                    "obligations": analysis["obligations"]
                })
            return clauses

        for i, match in enumerate(matches):
            clause_num = match.group(1).strip()
            heading = (match.group(2) or "").strip()
            start_pos = match.end()
            end_pos = matches[i+1].start() if i+1 < len(matches) else len(raw_text)
            clause_body = raw_text[start_pos:end_pos].strip()

            if not heading and clause_body:
                heading = clause_body.split(".")[0][:60]

            full_clause_text = f"{heading}. {clause_body}".strip() if heading else clause_body
            if len(full_clause_text) < 15:
                continue

            analysis = RegulatoryTextExtractor.analyze_clause_text(full_clause_text)
            clause_id = f"{regulation_id}-C{i+1}"

            clauses.append({
                "clause_id": clause_id,
                "clause_number": clause_num,
                "heading": heading or f"Clause {clause_num}",
                "page_number": (i // 3) + 1,
                "text": full_clause_text,
                "criteria": analysis["criteria"],
                "is_ambiguous": analysis["is_ambiguous"],
                "ambiguity_reason": analysis["ambiguity_reason"],
                "exceptions": analysis["exceptions"],
                "obligations": analysis["obligations"]
            })

        return clauses

    @staticmethod
    def analyze_clause_text(text: str) -> Dict[str, Any]:
        """
        Analyzes clause text to detect applicability conditions, exclusions, and ambiguity.
        """
        lower = text.lower()
        criteria: Dict[str, Any] = {}
        exceptions: List[str] = []
        obligations: List[str] = []
        is_ambiguous = False
        ambiguity_reason = None

        # 1. Layer detection
        layers = []
        if "base layer" in lower or "nbfc-bl" in lower:
            layers.append("NBFC-BL")
        if "middle layer" in lower or "nbfc-ml" in lower:
            layers.append("NBFC-ML")
        if "upper layer" in lower or "nbfc-ul" in lower:
            layers.append("NBFC-UL")
        if "top layer" in lower or "nbfc-tl" in lower:
            layers.append("NBFC-TL")
        if layers:
            criteria["target_layers"] = layers

        # 2. Deposit status detection
        if "deposit-taking" in lower or "nbfc-d" in lower or "public deposit" in lower:
            if "non-deposit" in lower or "nbfc-nd" in lower:
                criteria["deposit_status"] = "ALL"
            else:
                criteria["deposit_status"] = "DEPOSIT_TAKING_ONLY"
        elif "non-deposit" in lower or "without accepting public deposits" in lower:
            criteria["deposit_status"] = "NON_DEPOSIT_ONLY"

        # 3. Asset size threshold detection (e.g. ₹1,000 crore or 1000 cr)
        asset_match = re.search(r"(?:asset size|assets?)\s*(?:of|exceeding|above|of at least)?\s*(?:(?:rs\.?|inr|₹)\s*)?([0-9,]+)\s*(?:crores?|cr)", lower)
        if asset_match:
            try:
                num = float(asset_match.group(1).replace(",", ""))
                criteria["min_asset_size_cr"] = num
            except ValueError:
                pass

        # 4. Digital lending & LSP
        if "digital lending" in lower or "dla" in lower or "mobile app" in lower:
            criteria["requires_digital_lending"] = True
        if "lending service provider" in lower or "lsp" in lower or "sourcing partner" in lower:
            criteria["requires_lsp_usage"] = True

        # 5. Product lines
        products = []
        for p in ["personal_loan", "gold_loan", "microfinance", "vehicle_loan", "housing_loan", "msme_loan", "instant_credit"]:
            clean_name = p.replace("_", " ")
            if clean_name in lower:
                products.append(p)
        if products:
            criteria["relevant_products"] = products

        # 6. Exceptions / Exclusions detection
        exc_match = re.search(r"(?:provided that|except that|shall not apply to|exempted from|excluding|carve-out)\s+([^.]+)", text, re.IGNORECASE)
        if exc_match:
            exceptions.append(exc_match.group(0).strip())

        # 7. Obligations detection (shall, must, mandate)
        obl_matches = re.findall(r"(?:shall|must|is mandated to|required to)\s+([^,;.]+)", text, re.IGNORECASE)
        for obl in obl_matches[:3]:
            obligations.append(obl.strip())

        # 8. Ambiguity detection
        ambiguous_indicators = [
            "significant growth", "as deemed appropriate", "may be specified later",
            "subject to final guidelines", "reasonable time", "provisional"
        ]
        for amb in ambiguous_indicators:
            if amb in lower:
                is_ambiguous = True
                ambiguity_reason = f"Contains undefined subjective condition: '{amb}'."
                break

        return {
            "criteria": criteria,
            "is_ambiguous": is_ambiguous,
            "ambiguity_reason": ambiguity_reason,
            "exceptions": exceptions,
            "obligations": obligations
        }
