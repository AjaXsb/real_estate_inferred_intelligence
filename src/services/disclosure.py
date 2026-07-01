import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config import settings
from src.llm import cache
from src.llm.client import TEXT_MODEL, client
from src.llm.extractors.azure import AzureDisclosureExtractor
from src.llm.extractors.base import DisclosureExtractor
from src.llm.extractors.gemini import GeminiDisclosureExtractor
from src.llm.prompts.disclosure import (
    DISCLOSURE_EXTRACTION_PROMPT_VERSION,
    DisclosureExtraction,
)
from src.llm.prompts.risk_summary import (
    RISK_SUMMARY_PROMPT_VERSION,
    RISK_SUMMARY_SYSTEM_PROMPT,
    PropertyIntelligenceOutput,
)
from src.models.document import Document
from src.models.intelligence import PropertyIntelligence
from src.models.property import Property
from src.storage import save_pdf

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when an LLM call fails after a retry. Carries no provider detail upward."""


def get_extractor() -> DisclosureExtractor:
    if settings.EXTRACTION_PROVIDER == "azure":
        return AzureDisclosureExtractor()
    return GeminiDisclosureExtractor()


async def _extract_with_fallback(file_bytes: bytes, sha256: str) -> tuple[dict, str]:
    """Extract via the configured provider, falling back to Gemini on failure.

    Returns (extraction_dict, provider_name_that_succeeded). The cache key embeds
    the provider so an Azure and a Gemini extraction of the same PDF cache apart.
    """
    primary = get_extractor()

    primary_key = f"disclosure:{primary.provider_name}:{DISCLOSURE_EXTRACTION_PROMPT_VERSION}"
    cached = await cache.get_cached(sha256, primary_key)
    if cached is not None:
        return cached, primary.provider_name

    try:
        result = await primary.extract_disclosure(file_bytes)
        extraction = result.model_dump()
        await cache.set_cached(sha256, primary_key, extraction)
        return extraction, primary.provider_name
    except Exception:
        logger.exception("Primary extractor %s failed; falling back to gemini", primary.provider_name)
        if not primary.provider_name.startswith("azure"):
            raise LLMError("extraction failed")

    fallback = GeminiDisclosureExtractor()
    fallback_key = f"disclosure:{fallback.provider_name}:{DISCLOSURE_EXTRACTION_PROMPT_VERSION}"
    cached = await cache.get_cached(sha256, fallback_key)
    if cached is not None:
        return cached, fallback.provider_name
    try:
        result = await fallback.extract_disclosure(file_bytes)
    except Exception as exc:
        logger.exception("Fallback extractor gemini also failed")
        raise LLMError("extraction failed") from exc
    extraction = result.model_dump()
    await cache.set_cached(sha256, fallback_key, extraction)
    return extraction, fallback.provider_name


async def _generate_with_one_retry(**kwargs):
    try:
        return await client.aio.models.generate_content(**kwargs)
    except Exception:
        logger.exception("LLM call failed, retrying once")
        try:
            return await client.aio.models.generate_content(**kwargs)
        except Exception as exc:
            logger.exception("LLM call failed after retry")
            raise LLMError(str(exc)) from exc


async def _classify_and_summarize(extraction: dict) -> dict:
    response = await _generate_with_one_retry(
        model=TEXT_MODEL,
        contents=[DisclosureExtraction(**extraction).model_dump_json()],
        config={
            "system_instruction": RISK_SUMMARY_SYSTEM_PROMPT,
            "response_mime_type": "application/json",
            "response_schema": PropertyIntelligenceOutput,
            "temperature": 0,
        },
    )
    result: PropertyIntelligenceOutput = response.parsed
    return result.model_dump()


def _upsert_document(db: Session, sha256: str, storage_uri: str, file_name: str) -> Document:
    existing = db.scalar(select(Document).where(Document.sha256 == sha256))
    if existing is not None:
        return existing
    doc = Document(
        doc_type="disclosure",
        file_name=file_name,
        storage_uri=storage_uri,
        sha256=sha256,
    )
    db.add(doc)
    db.flush()
    return doc


async def process_disclosure(
    db: Session, file_bytes: bytes, file_name: str
) -> tuple[Property, PropertyIntelligence]:
    sha256, storage_uri = save_pdf(file_bytes, file_name)
    doc = _upsert_document(db, sha256, storage_uri, file_name)

    # 1. Extraction via configured provider (+ runtime fallback to Gemini).
    extraction, used_provider = await _extract_with_fallback(file_bytes, sha256)

    doc.extracted_data = extraction
    # Record the provider that actually produced the extraction, not the configured
    # one — matters when the fallback fired.
    doc.extraction_model = used_provider

    # 2. Property row from extracted fields.
    prop = Property(
        address=extraction.get("property_address") or "UNKNOWN",
        seller_name=extraction.get("seller_name"),
        property_type=extraction.get("property_type"),
        year_built=extraction.get("year_built"),
    )
    db.add(prop)
    db.flush()

    # 3. Risk + summary (text, Gemini) — cache on (sha256, provider, prompt_version).
    # The provider is part of the key because the risk summary is a pure function
    # of the extraction; an Azure-derived summary must not be served for a
    # Gemini-derived extraction (or vice versa).
    intelligence_version = f"risk_summary:{used_provider}:{RISK_SUMMARY_PROMPT_VERSION}"
    intelligence = await cache.get_cached(sha256, intelligence_version)
    if intelligence is None:
        intelligence = await _classify_and_summarize(extraction)
        await cache.set_cached(sha256, intelligence_version, intelligence)

    pi = PropertyIntelligence(
        property_id=prop.id,
        disclosure_doc_id=doc.id,
        summary=intelligence["summary"],
        risks=intelligence["risks"],
        key_notes=intelligence["key_notes"],
        model=TEXT_MODEL,
    )
    db.add(pi)
    db.commit()
    db.refresh(prop)
    db.refresh(pi)
    return prop, pi
