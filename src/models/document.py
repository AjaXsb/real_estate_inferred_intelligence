import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base
from src.models.enums import document_type_enum


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    doc_type: Mapped[str] = mapped_column(document_type_enum, nullable=False)
    file_name: Mapped[str] = mapped_column(nullable=False)
    storage_uri: Mapped[str] = mapped_column(nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ocr_text: Mapped[str | None]
    extracted_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    extraction_model: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
