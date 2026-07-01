"""Read-time relative metrics over a property's offer pool.

Reads the DB, no LLM, no HTTP. Absolute scores (strength, closing_probability,
financing_strength, document_consistency) are precomputed at submit and read off
the row; everything here is relative to the current pool: rank, effective escalated
price, vs-top price gap, match score, market heat.
"""
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models.offer import Offer


@dataclass
class OfferWithRelativeMetrics:
    offer: Offer  # raw row
    rank: int  # 1-indexed
    effective_price: float  # offer_price with escalation applied
    vs_top_price_pct: float  # (effective_price - top_price) / top_price * 100
    match_score: int


@dataclass
class PoolMetrics:
    total_offers: int
    top_strength_score: int
    top_offer_price: float
    top_closing_probability: int
    market_heat: Literal["low", "moderate", "high"]
    offers: list[OfferWithRelativeMetrics]


def _escalation(offer: Offer) -> tuple[bool, float | None, float | None]:
    esc = offer.escalation_clause or {}
    return bool(esc.get("present")), esc.get("increment"), esc.get("cap")


def _effective_price(offer: Offer, all_offers: list[Offer]) -> float:
    """offer_price with escalation applied against the current pool.

    No escalation (inactive or missing increment/cap) -> raw offer_price. Otherwise,
    if a competing offer is priced higher, escalate to min(price + increment, cap);
    if this offer already leads on price, no escalation fires.
    """
    op = float(offer.offer_price)
    active, increment, cap = _escalation(offer)
    if not active or increment is None or cap is None:
        return op
    competing = [float(o.offer_price) for o in all_offers if o.id != offer.id]
    top_competing = max(competing) if competing else None
    if top_competing is not None and top_competing > op:
        return min(op + float(increment), float(cap))
    return op


def _rank_key(offer: Offer):
    # closing_probability DESC, then strength_score DESC, then submitted_at ASC.
    return (
        -(offer.closing_probability if offer.closing_probability is not None else -1),
        -(offer.strength_score if offer.strength_score is not None else -1),
        offer.submitted_at,
    )


def _market_heat(total: int) -> Literal["low", "moderate", "high"]:
    # In production this would weight offer arrival velocity and price spread.
    # Banded from count for this build.
    if total >= 5:
        return "high"
    if total >= 2:
        return "moderate"
    return "low"


def compute_pool_metrics(db: Session, property_id: UUID) -> PoolMetrics:
    offers = list(db.scalars(select(Offer).where(Offer.property_id == property_id)))
    total = len(offers)

    if not offers:
        return PoolMetrics(
            total_offers=0,
            top_strength_score=0,
            top_offer_price=0.0,
            top_closing_probability=0,
            market_heat=_market_heat(0),
            offers=[],
        )

    ranked = sorted(offers, key=_rank_key)

    # "Top" = the leading (rank-1) offer the dashboard surfaces. Its effective price
    # is the baseline for vs_top_price_pct, so the #1 offer reads 0.0; the summary
    # top_* fields mirror that same leading offer.
    leader = ranked[0]
    top_price = _effective_price(leader, offers)

    rel: list[OfferWithRelativeMetrics] = []
    for idx, offer in enumerate(ranked):
        rank = idx + 1
        eff = _effective_price(offer, offers)
        vs_top = round((eff - top_price) / top_price * 100, 2) if top_price else 0.0
        factor = max(0.5, 1.0 - 0.05 * (rank - 1))
        strength = offer.strength_score or 0
        match = round(strength * factor)
        rel.append(OfferWithRelativeMetrics(offer, rank, round(eff, 2), vs_top, match))

    return PoolMetrics(
        total_offers=total,
        top_strength_score=leader.strength_score or 0,
        top_offer_price=round(top_price, 2),
        top_closing_probability=leader.closing_probability or 0,
        market_heat=_market_heat(total),
        offers=rel,
    )


# ---------- serialization (JSON-safe dict for the pool cache) ----------

def _serialize_offer(rel: OfferWithRelativeMetrics) -> dict:
    o = rel.offer
    bd = o.score_breakdown or {}
    doc = (bd.get("document_consistency") or {}).get("score")
    active, _, _ = _escalation(o)
    return {
        "offer_id": str(o.id),
        "rank": rel.rank,
        "effective_price": rel.effective_price,
        "vs_top_price_pct": rel.vs_top_price_pct,
        "match_score": rel.match_score,
        "buyer_name": o.buyer_name,
        "buyer_contact": o.buyer_contact,
        "agent_name": o.agent_name,
        "offer_price": float(o.offer_price) if o.offer_price is not None else None,
        "down_payment_pct": float(o.down_payment_pct) if o.down_payment_pct is not None else None,
        "financing": o.financing,
        "contingency_inspection": o.contingency_inspection,
        "contingency_appraisal": o.contingency_appraisal,
        "contingency_financing": o.contingency_financing,
        "closing_timeline_days": o.closing_timeline_days,
        "escalation_active": active,
        "strength_score": o.strength_score,
        "closing_probability": o.closing_probability,
        "financing_strength": o.financing_strength,
        "document_consistency": doc,
        "risk_level": o.risk_level,
        "explanation_detail": bd.get("explanation_detail"),
        "submitted_at": o.submitted_at.isoformat() if o.submitted_at else None,
    }


def serialize_pool(pm: PoolMetrics) -> dict:
    return {
        "total_offers": pm.total_offers,
        "top_strength_score": pm.top_strength_score,
        "top_offer_price": pm.top_offer_price,
        "top_closing_probability": pm.top_closing_probability,
        "market_heat": pm.market_heat,
        "offers": [_serialize_offer(r) for r in pm.offers],
    }


# ---------- buyer-status competitive insight (deterministic, no LLM) ----------

def build_competitive_insight(offer: dict, pool: dict) -> str:
    """Deterministic insight string for the buyer-status view.

    Reads the already-computed risk_drivers from the offer's explanation_detail —
    no new LLM call. Keeps buyer and seller views consistent off one analysis.
    """
    rank = offer["rank"]
    total = pool["total_offers"]
    vs_top_pct = abs(offer["vs_top_price_pct"])
    detail = offer.get("explanation_detail") or {}
    risk_drivers = detail.get("risk_drivers") or []

    if rank == 1:
        return (
            f"You're the top-ranked offer out of {total}. Maintain financing readiness "
            f"and stay responsive to seller agent requests."
        )

    primary_concern = risk_drivers[0] if risk_drivers else "contingency exposure"

    if vs_top_pct < 2.0:
        gap_phrasing = f"within {vs_top_pct:.1f}% of the top offer"
    else:
        gap_phrasing = f"{vs_top_pct:.1f}% behind the top offer"

    return (
        f"You're ranked #{rank} of {total}, {gap_phrasing}. "
        f"Primary risk surfaced: {primary_concern}. "
        f"To improve competitiveness: reduce contingencies or strengthen financing position."
    )
