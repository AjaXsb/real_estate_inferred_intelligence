"""Deterministic offer-scoring rubric (locked v1).

Pure Python: no DB, no Redis, no async, no logging, no wall-clock reads. The same
``reconciled_fields`` always produces the same scores and the same audit trail.
The magnitudes below were chosen deliberately to produce a target ordering across
four engineered test cases — do not "improve" the weights.

Every adjustment carries a ``reason`` string that names the actual triggering value
(e.g. "down_payment_pct=20.0 ..."). The Gemini explanation layer reads these verbatim.
"""

from dataclasses import dataclass
from typing import Literal

RUBRIC_VERSION = "v1"


@dataclass
class ScoredOffer:
    strength_score: int
    closing_probability: int
    financing_strength: int
    document_consistency: int
    risk_level: Literal["low", "moderate", "high"]
    score_breakdown: dict


# ---------- small helpers ----------

def _clamp(value: int, lo: int = 0, hi: int = 100) -> tuple[int, str | None]:
    """Clamp to [lo, hi]. Returns (clamped, marker) where marker names the bound hit."""
    if value < lo:
        return lo, "floor_0" if lo == 0 else f"floor_{lo}"
    if value > hi:
        return hi, "ceiling_100" if hi == 100 else f"ceiling_{hi}"
    return value, None


def _norm(name: str | None) -> str | None:
    """Lowercase + collapse whitespace for case-insensitive string compares."""
    if name is None:
        return None
    return " ".join(name.lower().split())


def _name_tokens_ignoring_initials(name: str) -> list[str]:
    """Tokenize a person name, dropping single-letter (middle-initial) tokens.

    "John Q. Smith" and "john smith" both -> ["john", "smith"].
    """
    out = []
    for tok in _norm(name).replace(".", "").split():
        if len(tok) > 1:
            out.append(tok)
    return out


def _names_match_fuzzy(a: str | None, b: str | None) -> bool:
    """Case-insensitive, middle-initial-insensitive name equality."""
    if a is None or b is None:
        return True  # cannot compare -> not a mismatch
    return _name_tokens_ignoring_initials(a) == _name_tokens_ignoring_initials(b)


# Corporate/legal suffix tokens that do not distinguish one lender from another.
# "PNC Bank, N.A." and "PNC Bank" are the same institution; "Citizens Bank" and
# "Citizens Bank - Mortgage Division" likewise. Stripping these before comparison
# avoids false lender_mismatch flags on cosmetic naming differences.
_LENDER_NOISE_TOKENS = {
    "na", "na.", "n.a", "n.a.", "llc", "inc", "co", "corp", "corporation",
    "company", "bank", "mortgage", "division", "lending", "financial", "finance",
    "group", "llp", "fsb", "the", "and", "of", "-",
}


def _lender_core_tokens(name: str) -> set[str]:
    """Significant tokens of a lender name, minus corporate-suffix noise."""
    cleaned = _norm(name).replace(",", " ").replace(".", "").replace("-", " ")
    return {t for t in cleaned.split() if t and t not in _LENDER_NOISE_TOKENS}


def _lenders_match(a: str | None, b: str | None) -> bool:
    """Fuzzy lender equality: same institution despite suffix/punctuation noise.

    Match if the significant (non-suffix) token sets overlap by subset in either
    direction. Falls back to normalized equality when stripping leaves nothing
    (e.g. a lender literally named "Bank").
    """
    if not a or not b:
        return True  # cannot compare -> not a mismatch
    ta, tb = _lender_core_tokens(a), _lender_core_tokens(b)
    if not ta or not tb:
        return _norm(a) == _norm(b)
    return ta <= tb or tb <= ta


def _is_tbd_or_missing(value) -> bool:
    """True when a property address is absent or a placeholder (TBD)."""
    if not value:
        return True
    norm = " ".join(str(value).lower().split())
    return norm in {"tbd", "t.b.d.", "t.b.d", "to be determined", "to be determined."}


def _contract_loan_amount(contract: dict) -> float | None:
    """The contract's required loan amount.

    Prefer the accounting identity offer_price - down_payment_amount (both extract
    reliably) over the explicit loan_amount_required line, which OCR sometimes
    misreads. Falls back to the explicit field, then None.
    """
    price = contract.get("offer_price")
    down = contract.get("down_payment_amount")
    if price is not None and down is not None:
        return float(price) - float(down)
    explicit = contract.get("loan_amount_required")
    return float(explicit) if explicit is not None else None


def _pct_diff(x: float, y: float) -> float:
    """Relative difference of two numbers, guarded against divide-by-zero."""
    denom = max(abs(x), abs(y), 1.0)
    return abs(x - y) / denom


def _is_rate_locked(loan_proof: dict, interest_rate_pct: float | None) -> bool:
    """Soft heuristic for a locked interest rate.

    Locked if either:
      (a) the loan_proof.loan_type free text mentions "lock"/"locked", OR
      (b) interest_rate_pct is present AND any raw_fields key/value mentions
          "locked through" or "rate lock".
    Deliberately lenient — these letters phrase rate locks inconsistently.
    """
    loan_type = (loan_proof.get("loan_type") or "").lower()
    if "lock" in loan_type:  # catches "lock" and "locked"
        return True
    if interest_rate_pct is not None:
        for field in loan_proof.get("raw_fields") or []:
            blob = f"{field.get('key') or ''} {field.get('value') or ''}".lower()
            if "locked through" in blob or "rate lock" in blob:
                return True
    return False


# ---------- component scorers ----------

def _score_financing_strength(rf: dict) -> tuple[int, dict]:
    financing_type = rf.get("financing")
    loan_proof = rf.get("loan_proof_extraction") or {}

    # SPECIAL CASE: cash is a flat 100, no adjustments, no clamp marker.
    if financing_type == "cash":
        return 100, {
            "score": 100,
            "base": {"value": 100, "reason": "all-cash offer"},
            "adjustments": [],
            "confidence_flags": [],
            "clamp_applied": None,
        }

    base_table = {"va": 75, "conventional": 70, "fha": 55, "other": 50}
    base = base_table.get(financing_type, 50)
    adjustments: list[dict] = []
    flags: list[str] = []

    # loan_status
    loan_status = rf.get("loan_status")
    if loan_status == "pre_approved":
        adjustments.append({"delta": 15, "reason": "loan_status=pre_approved"})
    elif loan_status == "pre_qualified":
        adjustments.append({"delta": 5, "reason": "loan_status=pre_qualified"})
    else:  # not_obtained or null
        adjustments.append({
            "delta": -10,
            "reason": f"loan_status={loan_status or 'null'} (no lender engagement)",
        })
        flags.append("no_lender_engagement")

    # lender_name presence
    lender_name = rf.get("lender_name")
    if lender_name:
        adjustments.append({"delta": 5, "reason": f"lender_name={lender_name}"})
    else:
        adjustments.append({"delta": -5, "reason": "lender_name missing"})

    # down_payment_pct tiers
    dp = rf.get("down_payment_pct")
    if dp is None:
        adjustments.append({"delta": 0, "reason": "down_payment_pct missing — adjustment skipped"})
    else:
        dp = float(dp)
        if dp >= 30:
            adjustments.append({"delta": 10, "reason": f"down_payment_pct={dp} (strong tier >=30%)"})
        elif dp >= 20:
            adjustments.append({"delta": 5, "reason": f"down_payment_pct={dp} (standard tier 20-29.99%)"})
        elif dp >= 10:
            adjustments.append({"delta": 0, "reason": f"down_payment_pct={dp} (baseline tier 10-19.99%)"})
        else:
            adjustments.append({"delta": -10, "reason": f"down_payment_pct={dp} (thin tier <10%)"})

    # loan_amount presence (reconciled, from loan proof)
    loan_amount = rf.get("loan_amount")
    if loan_amount is not None:
        adjustments.append({"delta": 5, "reason": f"loan_amount={loan_amount} present"})
    else:
        adjustments.append({"delta": -10, "reason": "loan_amount missing from pre-approval letter"})
        flags.append("loan_amount_missing")

    # interest rate / rate lock
    interest_rate = loan_proof.get("interest_rate_pct")
    if interest_rate is not None and _is_rate_locked(loan_proof, interest_rate):
        adjustments.append({"delta": 5, "reason": f"interest_rate_pct={interest_rate} and rate-locked"})
    elif interest_rate is not None:
        adjustments.append({"delta": 0, "reason": f"interest_rate_pct={interest_rate} present, not locked"})
    else:
        adjustments.append({"delta": 0, "reason": "interest_rate missing — not double-penalized"})

    raw = base + sum(a["delta"] for a in adjustments)
    # Financed offers cap at 95 (cash-only privilege of 100); clamp floor at 0.
    score, marker = _clamp(raw, 0, 95)
    return score, {
        "score": score,
        "base": {"value": base, "reason": f"financing_type={financing_type}"},
        "adjustments": adjustments,
        "confidence_flags": flags,
        "clamp_applied": "ceiling_95" if marker and marker.startswith("ceiling") else marker,
    }


def _score_document_consistency(rf: dict) -> tuple[int, dict]:
    loan_proof = rf.get("loan_proof_extraction")
    contract = rf.get("contract_extraction") or {}

    # Cash offer: no loan documentation submitted -> nothing to reconcile.
    if loan_proof is None:
        return 100, {
            "score": 100,
            "base": {"value": 100, "reason": "cash offer — no loan documentation required"},
            "adjustments": [],
            "confidence_flags": [],
            "clamp_applied": None,
        }

    base = 100
    adjustments: list[dict] = []
    flags: list[str] = []

    # --- administrative gaps (easily resolved) ---
    if loan_proof.get("purchase_price") is None:
        adjustments.append({"delta": -5, "reason": "loan_proof.purchase_price missing"})

    prop_addr = loan_proof.get("property_address")
    if _is_tbd_or_missing(prop_addr):
        adjustments.append({"delta": -5, "reason": f"loan_proof.property_address={prop_addr or 'missing'}"})

    if loan_proof.get("loan_amount") is None:
        adjustments.append({"delta": -8, "reason": "loan_proof.loan_amount missing"})
        flags.append("loan_amount_missing")

    # issue_date: penalize only when missing. Staleness (>90 days old) would require a
    # wall-clock read, which is intentionally disallowed here to keep this function
    # pure/deterministic; recent sample letters score 0 either way.
    if not loan_proof.get("issue_date"):
        adjustments.append({"delta": -3, "reason": "loan_proof.issue_date missing"})

    # --- substantive mismatches (real risk signals) ---
    lp_price = loan_proof.get("purchase_price")
    c_price = contract.get("offer_price")
    if lp_price is not None and c_price is not None and _pct_diff(lp_price, c_price) > 0.01:
        adjustments.append({
            "delta": -30,
            "reason": f"loan_proof.purchase_price={lp_price} vs contract.offer_price={c_price} differ >1%",
        })
        flags.append("price_mismatch_across_documents")

    lp_loan = loan_proof.get("loan_amount")
    c_loan = _contract_loan_amount(contract)
    if lp_loan is not None and c_loan is not None and _pct_diff(lp_loan, c_loan) > 0.01:
        adjustments.append({
            "delta": -30,
            "reason": f"loan_proof.loan_amount={lp_loan} vs contract required loan={c_loan} differ >1%",
        })
        flags.append("loan_amount_mismatch")

    lp_lender = loan_proof.get("lender_name")
    c_lender = contract.get("lender_name")
    if lp_lender and c_lender and not _lenders_match(lp_lender, c_lender):
        adjustments.append({
            "delta": -25,
            "reason": f"loan_proof.lender_name={lp_lender} vs contract.lender_name={c_lender} differ",
        })
        flags.append("lender_mismatch")

    lp_fin = loan_proof.get("financing_type")
    c_fin = contract.get("financing_type")
    if lp_fin and c_fin and lp_fin != c_fin:
        adjustments.append({
            "delta": -20,
            "reason": f"loan_proof.financing_type={lp_fin} vs contract.financing={c_fin} differ",
        })
        flags.append("financing_type_mismatch")

    lp_borrower = loan_proof.get("borrower_name")
    c_buyer = contract.get("buyer_name")
    if lp_borrower and c_buyer and not _names_match_fuzzy(lp_borrower, c_buyer):
        adjustments.append({
            "delta": -25,
            "reason": f"loan_proof.borrower_name={lp_borrower} vs contract.buyer_name={c_buyer} differ",
        })
        flags.append("buyer_name_mismatch")

    raw = base + sum(a["delta"] for a in adjustments)
    score, marker = _clamp(raw, 0, 100)
    return score, {
        "score": score,
        "base": {"value": base, "reason": "loan documentation submitted — base 100"},
        "adjustments": adjustments,
        "confidence_flags": flags,
        "clamp_applied": marker,
    }


def _score_closing_probability(rf: dict, financing_strength: int, doc_consistency: int) -> tuple[int, dict]:
    base = round(50 + 0.4 * financing_strength)
    adjustments: list[dict] = []
    flags: list[str] = []

    if rf.get("contingency_inspection"):
        adjustments.append({"delta": -5, "reason": "contingency_inspection=True"})
    if rf.get("contingency_appraisal"):
        adjustments.append({"delta": -7, "reason": "contingency_appraisal=True"})
    if rf.get("contingency_financing"):
        adjustments.append({"delta": -9, "reason": "contingency_financing=True"})

    # timeline (null -> assume 30)
    timeline = rf.get("closing_timeline_days")
    if timeline is None:
        adjustments.append({"delta": 0, "reason": "closing_timeline_days missing — assumed 30"})
    else:
        timeline = int(timeline)
        if timeline <= 21:
            adjustments.append({"delta": 5, "reason": f"closing_timeline_days={timeline} (fast close <=21)"})
        elif timeline <= 35:
            adjustments.append({"delta": 0, "reason": f"closing_timeline_days={timeline} (standard 22-35)"})
        elif timeline <= 45:
            adjustments.append({"delta": -3, "reason": f"closing_timeline_days={timeline} (slow 36-45)"})
        else:
            adjustments.append({"delta": -7, "reason": f"closing_timeline_days={timeline} (long >45)"})

    # document consistency adjustment (single line item, derived from doc_consistency)
    if doc_consistency >= 95:
        adjustments.append({"delta": 0, "reason": f"document_consistency={doc_consistency} (expected baseline)"})
    elif doc_consistency >= 85:
        adjustments.append({"delta": 0, "reason": f"document_consistency={doc_consistency} (minor admin gaps)"})
    elif doc_consistency >= 70:
        adjustments.append({"delta": -3, "reason": f"document_consistency={doc_consistency} (some gaps)"})
    elif doc_consistency >= 50:
        adjustments.append({"delta": -8, "reason": f"document_consistency={doc_consistency} (notable gaps)"})
    else:
        adjustments.append({"delta": -20, "reason": f"document_consistency={doc_consistency} (severe inconsistency)"})

    if rf.get("escalation_active"):
        adjustments.append({"delta": 2, "reason": "escalation_active=True"})

    raw = base + sum(a["delta"] for a in adjustments)
    score, marker = _clamp(raw, 0, 100)
    return score, {
        "score": score,
        "base": {"value": base, "reason": f"round(50 + 0.4 * financing_strength={financing_strength})"},
        "adjustments": adjustments,
        "confidence_flags": flags,
        "clamp_applied": marker,
    }


def _score_strength(rf: dict) -> tuple[int, dict]:
    financing_type = rf.get("financing")
    base_table = {"cash": 70, "conventional": 55, "va": 55, "fha": 55, "other": 40}
    base = base_table.get(financing_type, 40)
    adjustments: list[dict] = []
    flags: list[str] = []

    # down payment
    dp = rf.get("down_payment_pct")
    if dp is None:
        adjustments.append({"delta": 0, "reason": "down_payment_pct missing — adjustment skipped"})
    else:
        dp = float(dp)
        if dp >= 50:
            adjustments.append({"delta": 12, "reason": f"down_payment_pct={dp} (>=50%)"})
        elif dp >= 30:
            adjustments.append({"delta": 8, "reason": f"down_payment_pct={dp} (30-49.99%)"})
        elif dp >= 20:
            adjustments.append({"delta": 5, "reason": f"down_payment_pct={dp} (20-29.99%)"})
        elif dp >= 10:
            adjustments.append({"delta": 0, "reason": f"down_payment_pct={dp} (10-19.99%)"})
        else:
            adjustments.append({"delta": -3, "reason": f"down_payment_pct={dp} (<10%)"})

    # contingencies (softer than closing_probability)
    if rf.get("contingency_inspection"):
        adjustments.append({"delta": -2, "reason": "contingency_inspection=True"})
    if rf.get("contingency_appraisal"):
        adjustments.append({"delta": -4, "reason": "contingency_appraisal=True"})
    if rf.get("contingency_financing"):
        adjustments.append({"delta": -6, "reason": "contingency_financing=True"})

    # closing timeline (null -> assume 30)
    timeline = rf.get("closing_timeline_days")
    if timeline is None:
        adjustments.append({"delta": 0, "reason": "closing_timeline_days missing — assumed 30"})
    else:
        timeline = int(timeline)
        if timeline <= 21:
            adjustments.append({"delta": 8, "reason": f"closing_timeline_days={timeline} (<=21)"})
        elif timeline <= 30:
            adjustments.append({"delta": 3, "reason": f"closing_timeline_days={timeline} (22-30)"})
        elif timeline <= 45:
            adjustments.append({"delta": 0, "reason": f"closing_timeline_days={timeline} (31-45)"})
        elif timeline <= 60:
            adjustments.append({"delta": -5, "reason": f"closing_timeline_days={timeline} (46-60)"})
        else:
            adjustments.append({"delta": -7, "reason": f"closing_timeline_days={timeline} (>60)"})

    # earnest money as % of offer price
    earnest = rf.get("earnest_money_deposit")
    offer_price = rf.get("offer_price")
    if earnest is None or offer_price in (None, 0):
        adjustments.append({"delta": 0, "reason": "earnest money or offer price missing — adjustment skipped"})
    else:
        emp = float(earnest) / float(offer_price) * 100
        emp_r = round(emp, 2)
        if emp >= 5:
            adjustments.append({"delta": 5, "reason": f"earnest_money={emp_r}% of offer_price (>=5%)"})
        elif emp >= 2:
            adjustments.append({"delta": 2, "reason": f"earnest_money={emp_r}% of offer_price (2-4.99%)"})
        elif emp >= 1:
            adjustments.append({"delta": 0, "reason": f"earnest_money={emp_r}% of offer_price (1-1.99%)"})
        else:
            adjustments.append({"delta": -2, "reason": f"earnest_money={emp_r}% of offer_price (<1%)"})

    if rf.get("escalation_active"):
        adjustments.append({"delta": 3, "reason": "escalation_active=True"})

    raw = base + sum(a["delta"] for a in adjustments)
    score, marker = _clamp(raw, 0, 100)
    return score, {
        "score": score,
        "base": {"value": base, "reason": f"financing_type={financing_type}"},
        "adjustments": adjustments,
        "confidence_flags": flags,
        "clamp_applied": marker,
    }


def _risk_level(closing_probability: int) -> str:
    if closing_probability >= 80:
        return "low"
    if closing_probability >= 55:
        return "moderate"
    return "high"


# ---------- public entrypoint ----------

def score_offer(reconciled_fields: dict, extraction_metadata: dict) -> ScoredOffer:
    """Compute the four absolute scores + audit-trail breakdown from reconciled fields.

    ``extraction_metadata`` is the existing ``score_breakdown.extraction`` block from
    step 3; it is passed through into the final breakdown unchanged.
    """
    fin, fin_block = _score_financing_strength(reconciled_fields)
    doc, doc_block = _score_document_consistency(reconciled_fields)
    closing, closing_block = _score_closing_probability(reconciled_fields, fin, doc)
    strength, strength_block = _score_strength(reconciled_fields)
    risk = _risk_level(closing)

    breakdown = {
        "rubric_version": RUBRIC_VERSION,
        "extraction": extraction_metadata,
        "financing_strength": fin_block,
        "document_consistency": doc_block,
        "closing_probability": closing_block,
        "strength_score": strength_block,
        "risk_level": {"value": risk, "derived_from": f"closing_probability={closing}"},
    }

    return ScoredOffer(
        strength_score=strength,
        closing_probability=closing,
        financing_strength=fin,
        document_consistency=doc,
        risk_level=risk,
        score_breakdown=breakdown,
    )
