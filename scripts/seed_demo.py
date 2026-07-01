"""Demo-reproducibility artifact: empty DB -> full demo state in one command.

    python -m scripts.seed_demo

Bootstraps the property from the disclosure PDF (no hardcoded UUID), submits the
four engineered offers, prints a dashboard rank summary. Idempotent guard: refuses
to run if a demo property already carries offers (exit non-zero), so a double-run
never duplicates state.

Uses the warm Redis caches (extraction + explanation), so a normal run makes zero
Gemini calls. Reset before running with:
    DELETE FROM offers; DELETE FROM properties;
    redis-cli --scan --pattern 'pool_metrics:*' | xargs -r redis-cli DEL
"""
import sys

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from src.db.base import SessionLocal
from src.main import app
from src.models.offer import Offer
from src.models.property import Property

DOCS = "src/sample_docs"
DISCLOSURE = "sellers disclosure.pdf"
ADDRESS_MATCH = "%132 Pheasant Dr%"

# Order matters: prints as "Offer 1..4". Engineered targets: closing 62/95/48/83.
SUBMISSIONS = [
    dict(n=1, label="conventional, escalation", contract="buyers contract-1.pdf", loan="loan-1.pdf",
         data=dict(offer_price=325000, down_payment_pct=20.0, financing="conventional",
                   contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                   closing_timeline_days=30, escalation_active=True, escalation_increment=2500,
                   escalation_cap=345000, buyer_agent_notes="Buyer is relocating for work, flexible on possession date.")),
    dict(n=2, label="cash", contract="buyers_contract-2.pdf", loan=None,
         data=dict(offer_price=318000, down_payment_pct=100.0, financing="cash",
                   contingency_inspection=False, contingency_appraisal=False, contingency_financing=False,
                   closing_timeline_days=21, escalation_active=False)),
    dict(n=3, label="FHA, escalation", contract="purchasecontract3.pdf", loan="loandoc3.pdf",
         data=dict(offer_price=332000, down_payment_pct=3.5, financing="fha",
                   contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                   closing_timeline_days=60, escalation_active=True, escalation_increment=1000,
                   escalation_cap=340000)),
    dict(n=4, label="strong conventional", contract="purchasecontract-4.pdf", loan="loan doc 4.pdf",
         data=dict(offer_price=328500, down_payment_pct=30.0, financing="conventional",
                   contingency_inspection=True, contingency_appraisal=False, contingency_financing=False,
                   closing_timeline_days=35, escalation_active=False)),
]

_FIN_LABEL = {"cash": "cash", "conventional": "conv", "fha": "FHA", "va": "VA", "other": "other"}


def find_demo_property() -> tuple[str | None, int]:
    """Return (property_id, offer_count) for an existing demo property, or (None, 0)."""
    db = SessionLocal()
    try:
        pid = db.scalar(
            select(Property.id).where(Property.address.ilike(ADDRESS_MATCH)).order_by(Property.created_at).limit(1)
        )
        if pid is None:
            return None, 0
        count = db.scalar(select(func.count()).select_from(Offer).where(Offer.property_id == pid)) or 0
        return str(pid), count
    finally:
        db.close()


def create_property(client: TestClient) -> str:
    files = {"disclosure": (DISCLOSURE, open(f"{DOCS}/{DISCLOSURE}", "rb"), "application/pdf")}
    r = client.post("/api/v1/properties", files=files)
    if r.status_code != 200:
        print(f"ERROR: disclosure upload failed ({r.status_code}): {r.text}", file=sys.stderr)
        sys.exit(2)
    return r.json()["property_id"]


def submit_offer(client: TestClient, property_id: str, spec: dict) -> dict:
    files = {"contract": (spec["contract"], open(f"{DOCS}/{spec['contract']}", "rb"), "application/pdf")}
    if spec["loan"]:
        files["loan_proof"] = (spec["loan"], open(f"{DOCS}/{spec['loan']}", "rb"), "application/pdf")
    r = client.post(f"/api/v1/properties/{property_id}/offers", files=files, data=spec["data"])
    if r.status_code != 201:
        print(f"ERROR: offer {spec['n']} failed ({r.status_code}): {r.text}", file=sys.stderr)
        sys.exit(2)
    return r.json()


def main() -> int:
    pid, count = find_demo_property()
    if pid is not None and count > 0:
        print(f"Demo property already has offers ({count}); refusing to double-seed. "
              f"Reset first: DELETE FROM offers; DELETE FROM properties;", file=sys.stderr)
        return 1

    with TestClient(app) as client:
        if pid is None:
            pid = create_property(client)
            print(f"Property created: {pid}")
        else:
            print(f"Property reused (0 offers): {pid}")

        for spec in SUBMISSIONS:
            body = submit_offer(client, pid, spec)
            sc = body["scoring"]
            print(f"Offer {spec['n']} submitted (offer_id={body['offer_id']}, "
                  f"closing={sc['closing_probability']}, strength={sc['strength_score']}, "
                  f"risk={sc['risk_level']})")

        dash = client.get(f"/api/v1/properties/{pid}/offers").json()
        parts = []
        for o in dash["offers"]:
            first = (o["buyer_name"] or "?").split()[0]
            parts.append(f"{first} ({_FIN_LABEL.get(o['financing'], o['financing'])})")
        print("Dashboard rank order: " + " → ".join(parts))

    return 0


if __name__ == "__main__":
    sys.exit(main())
