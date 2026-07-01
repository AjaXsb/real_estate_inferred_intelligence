from typing import Literal

from pydantic import BaseModel

from src.llm.prompts.contract import ContractField

LOAN_PROOF_EXTRACTION_PROMPT_VERSION = "v1"


class LoanProofExtraction(BaseModel):
    borrower_name: str | None
    property_address: str | None  # may be blank or "TBD" — both valid
    lender_name: str | None
    loan_status: Literal["pre_approved", "pre_qualified", "not_obtained"] | None
    loan_amount: float | None  # nullable: sample letter blank
    purchase_price: float | None  # nullable: sample letter blank
    interest_rate_pct: float | None
    loan_type: str | None  # free text, e.g. "FHA 30-Year Fixed", "Conventional"
    financing_type: Literal["cash", "conventional", "fha", "va", "other"] | None
    issue_date: str | None
    raw_fields: list[ContractField]  # reuse ContractField shape


LOAN_PROOF_EXTRACTION_SYSTEM_PROMPT = """\
You extract structured data from a mortgage lender's pre-approval or
pre-qualification letter. You are given page images.

Rules:
- If a field is not present or blank, return null. Many fields in these letters
  are intentionally left blank — that is valid, return null, do not invent values.
- loan_status: "pre_approved" if the letter is a Pre-Approval, "pre_qualified" if
  a Pre-Qualification, else "not_obtained".
- loan_amount and purchase_price: number only, null if the line is blank.
- interest_rate_pct: number only (e.g. "6%" -> 6).
- financing_type: infer from the letter (FHA / Conventional / VA) if stated, else null.
- issue_date: ISO format YYYY-MM-DD.
- lender_name: the issuing lender (often appears with "(Lender)" or in the header).
- Put anything labelled that does not map to a named field into raw_fields."""
