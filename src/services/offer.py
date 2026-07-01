import asyncio
import hashlib
import json
import logging
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.llm import cache
from src.llm.client import TEXT_MODEL, client
from src.llm.extractors.gemini import GeminiDisclosureExtractor
from src.llm.prompts.contract import CONTRACT_EXTRACTION_PROMPT_VERSION, ContractExtraction
from src.llm.prompts.explanation import (
    EXPLANATION_PROMPT_VERSION,
    EXPLANATION_SYSTEM_PROMPT,
    OfferExplanation,
)
from src.llm.prompts.loan_proof import LOAN_PROOF_EXTRACTION_PROMPT_VERSION, LoanProofExtraction
from src.models.document import Document
from src.models.enums import FinancingType
from src.models.offer import Offer
from src.models.property import Property
from src.scoring import RUBRIC_VERSION, ScoredOffer, score_offer
from src.services import pool_cache
from src.services.disclosure import get_extractor
from src.storage import save_pdf

logger = logging.getLogger(__name__)

_NUM_TOLERANCE = 0.005  # 0.5% — absorbs OCR rounding on numeric fields

# Extraction fields tracked for the missing_fields audit list.
_CONTRACT_TRACKED = [
    "offer_price", "down_payment_amount", "down_payment_pct",
    "loan_amount_required", "financing_type", "closing_timeline_days",
]
_LOAN_TRACKED = ["loan_amount", "purchase_price", "lender_name", "loan_status", "loan_type"]


class LLMError(Exception):
    """Both primary and fallback extraction failed for a required document."""


class OfferFormData(BaseModel):
    offer_price: float
    down_payment_pct: float
    financing: FinancingType
    contingency_inspection: bool = False
    contingency_appraisal: bool = False
    contingency_financing: bool = False
    closing_timeline_days: int
    escalation_active: bool = False
    escalation_increment: float | None = None
    escalation_cap: float | None = None
    buyer_agent_notes: str | None = None


# ---------- per-document extraction with provider fallback ----------

async def _extract_doc(kind: str, pdf_bytes: bytes, sha256: str) -> tuple[dict | None, str | None]:
    """Extract one document via the configured provider, falling back to Gemini.

    kind is "contract" or "loan_proof". Returns (extraction_dict | None,
    provider_name | None). (None, None) means both providers failed.
    """
    version = (
        CONTRACT_EXTRACTION_PROMPT_VERSION if kind == "contract" else LOAN_PROOF_EXTRACTION_PROMPT_VERSION
    )
    method = "extract_contract" if kind == "contract" else "extract_loan_proof"

    primary = get_extractor()
    primary_key = f"{kind}:{primary.provider_name}:{version}"
    cached = await cache.get_cached(sha256, primary_key)
    if cached is not None:
        return cached, primary.provider_name

    try:
        result = await getattr(primary, method)(pdf_bytes)
        data = result.model_dump()
        await cache.set_cached(sha256, primary_key, data)
        return data, primary.provider_name
    except Exception:
        logger.exception("Primary %s extraction failed for %s; falling back to gemini", kind, primary.provider_name)
        if not primary.provider_name.startswith("azure"):
            return None, None

    fallback = GeminiDisclosureExtractor()
    fallback_key = f"{kind}:{fallback.provider_name}:{version}"
    cached = await cache.get_cached(sha256, fallback_key)
    if cached is not None:
        return cached, fallback.provider_name
    try:
        result = await getattr(fallback, method)(pdf_bytes)
        data = result.model_dump()
        await cache.set_cached(sha256, fallback_key, data)
        return data, fallback.provider_name
    except Exception:
        logger.exception("Fallback gemini %s extraction also failed", kind)
        return None, None


# ---------- reconciliation (pure) ----------

def _num_conflict(form_val: float | None, ext_val: float | None) -> bool:
    if form_val is None or ext_val is None:
        return False
    denom = max(abs(form_val), 1.0)
    return abs(form_val - ext_val) / denom > _NUM_TOLERANCE


def _reconcile(
    form: OfferFormData,
    contract: dict | None,
    loan: dict | None,
) -> dict:
    """Form-wins reconciliation. Returns reconciled column values + conflicts +
    missing_fields. Pure: no DB, no I/O."""
    c = contract or {}
    loan_present = loan is not None
    loan_d = loan or {}
    conflicts: list[dict] = []

    def num_field(name: str, form_val, ext_val, source="contract"):
        if _num_conflict(form_val, ext_val):
            conflicts.append({
                "field": name, "form_value": form_val,
                "extracted_value": ext_val, "source": source,
            })

    def bool_field(name: str, form_val, ext_val, source="contract"):
        if ext_val is not None and form_val != ext_val:
            conflicts.append({
                "field": name, "form_value": form_val,
                "extracted_value": ext_val, "source": source,
            })

    # numeric (tolerance)
    num_field("offer_price", form.offer_price, c.get("offer_price"))
    num_field("down_payment_pct", form.down_payment_pct, c.get("down_payment_pct"))
    num_field("closing_timeline_days", form.closing_timeline_days, c.get("closing_timeline_days"))
    num_field("escalation_increment", form.escalation_increment, c.get("escalation_increment"))
    num_field("escalation_cap", form.escalation_cap, c.get("escalation_cap"))

    # boolean (strict)
    bool_field("contingency_inspection", form.contingency_inspection, c.get("contingency_inspection"))
    bool_field("contingency_appraisal", form.contingency_appraisal, c.get("contingency_appraisal"))
    bool_field("contingency_financing", form.contingency_financing, c.get("contingency_financing"))
    bool_field("escalation_active", form.escalation_active, c.get("escalation_active"))

    # financing: form vs contract, and cross-document contract vs loan
    form_fin = form.financing.value
    c_fin = c.get("financing_type")
    if c_fin and c_fin != form_fin:
        conflicts.append({"field": "financing", "form_value": form_fin, "extracted_value": c_fin, "source": "contract"})
    l_fin = loan_d.get("financing_type")
    if c_fin and l_fin and c_fin != l_fin:
        conflicts.append({"field": "financing_type", "form_value": c_fin, "extracted_value": l_fin, "source": "cross_document"})

    # reconciled column values (form wins; extraction fills the rest)
    values = {
        # buyer_name / buyer_contact / agent_name are extraction-only PII — the form
        # does not collect them, so there is nothing to compare against and no
        # conflict to log. Use whatever the contract extraction returned.
        "buyer_name": c.get("buyer_name"),
        "buyer_contact": c.get("buyer_contact"),
        "agent_name": c.get("agent_name"),
        "offer_price": form.offer_price,
        "earnest_money_deposit": c.get("earnest_money_deposit"),  # extraction-only, used by strength_score
        "down_payment_pct": form.down_payment_pct,
        "down_payment_amount": c.get("down_payment_amount"),
        "financing": form_fin,
        "contingency_inspection": form.contingency_inspection,
        "contingency_appraisal": form.contingency_appraisal,
        "contingency_financing": form.contingency_financing,
        "closing_timeline_days": form.closing_timeline_days,
        "escalation_clause": {
            "present": form.escalation_active,
            "increment": form.escalation_increment,
            "cap": form.escalation_cap,
        },
        "buyer_agent_notes": form.buyer_agent_notes or c.get("buyer_agent_notes"),
        # loan-proof-only fields (extraction is the only source)
        "loan_status": loan_d.get("loan_status"),
        "loan_amount": loan_d.get("loan_amount"),
        "lender_name": loan_d.get("lender_name") or c.get("lender_name"),
        "loan_financing_type": loan_d.get("financing_type") or loan_d.get("loan_type"),
    }

    missing_fields = [f for f in _CONTRACT_TRACKED if c.get(f) is None]
    if loan_present:
        missing_fields += [f for f in _LOAN_TRACKED if loan_d.get(f) is None]

    return {"values": values, "conflicts": conflicts, "missing_fields": missing_fields}


# ---------- explanation (Gemini, cached on a hash of the scored inputs) ----------

def _explanation_inputs_hash(scored: ScoredOffer, buyer_agent_notes: str | None) -> str:
    """SHA-256 of the scored inputs — the cache identity for the explanation call.

    Uses scores + full breakdown + buyer_agent_notes (not offer_id, which does not
    exist yet). Sorted-key JSON so logically identical inputs hash identically.
    """
    payload = {
        "scores": {
            "strength_score": scored.strength_score,
            "closing_probability": scored.closing_probability,
            "financing_strength": scored.financing_strength,
            "document_consistency": scored.document_consistency,
            "risk_level": scored.risk_level,
        },
        "breakdown": scored.score_breakdown,
        "buyer_agent_notes": buyer_agent_notes,
    }
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


async def generate_explanation(
    scored: ScoredOffer, buyer_agent_notes: str | None
) -> OfferExplanation | None:
    """Generate the seller-facing explanation prose via Gemini.

    Cached on a hash of the scored inputs so identical offers reuse the result and
    a failed offer insert never burns the call on retry. Returns None on LLM failure
    — the caller persists scores with explanation=NULL and logs; a later read can
    regenerate. Never raises.
    """
    inputs_hash = _explanation_inputs_hash(scored, buyer_agent_notes)
    cached = await cache.get_explanation(inputs_hash, RUBRIC_VERSION, EXPLANATION_PROMPT_VERSION)
    if cached is not None:
        return OfferExplanation(**cached)

    user_message = json.dumps(
        {
            "scores": {
                "strength_score": scored.strength_score,
                "closing_probability": scored.closing_probability,
                "financing_strength": scored.financing_strength,
                "document_consistency": scored.document_consistency,
            },
            "risk_level": scored.risk_level,
            "score_breakdown": scored.score_breakdown,
            "buyer_agent_notes": buyer_agent_notes,
        },
        default=str,
    )

    try:
        response = await client.aio.models.generate_content(
            model=TEXT_MODEL,
            contents=[user_message],
            config={
                "system_instruction": EXPLANATION_SYSTEM_PROMPT,
                "response_mime_type": "application/json",
                "response_schema": OfferExplanation,
                "temperature": 0,
            },
        )
    except Exception:
        logger.exception("Offer explanation generation failed; persisting scores without prose")
        return None

    explanation: OfferExplanation = response.parsed
    await cache.set_explanation(
        inputs_hash, RUBRIC_VERSION, EXPLANATION_PROMPT_VERSION, explanation.model_dump()
    )
    return explanation


# ---------- orchestrator ----------

# Fields that define offer identity. Same documents (matched by sha256 upstream)
# plus identical reconciled values = a true resubmit, not a new offer.
_OFFER_IDENTITY_FIELDS = (
    "buyer_name", "buyer_contact", "agent_name", "offer_price",
    "down_payment_pct", "down_payment_amount", "financing",
    "contingency_inspection", "contingency_appraisal", "contingency_financing",
    "closing_timeline_days", "escalation_clause", "buyer_agent_notes",
    "loan_status", "loan_amount", "lender_name", "loan_financing_type",
)


def _column_value_matches(db_val, new_val) -> bool:
    """Compare a persisted column to a reconciled value, treating Numeric columns
    (Decimal) and incoming floats as equal when numerically equal."""
    if isinstance(db_val, Decimal) and new_val is not None:
        return db_val == Decimal(str(new_val))
    return db_val == new_val


def _find_duplicate_offer(
    db: Session,
    property_id: UUID,
    contract_doc_id,
    loan_doc_id,
    values: dict,
) -> Offer | None:
    """Return an existing offer for this property whose documents and every
    reconciled field match `values` exactly (an idempotent resubmit). None if no
    such offer exists, in which case the caller persists a new one."""
    candidates = db.scalars(
        select(Offer).where(
            Offer.property_id == property_id,
            Offer.contract_doc_id == contract_doc_id,
            Offer.loan_doc_id == loan_doc_id,
        )
    ).all()
    for offer in candidates:
        if all(
            _column_value_matches(getattr(offer, f), values[f])
            for f in _OFFER_IDENTITY_FIELDS
        ):
            return offer
    return None


def _upsert_document(db: Session, doc_type: str, sha256: str, storage_uri: str, file_name: str) -> Document:
    existing = db.scalar(select(Document).where(Document.sha256 == sha256))
    if existing is not None:
        return existing
    doc = Document(doc_type=doc_type, file_name=file_name, storage_uri=storage_uri, sha256=sha256)
    db.add(doc)
    db.flush()
    return doc


async def process_offer(
    db: Session,
    property_id: UUID,
    form_data: OfferFormData,
    contract_bytes: bytes,
    contract_name: str,
    loan_proof_bytes: bytes | None,
    loan_proof_name: str | None,
) -> Offer:
    contract_sha, contract_uri = save_pdf(contract_bytes, contract_name)
    contract_doc = _upsert_document(db, "purchase_contract", contract_sha, contract_uri, contract_name)

    loan_doc = None
    loan_sha = None
    if loan_proof_bytes is not None:
        loan_sha, loan_uri = save_pdf(loan_proof_bytes, loan_proof_name or "loan_proof.pdf")
        loan_doc = _upsert_document(db, "loan_proof", loan_sha, loan_uri, loan_proof_name or "loan_proof.pdf")

    # Parallel extraction.
    tasks = [_extract_doc("contract", contract_bytes, contract_sha)]
    if loan_proof_bytes is not None:
        tasks.append(_extract_doc("loan_proof", loan_proof_bytes, loan_sha))
    results = await asyncio.gather(*tasks)

    contract_data, contract_provider = results[0]
    loan_data, loan_provider = (results[1] if loan_proof_bytes is not None else (None, None))

    failed_sources = []
    if contract_data is None:
        failed_sources.append("contract")
    if loan_proof_bytes is not None and loan_data is None:
        failed_sources.append("loan_proof")

    # Both required extractions failed -> caller maps to 502, nothing persisted.
    if contract_data is None and (loan_proof_bytes is None or loan_data is None):
        raise LLMError("all extractions failed")

    contract_doc.extracted_data = contract_data
    contract_doc.extraction_model = contract_provider
    if loan_doc is not None and loan_data is not None:
        loan_doc.extracted_data = loan_data
        loan_doc.extraction_model = loan_provider

    reconciled = _reconcile(form_data, contract_data, loan_data)
    missing = list(reconciled["missing_fields"])
    for src in failed_sources:
        tracked = _CONTRACT_TRACKED if src == "contract" else _LOAN_TRACKED
        missing += [f"{f}:extraction_failed" for f in tracked]

    extraction_metadata = {
        "contract_provider": contract_provider,
        "loan_proof_provider": loan_provider,
        "missing_fields": missing,
        "conflicts": reconciled["conflicts"],
        "failed_sources": failed_sources,
    }

    v = reconciled["values"]

    # Idempotent resubmit: same documents + identical reconciled fields already
    # persisted -> return that offer instead of duplicating it. Checked BEFORE
    # scoring/Gemini so a resubmit costs no extra LLM call.
    duplicate = _find_duplicate_offer(
        db, property_id, contract_doc.id, loan_doc.id if loan_doc is not None else None, v
    )
    if duplicate is not None:
        return duplicate

    # Step 7: deterministic rubric scoring. The scorer needs the raw extraction dicts
    # (loan_proof for rate-lock / consistency checks, contract for cross-doc compares)
    # plus a flat escalation_active flag alongside the reconciled column values.
    scoring_input = dict(v)
    scoring_input["escalation_active"] = v["escalation_clause"]["present"]
    scoring_input["contract_extraction"] = contract_data
    scoring_input["loan_proof_extraction"] = loan_data
    scored = score_offer(scoring_input, extraction_metadata)

    # Step 8: explanation prose (Gemini, cached on a hash of the scored inputs).
    # Called BEFORE persist so a failed insert does not burn the Gemini call on retry.
    explanation = await generate_explanation(
        scored, buyer_agent_notes=v["buyer_agent_notes"]
    )

    score_breakdown = scored.score_breakdown
    if explanation is not None:
        # Full structured explanation is queryable under this sub-key; the prose
        # summary alone lives in the offers.explanation column for cheap reads.
        score_breakdown["explanation_detail"] = explanation.model_dump()

    # Step 9: persist.
    offer = Offer(
        property_id=property_id,
        contract_doc_id=contract_doc.id,
        loan_doc_id=loan_doc.id if loan_doc is not None else None,
        status="submitted",
        buyer_name=v["buyer_name"],
        buyer_contact=v["buyer_contact"],
        agent_name=v["agent_name"],
        offer_price=v["offer_price"],
        down_payment_pct=v["down_payment_pct"],
        down_payment_amount=v["down_payment_amount"],
        financing=v["financing"],
        contingency_inspection=v["contingency_inspection"],
        contingency_appraisal=v["contingency_appraisal"],
        contingency_financing=v["contingency_financing"],
        closing_timeline_days=v["closing_timeline_days"],
        escalation_clause=v["escalation_clause"],
        buyer_agent_notes=v["buyer_agent_notes"],
        loan_status=v["loan_status"],
        loan_amount=v["loan_amount"],
        lender_name=v["lender_name"],
        loan_financing_type=v["loan_financing_type"],
        strength_score=scored.strength_score,
        closing_probability=scored.closing_probability,
        financing_strength=scored.financing_strength,
        risk_level=scored.risk_level,
        score_breakdown=score_breakdown,
        explanation=explanation.summary if explanation is not None else None,
    )
    db.add(offer)
    db.commit()
    db.refresh(offer)

    # Bust the pool cache for this property AFTER the row is committed, so the next
    # dashboard read recomputes a pool that includes this offer.
    await pool_cache.invalidate(property_id)
    return offer
