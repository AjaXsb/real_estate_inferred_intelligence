#!/usr/bin/env bash
# Level 2 — cold run. Flushes ALL Redis so reseed forces real Azure + Gemini calls
# (proves live extraction + LLM, not cached output). Schema untouched.
#
# QUOTA WARNING: a cold seed = ~5 Gemini calls (1 disclosure risk-summary + 4 offer
# explanations) plus Azure calls. Gemini free tier = 20 req/day. Don't run this
# repeatedly in rehearsal — save it for the live interview.
set -euo pipefail
cd "$(dirname "$0")/.."

PG_URL="${PG_URL:-postgresql://real_estate_inferred_intelligence:real_estate_inferred_intelligence@localhost:5433/real_estate_inferred_intelligence}"
REDIS_URL="${REDIS_URL:-redis://localhost:6380/0}"

read -rp "Cold run burns Gemini quota (~5 calls). Continue? [y/N] " ok
[[ "$ok" == "y" || "$ok" == "Y" ]] || { echo "Aborted."; exit 1; }

echo "==> Deleting offers + properties"
psql "$PG_URL" -c "DELETE FROM offers; DELETE FROM properties;"

echo "==> Flushing all Redis (extraction + explanation + pool caches)"
redis-cli -u "$REDIS_URL" FLUSHDB

echo "==> Reseeding demo (live LLM calls)"
python -m scripts.seed_demo
