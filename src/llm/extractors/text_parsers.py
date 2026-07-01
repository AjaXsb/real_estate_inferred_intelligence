"""Pure text -> Pydantic parsers for the ASCII-form contract and loan-proof PDFs.

These documents use "[X]"/"[ ]" checkboxes and "Label: value" lines. Azure's
prebuilt-layout extracts the checked boxes as separate selection_mark objects
(stripping the bracket from the line text), so the Azure extractor reconstructs a
"marked text" with [X]/[ ] re-inserted inline (see azure._marked_text) before
calling these parsers. Pure functions: text in, Pydantic out, no I/O.
"""

import re

from src.llm.prompts.contract import ContractExtraction, ContractField
from src.llm.prompts.loan_proof import LoanProofExtraction

_FINANCING_OPTIONS = {"cash", "conventional", "fha", "va", "other"}
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"], start=1)
}


# ---------- scalar helpers ----------

def _money(s: str | None) -> float | None:
    if not s:
        return None
    m = re.search(r"\$?\s*([\d][\d,]*(?:\.\d+)?)", s)
    return float(m.group(1).replace(",", "")) if m else None


def _pct(s: str | None) -> float | None:
    if not s:
        return None
    m = re.search(r"([\d]+(?:\.\d+)?)\s*%?", s)
    return float(m.group(1)) if m else None


def _int(s: str | None) -> int | None:
    if not s:
        return None
    m = re.search(r"(\d+)", s)
    return int(m.group(1)) if m else None


def _iso_date(s: str | None) -> str | None:
    if not s:
        return None
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        mm, dd, yy = m.groups()
        return f"{yy}-{int(mm):02d}-{int(dd):02d}"
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", s)
    if m:
        mon, dd, yy = m.groups()
        mi = _MONTHS.get(mon.lower())
        if mi:
            return f"{yy}-{mi:02d}-{int(dd):02d}"
    return None


def _after_label(text: str, label_regex: str) -> str | None:
    """Value after 'Label:' on the same line. Colon required (avoids matching
    header lines). A value that is itself another label (ends with ':') or empty
    is treated as a blank field -> None."""
    m = re.search(label_regex + r"\s*:\s*(.*)", text, re.IGNORECASE)
    if not m:
        return None
    val = m.group(1).strip()
    if not val or val.endswith(":"):
        return None
    return val


def _first_checked(window: str, allowed: set[str] | None = None) -> str | None:
    for state, label in re.findall(r"\[\s*([ xX]?)\s*\]\s*([A-Za-z][\w'\-/]*)", window):
        if state in ("x", "X") and (allowed is None or label.lower() in allowed):
            return label
    return None


def _yes_no(window: str) -> bool | None:
    label = _first_checked(window, allowed={"yes", "no"})
    if label is None:
        return None
    return label.lower() == "yes"


def _region(text: str, start: str, end: str | None) -> str:
    si = text.lower().find(start.lower())
    if si < 0:
        return ""
    si += len(start)
    if end:
        ei = text.lower().find(end.lower(), si)
        if ei >= 0:
            return text[si:ei]
    return text[si:]


def _raw_fields(lines: list[str]) -> list[ContractField]:
    out: list[ContractField] = []
    for ln in lines:
        m = re.match(r"\s*([A-Za-z][A-Za-z '()/]{1,38}?):\s*(.+)$", ln)
        if m and not m.group(2).strip().endswith(":"):
            out.append(ContractField(key=m.group(1).strip(), value=m.group(2).strip()))
    return out


def _status(label: str | None) -> str | None:
    if not label:
        return None
    low = label.lower()
    if "approved" in low:
        return "pre_approved"
    if "qualified" in low:
        return "pre_qualified"
    if "obtained" in low:
        return "not_obtained"
    return None


# ---------- contract ----------

def parse_contract_text(text: str) -> ContractExtraction:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    property_region = _region(text, "2. PROPERTY", "3.")
    fin_region = _region(text, "FINANCING", "Pre-Approval Status")
    status_region = _region(text, "Pre-Approval Status", "CONTINGENC")
    insp = _region(text, "Inspection Contingency", "Appraisal Contingency")
    appr = _region(text, "Appraisal Contingency", "Financing Contingency")
    finc = _region(text, "Financing Contingency", "Sale of Buyer")
    home_sale = _region(text, "Sale of Buyer", "CLOSING")
    esc = _region(text, "Escalation Active", "Increment Above")
    warranty = _region(text, "Home Warranty", "Buyer Agent Notes")

    financing_label = _first_checked(fin_region, allowed=_FINANCING_OPTIONS)
    contact = _after_label(text, r"Buyer'?s? Email") or _after_label(text, r"Buyer'?s? Phone")

    return ContractExtraction(
        buyer_name=_after_label(text, r"Buyer'?s? Name"),
        buyer_contact=contact,
        agent_name=_after_label(text, r"Buyer'?s? Agent"),
        seller_name=_after_label(text, r"Seller'?s? Name"),
        property_address=_after_label(property_region, r"Address"),
        offer_price=_money(_after_label(text, r"Purchase Price")),
        earnest_money_deposit=_money(_after_label(text, r"Earnest Money Deposit")),
        down_payment_amount=_money(_after_label(text, r"Down Payment Amount")),
        down_payment_pct=_pct(_after_label(text, r"Down Payment Percentage")),
        loan_amount_required=_money(_after_label(text, r"Loan Amount Required")),
        financing_type=financing_label.lower() if financing_label else None,
        lender_name=_after_label(text, r"Lender \(if known\)"),
        pre_approval_status=_status(_first_checked(status_region)),
        contingency_inspection=_yes_no(insp),
        contingency_appraisal=_yes_no(appr),
        contingency_financing=_yes_no(finc),
        contingency_home_sale=_yes_no(home_sale),
        inspection_period_days=_int(_after_label(insp, r"Period")),
        appraisal_period_days=_int(_after_label(appr, r"Period")),
        financing_period_days=_int(_after_label(finc, r"Period")),
        closing_timeline_days=_int(_after_label(text, r"Days\s+\w+\s+Acceptance")),
        proposed_closing_date=_iso_date(_after_label(text, r"Proposed Closing Date")),
        escalation_active=_yes_no(esc),
        escalation_increment=_money(_after_label(text, r"Increment Above Highest Competing Offer")),
        escalation_cap=_money(_after_label(text, r"Maximum Escalation Cap")),
        home_warranty_requested=_yes_no(warranty),
        buyer_agent_notes=_contract_notes(text),
        raw_fields=_raw_fields(lines),
    )


def _contract_notes(text: str) -> str | None:
    region = _region(text, "Buyer Agent Notes", "SIGNATURE")
    region = region.lstrip(": ").strip()
    notes = [ln.strip() for ln in region.splitlines() if ln.strip() and not re.match(r"^\d+\.\s", ln.strip())]
    joined = " ".join(notes).strip()
    joined = re.sub(r"\s*\d+\.\s*$", "", joined).strip()  # drop a trailing lone section number
    return joined or None


# ---------- loan proof ----------

def parse_loan_proof_text(text: str) -> LoanProofExtraction:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    low = text.lower()

    if "pre-approval" in low or "pre approval" in low or "preapproval" in low:
        status = "pre_approved"
    elif "pre-qual" in low or "prequal" in low:
        status = "pre_qualified"
    else:
        status = None

    lender = None
    m = re.search(r"([A-Z][A-Za-z0-9 .,&'\-]+?)\s*\(Lender\)", text)
    if m:
        lender = m.group(1).strip()

    fin = None
    if re.search(r"\bFHA\b", text):
        fin = "fha"
    elif re.search(r"\bconventional\b", text, re.IGNORECASE):
        fin = "conventional"
    elif re.search(r"\bVA\b", text):
        fin = "va"

    return LoanProofExtraction(
        borrower_name=_after_label(text, r"Borrower\(s\)") or _after_label(text, r"Borrower"),
        property_address=_after_label(text, r"Property Address"),
        lender_name=lender,
        loan_status=status,
        loan_amount=_money(_after_label(text, r"Loan Amount")),
        purchase_price=_money(_after_label(text, r"Purchase Price")),
        interest_rate_pct=_pct(_after_label(text, r"Annual Interest Rate") or _after_label(text, r"Interest Rate")),
        loan_type=_after_label(text, r"Loan Type"),
        financing_type=fin,
        issue_date=_iso_date(_loan_issue_date(lines)),
        raw_fields=_raw_fields(lines),
    )


def _loan_issue_date(lines: list[str]) -> str | None:
    for ln in lines[:8]:
        if re.search(r"[A-Za-z]+\s+\d{1,2},\s*\d{4}", ln) or re.search(r"\d{1,2}/\d{1,2}/\d{4}", ln):
            return ln
    return None
