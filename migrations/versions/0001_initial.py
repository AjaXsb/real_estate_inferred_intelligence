"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-06-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


financing_type = postgresql.ENUM(
    "cash", "conventional", "fha", "va", "other", name="financing_type", create_type=False
)
risk_level = postgresql.ENUM("low", "moderate", "high", name="risk_level", create_type=False)
document_type = postgresql.ENUM(
    "disclosure", "purchase_contract", "loan_proof", name="document_type", create_type=False
)
offer_status = postgresql.ENUM(
    "submitted", "withdrawn", "accepted", "rejected", "countered", name="offer_status", create_type=False
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

    financing_type.create(op.get_bind(), checkfirst=False)
    risk_level.create(op.get_bind(), checkfirst=False)
    document_type.create(op.get_bind(), checkfirst=False)
    offer_status.create(op.get_bind(), checkfirst=False)

    op.create_table(
        "properties",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("seller_name", sa.Text()),
        sa.Column("property_type", sa.Text()),
        sa.Column("year_built", sa.Integer()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_table(
        "documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("doc_type", document_type, nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("storage_uri", sa.Text(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("ocr_text", sa.Text()),
        sa.Column("extracted_data", postgresql.JSONB()),
        sa.Column("extraction_model", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("documents_sha256_idx", "documents", ["sha256"])

    op.create_table(
        "property_intelligence",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column(
            "property_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("disclosure_doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("documents.id")),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("risks", postgresql.JSONB(), nullable=False),
        sa.Column("key_notes", postgresql.JSONB()),
        sa.Column("model", sa.Text()),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "property_intelligence_property_idx",
        "property_intelligence",
        ["property_id", sa.text("created_at DESC")],
    )

    op.create_table(
        "offers",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column(
            "property_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("properties.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("contract_doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("documents.id")),
        sa.Column("loan_doc_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("documents.id")),
        sa.Column("status", offer_status, server_default="submitted", nullable=False),
        # PII
        sa.Column("buyer_name", sa.Text()),
        sa.Column("buyer_contact", sa.Text()),
        sa.Column("agent_name", sa.Text()),
        # from contract
        sa.Column("offer_price", sa.Numeric(14, 2)),
        sa.Column("down_payment_pct", sa.Numeric(5, 2)),
        sa.Column("down_payment_amount", sa.Numeric(14, 2)),
        sa.Column("financing", financing_type),
        sa.Column("contingency_inspection", sa.Boolean()),
        sa.Column("contingency_appraisal", sa.Boolean()),
        sa.Column("contingency_financing", sa.Boolean()),
        sa.Column("closing_timeline_days", sa.Integer()),
        sa.Column("escalation_clause", postgresql.JSONB()),
        sa.Column("buyer_agent_notes", sa.Text()),
        # from loan proof
        sa.Column("loan_status", sa.Text()),
        sa.Column("loan_amount", sa.Numeric(14, 2)),
        sa.Column("lender_name", sa.Text()),
        sa.Column("loan_financing_type", sa.Text()),
        # absolute scores (nullable)
        sa.Column("strength_score", sa.Integer()),
        sa.Column("closing_probability", sa.Integer()),
        sa.Column("risk_level", risk_level),
        sa.Column("financing_strength", sa.Integer()),
        sa.Column("score_breakdown", postgresql.JSONB()),
        sa.Column("explanation", sa.Text()),
        sa.Column("submitted_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("offers_property_status_idx", "offers", ["property_id", "status"])
    op.create_index(
        "offers_property_submitted_idx",
        "offers",
        ["property_id", sa.text("submitted_at DESC")],
    )


def downgrade() -> None:
    op.drop_table("offers")
    op.drop_table("property_intelligence")
    op.drop_index("documents_sha256_idx", table_name="documents")
    op.drop_table("documents")
    op.drop_table("properties")

    offer_status.drop(op.get_bind(), checkfirst=False)
    document_type.drop(op.get_bind(), checkfirst=False)
    risk_level.drop(op.get_bind(), checkfirst=False)
    financing_type.drop(op.get_bind(), checkfirst=False)
