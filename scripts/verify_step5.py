"""Step 5 verification: clear a property's offers, resubmit the four engineered
offers over HTTP, then exercise the three GET endpoints + cache behavior.

Run: .venv/bin/python -m scripts.verify_step5
"""
import json

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from src.db.base import SessionLocal
from src.llm.cache import _redis  # noqa: F401  (kept for reference)
from src.main import app
from src.models.intelligence import PropertyIntelligence
from src.models.offer import Offer

DOCS = "src/sample_docs"

SUBMISSIONS = [
    dict(tag="1 moderate", contract="buyers contract-1.pdf", loan="loan-1.pdf",
         data=dict(offer_price=325000, down_payment_pct=20.0, financing="conventional",
                   contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                   closing_timeline_days=30, escalation_active=True, escalation_increment=2500,
                   escalation_cap=345000, buyer_agent_notes="Buyer is relocating for work, flexible on possession date.")),
    dict(tag="2 cash", contract="buyers_contract-2.pdf", loan=None,
         data=dict(offer_price=318000, down_payment_pct=100.0, financing="cash",
                   contingency_inspection=False, contingency_appraisal=False, contingency_financing=False,
                   closing_timeline_days=21, escalation_active=False)),
    dict(tag="3 FHA loaded", contract="purchasecontract3.pdf", loan="loandoc3.pdf",
         data=dict(offer_price=332000, down_payment_pct=3.5, financing="fha",
                   contingency_inspection=True, contingency_appraisal=True, contingency_financing=True,
                   closing_timeline_days=60, escalation_active=True, escalation_increment=1000,
                   escalation_cap=340000)),
    dict(tag="4 strong conv", contract="purchasecontract-4.pdf", loan="loan doc 4.pdf",
         data=dict(offer_price=328500, down_payment_pct=30.0, financing="conventional",
                   contingency_inspection=True, contingency_appraisal=False, contingency_financing=False,
                   closing_timeline_days=35, escalation_active=False)),
]


def pick_and_clear_property() -> str:
    db = SessionLocal()
    try:
        pid = db.scalar(
            select(PropertyIntelligence.property_id)
            .order_by(PropertyIntelligence.created_at.desc())
            .limit(1)
        )
        db.execute(delete(Offer).where(Offer.property_id == pid))
        db.commit()
        return str(pid)
    finally:
        db.close()


def submit(client, pid, spec):
    files = {"contract": (spec["contract"], open(f"{DOCS}/{spec['contract']}", "rb"), "application/pdf")}
    if spec["loan"]:
        files["loan_proof"] = (spec["loan"], open(f"{DOCS}/{spec['loan']}", "rb"), "application/pdf")
    r = client.post(f"/api/v1/properties/{pid}/offers", files=files, data=spec["data"])
    assert r.status_code == 201, (spec["tag"], r.status_code, r.text)
    return r.json()["offer_id"]


def main():
    pid = pick_and_clear_property()
    print("Target property:", pid)
    ids = {}
    with TestClient(app) as client:
        for spec in SUBMISSIONS:
            ids[spec["tag"]] = submit(client, pid, spec)
        print("Submitted offer ids:", json.dumps(ids, indent=2))

        # --- 1. property detail ---
        d = client.get(f"/api/v1/properties/{pid}").json()
        print("\n[DETAIL] offer_count=%s  intelligence=%s" % (d["offer_count"], "present" if d["intelligence"] else None))
        assert d["offer_count"] == 4
        assert d["intelligence"] is not None

        # --- 2. seller dashboard (cache MISS expected) ---
        dash = client.get(f"/api/v1/properties/{pid}/offers").json()
        s = dash["summary"]
        print("\n[DASHBOARD] total=%s heat=%s top_close=%s top_strength=%s top_price=%s"
              % (s["total_offers"], s["market_heat"], s["top_closing_probability"], s["top_strength_score"], s["top_offer_price"]))
        for o in dash["offers"]:
            print("  rank %s | %s | close=%s strength=%s price=%s eff=%s vs_top=%s%% | buyer=%s | risk=%s"
                  % (o["rank"], o["financing"], o["scoring"]["closing_probability"], o["scoring"]["strength_score"],
                     o["offer_price"], o["effective_price"], o["vs_top_price_pct"], o["buyer_name"], o["scoring"]["risk_level"]))
        assert s["total_offers"] == 4 and s["market_heat"] == "moderate" and s["top_closing_probability"] == 95
        order = [o["scoring"]["closing_probability"] for o in dash["offers"]]
        assert order == sorted(order, reverse=True), order
        assert dash["offers"][0]["vs_top_price_pct"] == 0.0
        assert all(o["explanation"] for o in dash["offers"])

        # --- 3. anonymized dashboard ---
        anon = client.get(f"/api/v1/properties/{pid}/offers", params={"anonymize": "true"}).json()
        assert all(o["buyer_name"] is None and o["buyer_contact"] is None and o["agent_name"] is None for o in anon["offers"])
        assert [o["rank"] for o in anon["offers"]] == [o["rank"] for o in dash["offers"]]
        assert anon["offers"][0]["offer_price"] == dash["offers"][0]["offer_price"]
        print("\n[ANON] PII stripped, ranking + non-PII fields intact: OK")

        # --- 4. buyer status (Offer 1 = Alex Foster, rank 3) ---
        st = client.get(f"/api/v1/properties/{pid}/offers/{ids['1 moderate']}/status").json()
        print("\n[STATUS offer1] rank=%s/%s match=%s standing=%s closing_likelihood=%s"
              % (st["rank"], st["total_offers"], st["match_score"], st["standing"], st["closing_likelihood"]))
        print("  insight:", st["competitive_insight"])
        assert st["rank"] == 3 and st["total_offers"] == 4
        assert st["closing_likelihood"] == "moderate"
        assert st["standing"] in ("competitive", "trailing")
        assert "loan amount" in st["competitive_insight"].lower()

        # --- 5. cache hit/miss via a separate SYNC redis client (avoids the
        # app's async client which is bound to the TestClient event loop) ---
        import redis as sync_redis
        from src.config import settings
        rc = sync_redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        rkey = f"pool_metrics:{pid}"
        print("\n[CACHE] redis key present after dashboard reads:", rc.exists(rkey) == 1)
        assert rc.exists(rkey) == 1
        print("[CACHE] KEYS pool_metrics:* ->", rc.keys("pool_metrics:*"))

        # cache-hit detection via log capture on the second dashboard call
        import logging
        records = []
        h = logging.Handler(); h.emit = lambda r: records.append(r.getMessage())
        lg = logging.getLogger("src.api.properties"); lg.addHandler(h); lg.setLevel(logging.INFO)
        client.get(f"/api/v1/properties/{pid}/offers")
        lg.removeHandler(h)
        assert any("cache hit" in m for m in records), records
        print("[CACHE] second dashboard call logged a cache HIT:", [m for m in records if "cache" in m])

        # --- 6. invalidation on new submit ---
        submit(client, pid, SUBMISSIONS[1])  # resubmit cash offer -> 5th offer
        print("[CACHE] key present immediately after new submit (should be gone):", rc.exists(rkey) == 1)
        assert rc.exists(rkey) == 0
        dash5 = client.get(f"/api/v1/properties/{pid}/offers").json()
        print("[CACHE] dashboard recomputed after invalidation: total_offers=%s heat=%s"
              % (dash5["summary"]["total_offers"], dash5["summary"]["market_heat"]))
        assert dash5["summary"]["total_offers"] == 5 and dash5["summary"]["market_heat"] == "high"

        # --- 7. edge cases ---
        r404 = client.get("/api/v1/properties/00000000-0000-0000-0000-000000000000/offers")
        assert r404.status_code == 404
        # zero-offer property: clear this property's offers and re-read
        dbz = SessionLocal()
        try:
            dbz.execute(delete(Offer).where(Offer.property_id == __import__("uuid").UUID(pid)))
            dbz.commit()
        finally:
            dbz.close()
        rc.delete(rkey)
        empty = client.get(f"/api/v1/properties/{pid}/offers").json()
        print("[EDGE] nonexistent->404 OK; zero-offer property: total=%s heat=%s offers=%s"
              % (empty["summary"]["total_offers"], empty["summary"]["market_heat"], empty["offers"]))
        assert empty["summary"]["total_offers"] == 0 and empty["summary"]["market_heat"] == "low" and empty["offers"] == []

    print("\nALL STEP 5 CHECKS PASSED")


if __name__ == "__main__":
    main()
