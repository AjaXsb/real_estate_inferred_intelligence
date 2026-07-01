import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.db.base import get_db
from src.models.intelligence import PropertyIntelligence
from src.models.offer import Offer
from src.models.property import Property
from src.services import pool_cache
from src.services.disclosure import LLMError, process_disclosure
from src.services.pool_metrics import build_competitive_insight, compute_pool_metrics, serialize_pool

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/properties", tags=["properties"])

_PII_FIELDS = ("buyer_name", "buyer_contact", "agent_name")


async def _pool_dict(db: Session, property_id: UUID) -> dict:
    """Cached serialized pool metrics; computes + caches on miss."""
    cached = await pool_cache.get_cached(property_id)
    if cached is not None:
        logger.info("pool_metrics cache hit for %s", property_id)
        return cached
    logger.info("pool_metrics cache miss for %s — computing", property_id)
    payload = serialize_pool(compute_pool_metrics(db, property_id))
    await pool_cache.set_cached(property_id, payload)
    return payload


@router.post("")
async def submit_disclosure(
    disclosure: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
    file_bytes = await disclosure.read()
    if not file_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a PDF.")

    try:
        prop, intelligence = await process_disclosure(
            db, file_bytes, disclosure.filename or "disclosure.pdf"
        )
    except LLMError:
        raise HTTPException(status_code=502, detail="Document analysis failed. Please retry.")

    return {
        "property_id": str(prop.id),
        "address": prop.address,
        "seller_name": prop.seller_name,
        "intelligence": {
            "summary": intelligence.summary,
            "risks": intelligence.risks,
            "key_notes": intelligence.key_notes,
        },
        "disclosure_doc_id": str(intelligence.disclosure_doc_id),
    }


def _dashboard_offer(o: dict, anonymize: bool) -> dict:
    return {
        "offer_id": o["offer_id"],
        "rank": o["rank"],
        "buyer_name": None if anonymize else o["buyer_name"],
        "buyer_contact": None if anonymize else o["buyer_contact"],
        "agent_name": None if anonymize else o["agent_name"],
        "offer_price": o["offer_price"],
        "effective_price": o["effective_price"],
        "vs_top_price_pct": o["vs_top_price_pct"],
        "down_payment_pct": o["down_payment_pct"],
        "financing": o["financing"],
        "contingencies": {
            "inspection": o["contingency_inspection"],
            "appraisal": o["contingency_appraisal"],
            "financing": o["contingency_financing"],
        },
        "closing_timeline_days": o["closing_timeline_days"],
        "escalation_active": o["escalation_active"],
        "scoring": {
            "strength_score": o["strength_score"],
            "closing_probability": o["closing_probability"],
            "financing_strength": o["financing_strength"],
            "document_consistency": o["document_consistency"],
            "risk_level": o["risk_level"],
        },
        "explanation": o["explanation_detail"],
        "submitted_at": o["submitted_at"],
    }


@router.get("/{property_id}")
async def get_property_detail(property_id: UUID, db: Session = Depends(get_db)) -> dict:
    prop = db.get(Property, property_id)
    if prop is None:
        raise HTTPException(status_code=404, detail="Property not found.")

    intel = db.scalar(
        select(PropertyIntelligence)
        .where(PropertyIntelligence.property_id == property_id)
        .order_by(PropertyIntelligence.created_at.desc())
        .limit(1)
    )
    offer_count = db.scalar(
        select(func.count()).select_from(Offer).where(Offer.property_id == property_id)
    )

    return {
        "property_id": str(prop.id),
        "address": prop.address,
        "seller_name": prop.seller_name,
        "property_type": prop.property_type,
        "year_built": prop.year_built,
        "intelligence": (
            {"summary": intel.summary, "risks": intel.risks, "key_notes": intel.key_notes}
            if intel is not None
            else None
        ),
        "offer_count": offer_count or 0,
    }


@router.get("/{property_id}/offers")
async def get_seller_dashboard(
    property_id: UUID, anonymize: bool = False, db: Session = Depends(get_db)
) -> dict:
    if db.get(Property, property_id) is None:
        raise HTTPException(status_code=404, detail="Property not found.")

    pool = await _pool_dict(db, property_id)
    return {
        "property_id": str(property_id),
        "summary": {
            "total_offers": pool["total_offers"],
            "top_strength_score": pool["top_strength_score"],
            "top_offer_price": pool["top_offer_price"],
            "top_closing_probability": pool["top_closing_probability"],
            "market_heat": pool["market_heat"],
        },
        "offers": [_dashboard_offer(o, anonymize) for o in pool["offers"]],
    }


def _standing(rank: int, total: int, match_score: int) -> str:
    if rank == 1:
        return "top"
    if rank <= total / 2 and match_score >= 70:
        return "competitive"
    return "trailing"


def _closing_likelihood(closing_probability: int | None) -> str:
    cp = closing_probability or 0
    if cp >= 80:
        return "high"
    if cp >= 55:
        return "moderate"
    return "low"


@router.get("/{property_id}/offers/{offer_id}/status")
async def get_buyer_status(
    property_id: UUID, offer_id: UUID, db: Session = Depends(get_db)
) -> dict:
    offer = db.get(Offer, offer_id)
    if offer is None or offer.property_id != property_id:
        raise HTTPException(status_code=404, detail="Offer not found for this property.")

    pool = await _pool_dict(db, property_id)
    me = next((o for o in pool["offers"] if o["offer_id"] == str(offer_id)), None)
    if me is None:  # cache raced behind a fresh insert — recompute once
        pool = serialize_pool(compute_pool_metrics(db, property_id))
        await pool_cache.set_cached(property_id, pool)
        me = next(o for o in pool["offers"] if o["offer_id"] == str(offer_id))

    return {
        "offer_id": me["offer_id"],
        "property_id": str(property_id),
        "rank": me["rank"],
        "total_offers": pool["total_offers"],
        "match_score": me["match_score"],
        "standing": _standing(me["rank"], pool["total_offers"], me["match_score"]),
        "market_heat": pool["market_heat"],
        "closing_likelihood": _closing_likelihood(me["closing_probability"]),
        "your_offer": {
            "offer_price": me["offer_price"],
            "effective_price": me["effective_price"],
            "down_payment_pct": me["down_payment_pct"],
            "financing": me["financing"],
            "contingencies": {
                "inspection": me["contingency_inspection"],
                "appraisal": me["contingency_appraisal"],
                "financing": me["contingency_financing"],
            },
            "closing_timeline_days": me["closing_timeline_days"],
        },
        "competitive_insight": build_competitive_insight(me, pool),
    }
