"""Step 4 end-to-end verification: submit the four engineered offers through the
full pipeline (extract -> reconcile -> score -> explain -> persist) and print the
resulting scores, breakdown, and explanation for manual inspection.

Run: .venv/bin/python -m scripts.verify_step4_offers
"""
import asyncio
import json
from uuid import UUID

from sqlalchemy import select

from src.db.base import SessionLocal
from src.models.enums import FinancingType
from src.models.property import Property
from src.services.offer import OfferFormData, process_offer

DOCS = "src/sample_docs"

OFFERS = [
    {
        "tag": "1 moderate (conventional)",
        "contract": "buyers contract-1.pdf",
        "loan": "loan-1.pdf",
        "form": dict(offer_price=325000, down_payment_pct=20.0, financing=FinancingType.conventional,
                     contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                     closing_timeline_days=30, escalation_active=True, escalation_increment=2500,
                     escalation_cap=345000, buyer_agent_notes="Buyer is relocating for work, flexible on possession date."),
    },
    {
        "tag": "2 cash",
        "contract": "buyers_contract-2.pdf",
        "loan": None,
        "form": dict(offer_price=318000, down_payment_pct=100.0, financing=FinancingType.cash,
                     contingency_inspection=False, contingency_appraisal=False, contingency_financing=False,
                     closing_timeline_days=21, escalation_active=False),
    },
    {
        "tag": "3 FHA loaded",
        "contract": "purchasecontract3.pdf",
        "loan": "loandoc3.pdf",
        "form": dict(offer_price=332000, down_payment_pct=3.5, financing=FinancingType.fha,
                     contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                     closing_timeline_days=60, escalation_active=True, escalation_increment=1000,
                     escalation_cap=340000),
    },
    {
        "tag": "4 strong conventional",
        "contract": "purchasecontract-4.pdf",
        "loan": "loan doc 4.pdf",
        "form": dict(offer_price=328500, down_payment_pct=30.0, financing=FinancingType.conventional,
                     contingency_inspection=True, contingency_appraisal=False, contingency_financing=False,
                     closing_timeline_days=35, escalation_active=False),
    },
]


def _read(name: str) -> bytes:
    with open(f"{DOCS}/{name}", "rb") as f:
        return f.read()


async def submit(db, property_id: UUID, spec: dict):
    contract_bytes = _read(spec["contract"])
    loan_bytes = _read(spec["loan"]) if spec["loan"] else None
    form = OfferFormData(**spec["form"])
    return await process_offer(db, property_id, form, contract_bytes, spec["contract"], loan_bytes, spec["loan"])


def dump(spec: dict, offer):
    bd = offer.score_breakdown
    print(f"\n========== OFFER {spec['tag']}  (id={offer.id}) ==========")
    print(f"financing_strength={offer.financing_strength}  document_consistency={bd['document_consistency']['score']}"
          f"  closing_probability={offer.closing_probability}  strength_score={offer.strength_score}"
          f"  risk_level={offer.risk_level}")
    for comp in ("financing_strength", "document_consistency", "closing_probability", "strength_score"):
        b = bd[comp]
        print(f"  [{comp}] base={b['base']['value']} ({b['base']['reason']})  flags={b['confidence_flags']}  clamp={b['clamp_applied']}")
        for a in b["adjustments"]:
            print(f"      {a['delta']:+d}  {a['reason']}")
    detail = bd.get("explanation_detail")
    if detail:
        print(f"  HEADLINE: {detail['headline']}")
        print(f"  SUMMARY:  {detail['summary']}")
        print(f"  STRENGTH: {detail['strength_drivers']}")
        print(f"  RISK:     {detail['risk_drivers']}")
        print(f"  REC:      {detail['recommendation']}")
    else:
        print("  explanation_detail MISSING (Gemini failed) — explanation column:", offer.explanation)


async def main():
    db = SessionLocal()
    try:
        prop = db.scalar(select(Property).limit(1))
        pid = prop.id
        print("Using property:", pid, prop.address)
        results = []
        for spec in OFFERS:
            offer = await submit(db, pid, spec)
            results.append((spec, offer))
            dump(spec, offer)

        # Cache-hit test: resubmit offer 1 identically; explanation should be byte-identical (cache hit).
        print("\n========== CACHE-HIT TEST (resubmit offer 1) ==========")
        spec1, off1 = OFFERS[0], results[0][1]
        off1b = await submit(db, pid, spec1)
        d_a = results[0][1].score_breakdown.get("explanation_detail")
        d_b = off1b.score_breakdown.get("explanation_detail")
        print("scores identical:", (off1.financing_strength, off1.closing_probability, off1.strength_score) ==
              (off1b.financing_strength, off1b.closing_probability, off1b.strength_score))
        print("explanation identical (cache hit):", d_a == d_b)
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
