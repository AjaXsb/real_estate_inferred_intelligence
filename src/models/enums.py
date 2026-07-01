import enum

from sqlalchemy.dialects.postgresql import ENUM


class FinancingType(str, enum.Enum):
    cash = "cash"
    conventional = "conventional"
    fha = "fha"
    va = "va"
    other = "other"


class RiskLevel(str, enum.Enum):
    low = "low"
    moderate = "moderate"
    high = "high"


class DocumentType(str, enum.Enum):
    disclosure = "disclosure"
    purchase_contract = "purchase_contract"
    loan_proof = "loan_proof"


class OfferStatus(str, enum.Enum):
    submitted = "submitted"
    withdrawn = "withdrawn"
    accepted = "accepted"
    rejected = "rejected"
    countered = "countered"


# create_type=False: the Alembic migration creates these enum types explicitly.
financing_type_enum = ENUM(
    FinancingType, name="financing_type", create_type=False, values_callable=lambda e: [m.value for m in e]
)
risk_level_enum = ENUM(
    RiskLevel, name="risk_level", create_type=False, values_callable=lambda e: [m.value for m in e]
)
document_type_enum = ENUM(
    DocumentType, name="document_type", create_type=False, values_callable=lambda e: [m.value for m in e]
)
offer_status_enum = ENUM(
    OfferStatus, name="offer_status", create_type=False, values_callable=lambda e: [m.value for m in e]
)
