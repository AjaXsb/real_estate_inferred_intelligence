#!/usr/bin/env bash
# Level 1 — data-only reset. Keeps schema + warm Redis caches (extraction +
# explanation), so the reseed makes ZERO Gemini calls. Fast, repeatable, safe for
# rehearsal. Wipes rows + busts only the pool-metrics cache, then reseeds.
set -euo pipefail
cd "$(dirname "$0")/.."

PG_URL="${PG_URL:-postgresql://real_estate_inferred_intelligence:real_estate_inferred_intelligence@localhost:5433/real_estate_inferred_intelligence}"
REDIS_URL="${REDIS_URL:-redis://localhost:6380/0}"

echo "==> Deleting offers + properties"
psql "$PG_URL" -c "DELETE FROM offers; DELETE FROM properties;"

echo "==> Busting pool_metrics cache (leaving extraction/explanation warm)"
redis-cli -u "$REDIS_URL" --scan --pattern 'pool_metrics:*' | xargs -r redis-cli -u "$REDIS_URL" DEL

