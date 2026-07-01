import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.db.base import get_db
from src.models.enums import FinancingType
from src.models.property import Property
from src.services.offer import LLMError, OfferFormData, process_offer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/properties", tags=["offers"])


def _require_pdf(file_bytes: bytes, what: str) -> None:
    if not file_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail=f"{what} is not a PDF.")


@router.post("/{property_id}/offers", status_code=201)
async def submit_offer(
    property_id: UUID,
    contract: UploadFile = File(...),
    loan_proof: UploadFile | None = File(None),
    offer_price: float = Form(...),
    down_payment_pct: float = Form(...),
    financing: FinancingType = Form(...),
    contingency_inspection: bool = Form(False),
    contingency_appraisal: bool = Form(False),
    contingency_financing: bool = Form(False),
    closing_timeline_days: int = Form(...),
    escalation_active: bool = Form(False),
    escalation_increment: float | None = Form(None),
    escalation_cap: float | None = Form(None),
    buyer_agent_notes: str | None = Form(None),
    db: Session = Depends(get_db),
) -> dict:
    # 1. Property must exist.
    prop = db.scalar(select(Property).where(Property.id == property_id))
    if prop is None:
        raise HTTPException(status_code=404, detail="Property not found.")

    # 2. Read + magic-byte-check the contract (always required).
    contract_bytes = await contract.read()
    _require_pdf(contract_bytes, "Purchase contract")

    # 3. Loan proof: required for financed offers, ignored (with warning) for cash.
    is_cash = financing == FinancingType.cash
    loan_proof_bytes: bytes | None = None
    loan_proof_name: str | None = None
    if loan_proof is not None:
        if is_cash:
            logger.warning("Cash offer for property %s included a loan proof; ignoring it.", property_id)
        else:
            loan_proof_bytes = await loan_proof.read()
            _require_pdf(loan_proof_bytes, "Loan proof")
            loan_proof_name = loan_proof.filename or "loan_proof.pdf"
    elif not is_cash:
        raise HTTPException(status_code=400, detail="A loan proof PDF is required for financed offers.")

    # 4. Escalation consistency: active <-> increment & cap present together.
    if escalation_active:
        if escalation_increment is None or escalation_cap is None:
            raise HTTPException(
                status_code=400,
                detail="An active escalation clause requires both an increment and a cap.",
            )
    elif escalation_increment is not None or escalation_cap is not None:
        raise HTTPException(
            status_code=400,
            detail="Escalation increment/cap provided but escalation is not active.",
        )

    form_data = OfferFormData(
        offer_price=offer_price,
        down_payment_pct=down_payment_pct,
        financing=financing,
        contingency_inspection=contingency_inspection,
        contingency_appraisal=contingency_appraisal,
        contingency_financing=contingency_financing,
        closing_timeline_days=closing_timeline_days,
        escalation_active=escalation_active,
        escalation_increment=escalation_increment,
        escalation_cap=escalation_cap,
        buyer_agent_notes=buyer_agent_notes,
    )

    try:
        offer = await process_offer(
            db,
            property_id,
            form_data,
            contract_bytes,
            contract.filename or "contract.pdf",
            loan_proof_bytes,
            loan_proof_name,
        )
    except LLMError:
        raise HTTPException(status_code=502, detail="Offer document analysis failed. Please retry.")

    breakdown = offer.score_breakdown
    extraction = breakdown["extraction"]
    detail = breakdown.get("explanation_detail")
    return {
        "offer_id": str(offer.id),
        "property_id": str(offer.property_id),
        "status": offer.status,
        "extracted": {
            "contract_doc_id": str(offer.contract_doc_id) if offer.contract_doc_id else None,
            "loan_doc_id": str(offer.loan_doc_id) if offer.loan_doc_id else None,
            "extraction_providers": {
                "contract": extraction["contract_provider"],
                "loan_proof": extraction["loan_proof_provider"],
            },
            "missing_fields": extraction["missing_fields"],
            "conflicts": extraction["conflicts"],
        },
        "offer_summary": {
            "buyer_name": offer.buyer_name,
            "offer_price": float(offer.offer_price) if offer.offer_price is not None else None,
            "financing": offer.financing,
            "contingencies": {
                "inspection": offer.contingency_inspection,
                "appraisal": offer.contingency_appraisal,
                "financing": offer.contingency_financing,
            },
            "closing_timeline_days": offer.closing_timeline_days,
        },
        "scoring": {
            "strength_score": offer.strength_score,
            "closing_probability": offer.closing_probability,
            "financing_strength": offer.financing_strength,
            "document_consistency": breakdown["document_consistency"]["score"],
            "risk_level": offer.risk_level,
        },
        "explanation": detail,
    }
