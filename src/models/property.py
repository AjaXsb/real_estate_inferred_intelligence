import uuid
from datetime import datetime

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base


class Property(Base):
    __tablename__ = "properties"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    address: Mapped[str] = mapped_column(nullable=False)
    seller_name: Mapped[str | None]
    property_type: Mapped[str | None]
    year_built: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
