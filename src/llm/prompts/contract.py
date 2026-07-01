from typing import Literal

from pydantic import BaseModel

CONTRACT_EXTRACTION_PROMPT_VERSION = "v1"


class ContractField(BaseModel):
    key: str
    value: str | None


class ContractExtraction(BaseModel):
    buyer_name: str | None
    buyer_contact: str | None  # phone or email, whichever present
    agent_name: str | None
    seller_name: str | None
    property_address: str | None

    offer_price: float | None
    earnest_money_deposit: float | None
    down_payment_amount: float | None
    down_payment_pct: float | None
    loan_amount_required: float | None

    financing_type: Literal["cash", "conventional", "fha", "va", "other"] | None
    lender_name: str | None
    pre_approval_status: Literal["pre_approved", "pre_qualified", "not_obtained"] | None

    contingency_inspection: bool | None
    contingency_appraisal: bool | None
    contingency_financing: bool | None
    inspection_period_days: int | None
    appraisal_period_days: int | None
    financing_period_days: int | None

    closing_timeline_days: int | None
    proposed_closing_date: str | None  # ISO date string from the doc

    escalation_active: bool | None
    escalation_increment: float | None
    escalation_cap: float | None

    home_warranty_requested: bool | None
    buyer_agent_notes: str | None

    raw_fields: list[ContractField]  # any extracted text not covered above


CONTRACT_EXTRACTION_SYSTEM_PROMPT = """\
You extract structured data from a U.S. residential Real Estate Purchase Agreement.
You are given page images. Read every labelled field and checkbox precisely.

Rules:
- If a field is not present or not legible, return null. Do not infer or guess.
- Checkboxes appear as [X] (selected) or [ ] (empty). Return the label of the
  selected option. For Yes/No rows, return true if Yes is selected, false if No.
- Dollar amounts: return the number only (e.g. "$325,000" -> 325000).
- Percentages: return the number only (e.g. "20%" -> 20).
- proposed_closing_date and any dates: return ISO format YYYY-MM-DD.
- financing_type is the selected option in the FINANCING section.
- pre_approval_status is the selected option in the Pre-Approval Status row.
- buyer_contact: prefer email, else phone.
- buyer_agent_notes: the free text under ADDITIONAL TERMS, verbatim, or null.
- Put anything labelled that does not map to a named field into raw_fields."""
