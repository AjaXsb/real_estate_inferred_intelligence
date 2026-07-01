import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base


class PropertyIntelligence(Base):
    __tablename__ = "property_intelligence"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), nullable=False
    )
    disclosure_doc_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id")
    )
    summary: Mapped[str] = mapped_column(nullable=False)
    risks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    key_notes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
