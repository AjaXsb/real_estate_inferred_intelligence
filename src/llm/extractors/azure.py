"""Azure Document Intelligence disclosure extractor (primary as of step 2.7).

Uses the prebuilt-layout model, which is purpose-built for form selection marks
(checkboxes) and reads them far more reliably than vision LLMs. The meaningful
work is the adapter that turns Azure's geometry-rich result into our flat
DisclosureExtraction schema by spatially pairing each selection mark with the
option label printed to its right.

Free-tier (F0) processes only 2 pages per request, so multi-page disclosures are
split into 2-page chunks, analyzed in parallel, and stitched by section number.
"""

import asyncio
import logging
import re

import fitz  # PyMuPDF
from azure.ai.documentintelligence.aio import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeDocumentRequest
from azure.core.credentials import AzureKeyCredential

from src.config import settings
from src.llm.extractors.text_parsers import parse_contract_text, parse_loan_proof_text
from src.llm.prompts.contract import ContractExtraction
from src.llm.prompts.disclosure import (
    DisclosureExtraction,
    DisclosureField,
    DisclosureSection,
)
from src.llm.prompts.loan_proof import LoanProofExtraction

logger = logging.getLogger(__name__)

# "1. OWNERSHIP", "2. WATER SUPPLY", "28. ADDITIONAL DISCLOSURES"
_SECTION_HEADER = re.compile(r"^\s*(\d{1,2})\.\s+([A-Z][A-Za-z0-9 /,&'().-]+)")
_OPTION_LABELS = {"yes", "no", "unknown", "n/a", "na"}
_F0_PAGES_PER_REQUEST = 2


# ---------- geometry helpers ----------

def _bbox(polygon: list[float]) -> tuple[float, float, float, float]:
    """(x_min, y_min, x_max, y_max) from a flattened [x0,y0,x1,y1,...] polygon."""
    xs = polygon[0::2]
    ys = polygon[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def _center(polygon: list[float]) -> tuple[float, float]:
    x0, y0, x1, y1 = _bbox(polygon)
    return (x0 + x1) / 2, (y0 + y1) / 2


def _same_row(cy_a: float, cy_b: float, tol: float = 0.12) -> bool:
    return abs(cy_a - cy_b) <= tol


# ---------- per-chunk adapter ----------

def _chunk_to_sections(result) -> tuple[list[DisclosureSection], dict]:
    """Adapt one AnalyzeResult (<=2 pages) into partial sections + top-level kv."""
    # Flatten words and selection marks across the chunk's pages, tagged with a
    # global-ish ordering key (page_number, y, x).
    words = []  # (page, cx, cy, x0, content)
    marks = []  # (page, cx, cy, x0, x1, state)
    headers = []  # (page, cy, section_number, title)

    for page in result.pages or []:
        pno = page.page_number
        for w in page.words or []:
            cx, cy = _center(w.polygon)
            x0 = _bbox(w.polygon)[0]
            words.append((pno, cx, cy, x0, w.content))
        for m in page.selection_marks or []:
            x0, y0, x1, y1 = _bbox(m.polygon)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            marks.append((pno, cx, cy, x0, x1, (m.state or "").lower()))

    for line in _all_lines(result):
        pno, cy, content = line
        mt = _SECTION_HEADER.match(content)
        if mt:
            headers.append((pno, cy, int(mt.group(1)), mt.group(2).strip()))

    headers.sort(key=lambda h: (h[0], h[1]))

    def section_of(pno: float, cy: float) -> int | None:
        # The active section is the last header at-or-before this position in
        # reading order (page, then y).
        current = None
        for hp, hy, num, _title in headers:
            if (hp, hy) <= (pno, cy):
                current = num
            else:
                break
        return current

    sections: dict[int, DisclosureSection] = {
        num: DisclosureSection(section_number=num, title=title, fields=[], notes=None)
        for _p, _y, num, title in headers
    }

    # Group selection marks into rows, pair each with the label word to its right.
    for pno, cx, cy, x0, x1, state in marks:
        sec_num = section_of(pno, cy)
        if sec_num is None:
            continue
        label = _label_right_of(words, pno, cy, x1)
        if label is None:
            continue
        # Key = text on the same row, left of the first checkbox in this row.
        key = _key_left_of_row(words, pno, cy, first_mark_x0=_row_first_mark_x0(marks, pno, cy, x0))
        if not key:
            continue
        sec = sections.get(sec_num)
        if sec is None:
            continue
        _record_option(sec, key, label, state == "selected")

    # Section notes: "Other Comments" free text.
    _attach_other_comments(result, sections, section_of)

    top_level = _key_value_map(result)
    top_level.update(_line_label_values(result))
    return list(sections.values()), top_level


def _all_lines(result):
    out = []
    for page in result.pages or []:
        for line in page.lines or []:
            _x0, _y0, _x1, y1 = _bbox(line.polygon)
            cy = (_bbox(line.polygon)[1] + y1) / 2
            out.append((page.page_number, cy, line.content))
    return out


def _label_right_of(words, pno, cy, mark_x1, max_gap: float = 0.9) -> str | None:
    """Nearest option-label word to the right of a checkbox on the same row."""
    best = None
    best_dx = max_gap
    for wp, wcx, wcy, wx0, content in words:
        if wp != pno or not _same_row(wcy, cy):
            continue
        dx = wx0 - mark_x1
        if 0 <= dx < best_dx and content.strip().lower().strip(".") in _OPTION_LABELS:
            best, best_dx = content.strip(), dx
    return best


def _row_first_mark_x0(marks, pno, cy, this_x0) -> float:
    xs = [mx0 for mp, _mcx, mcy, mx0, _mx1, _st in marks if mp == pno and _same_row(mcy, cy)]
    return min(xs) if xs else this_x0


def _key_left_of_row(words, pno, cy, first_mark_x0) -> str:
    parts = [
        (wx0, content)
        for wp, _wcx, wcy, wx0, content in words
        if wp == pno and _same_row(wcy, cy) and wx0 < first_mark_x0
    ]
    parts.sort(key=lambda p: p[0])
    return " ".join(c for _x, c in parts).strip()


def _record_option(sec: DisclosureSection, key: str, label: str, selected: bool) -> None:
    for f in sec.fields:
        if f.key == key:
            if selected:
                f.value = label
            return
    sec.fields.append(DisclosureField(key=key, value=label if selected else None))


def _attach_other_comments(result, sections, section_of) -> None:
    for para in getattr(result, "paragraphs", None) or []:
        content = (para.content or "").strip()
        if not content.lower().startswith("other comments"):
            continue
        br = (para.bounding_regions or [None])[0]
        if br is None:
            continue
        _x0, _y0, _x1, y1 = _bbox(br.polygon)
        cy = (_bbox(br.polygon)[1] + y1) / 2
        sec_num = section_of(br.page_number, cy)
        sec = sections.get(sec_num)
        if sec is None:
            continue
        text = content[len("other comments"):].lstrip(":. ").strip()
        sec.notes = text or None


def _key_value_map(result) -> dict[str, str]:
    out: dict[str, str] = {}
    for kv in getattr(result, "key_value_pairs", None) or []:
        if kv.key and kv.value:
            out[kv.key.content.strip()] = (kv.value.content or "").strip()
    return out


# prebuilt-layout does not emit key_value_pairs on the F0 tier, so the header
# fields come from "Label: value" lines instead. Whitelisted to avoid matching
# prose lines like "Notice to Seller: ...".
_TOP_LABELS = {"seller's name", "sellers name", "seller name", "property address", "property type", "year built"}


def _line_label_values(result) -> dict[str, str]:
    out: dict[str, str] = {}
    for _pno, _cy, content in _all_lines(result):
        if ":" not in content:
            continue
        label, _, value = content.partition(":")
        if label.strip().lower() in _TOP_LABELS and value.strip():
            out.setdefault(label.strip(), value.strip())
    return out


# ---------- merge across chunks ----------

def _merge_sections(chunks: list[list[DisclosureSection]]) -> list[DisclosureSection]:
    merged: dict[int, DisclosureSection] = {}
    for sections in chunks:
        for sec in sections:
            existing = merged.get(sec.section_number)
            if existing is None:
                merged[sec.section_number] = sec
                continue
            existing.fields.extend(sec.fields)
            existing.notes = existing.notes or sec.notes
    return [merged[n] for n in sorted(merged)]


def _top_level_fields(top_levels: list[dict]) -> dict:
    combined: dict[str, str] = {}
    for tl in top_levels:
        for k, v in tl.items():
            combined.setdefault(k, v)

    def find(*needles) -> str | None:
        for k, v in combined.items():
            kl = k.lower()
            if any(n in kl for n in needles):
                return v or None
        return None

    year = find("year built")
    try:
        year_built = int(re.sub(r"\D", "", year)) if year else None
    except ValueError:
        year_built = None

    return {
        "seller_name": find("seller"),
        "property_address": find("address", "property location"),
        "property_type": find("property type", "type of property"),
        "year_built": year_built,
    }


# ---------- PDF chunking ----------

def _split_into_chunks(pdf_bytes: bytes, pages_per_chunk: int = _F0_PAGES_PER_REQUEST) -> list[bytes]:
    chunks: list[bytes] = []
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        total = doc.page_count
        for start in range(0, total, pages_per_chunk):
            sub = fitz.open()
            sub.insert_pdf(doc, from_page=start, to_page=min(start + pages_per_chunk - 1, total - 1))
            chunks.append(sub.tobytes())
            sub.close()
    return chunks


def _marked_text(results: list) -> str:
    """Reading-order text with selection marks re-inserted inline as [X]/[ ].

    Azure extracts checked boxes as selection_mark objects, removing the bracket
    from the line text. To let the bracket-based text parser see selections, we
    interleave words and marks by geometry and cluster them into rows.
    """
    rows_out: list[str] = []
    for result in results:
        for page in result.pages or []:
            tokens: list[tuple[float, float, str]] = []
            for w in page.words or []:
                x0, y0, x1, y1 = _bbox(w.polygon)
                tokens.append(((y0 + y1) / 2, (x0 + x1) / 2, w.content))
            for m in page.selection_marks or []:
                x0, y0, x1, y1 = _bbox(m.polygon)
                mark = "[X]" if (m.state or "").lower() == "selected" else "[ ]"
                tokens.append(((y0 + y1) / 2, (x0 + x1) / 2, mark))
            tokens.sort(key=lambda t: (t[0], t[1]))

            rows: list[tuple[float, list[tuple[float, str]]]] = []
            for cy, cx, txt in tokens:
                if rows and abs(cy - rows[-1][0]) <= 0.15:
                    rows[-1][1].append((cx, txt))
                else:
                    rows.append((cy, [(cx, txt)]))
            for _cy, items in rows:
                items.sort(key=lambda p: p[0])
                rows_out.append(" ".join(t for _x, t in items))
    return "\n".join(rows_out)


class AzureDisclosureExtractor:
    provider_name = "azure-doc-intel-prebuilt-layout"

    def __init__(self) -> None:
        self._endpoint = settings.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT
        self._key = settings.AZURE_DOCUMENT_INTELLIGENCE_KEY

    async def _analyze_chunk(self, client: DocumentIntelligenceClient, chunk: bytes):
        poller = await client.begin_analyze_document(
            model_id="prebuilt-layout",
            body=AnalyzeDocumentRequest(bytes_source=chunk),
        )
        return await poller.result()

    async def _analyze_all_chunks(self, pdf_bytes: bytes):
        chunks = _split_into_chunks(pdf_bytes)
        async with DocumentIntelligenceClient(
            endpoint=self._endpoint, credential=AzureKeyCredential(self._key)
        ) as client:
            return await asyncio.gather(*(self._analyze_chunk(client, c) for c in chunks))

    async def extract_disclosure(self, pdf_bytes: bytes) -> DisclosureExtraction:
        results = await self._analyze_all_chunks(pdf_bytes)

        adapted = [_chunk_to_sections(r) for r in results]
        sections = _merge_sections([sec for sec, _tl in adapted])
        top = _top_level_fields([tl for _sec, tl in adapted])

        return DisclosureExtraction(
            seller_name=top["seller_name"],
            property_address=top["property_address"],
            property_type=top["property_type"],
            year_built=top["year_built"],
            sections=sections,
            signature_dates=[],
        )

    async def extract_contract(self, pdf_bytes: bytes) -> ContractExtraction:
        results = await self._analyze_all_chunks(pdf_bytes)
        return parse_contract_text(_marked_text(results))

    async def extract_loan_proof(self, pdf_bytes: bytes) -> LoanProofExtraction:
        results = await self._analyze_all_chunks(pdf_bytes)
        return parse_loan_proof_text(_marked_text(results))
