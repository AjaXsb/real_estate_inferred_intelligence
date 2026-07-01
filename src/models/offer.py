import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Numeric, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base
from src.models.enums import financing_type_enum, offer_status_enum, risk_level_enum


class Offer(Base):
    __tablename__ = "offers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    contract_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id")
    )
    loan_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id")
    )
    status: Mapped[str] = mapped_column(offer_status_enum, nullable=False, server_default="submitted")

    # PII (anonymize flag strips these at read-time)
    buyer_name: Mapped[str | None]
    buyer_contact: Mapped[str | None]
    agent_name: Mapped[str | None]

    # from contract
    offer_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    down_payment_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    down_payment_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    financing: Mapped[str | None] = mapped_column(financing_type_enum)
    contingency_inspection: Mapped[bool | None]
    contingency_appraisal: Mapped[bool | None]
    contingency_financing: Mapped[bool | None]
    closing_timeline_days: Mapped[int | None]
    escalation_clause: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    buyer_agent_notes: Mapped[str | None]

    # from loan proof
    loan_status: Mapped[str | None]
    loan_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    lender_name: Mapped[str | None]
    loan_financing_type: Mapped[str | None]

    # absolute scores (nullable: offer can exist pre-scoring)
    strength_score: Mapped[int | None]
    closing_probability: Mapped[int | None]
    risk_level: Mapped[str | None] = mapped_column(risk_level_enum)
    financing_strength: Mapped[int | None]
    score_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    explanation: Mapped[str | None]

    submitted_at: Mapped[datetime] = mapped_column(server_default=func.now())
