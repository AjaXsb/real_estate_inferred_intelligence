#!/usr/bin/env bash
# Level 3 — nuke everything. Destroys Postgres + Redis docker volumes, rebuilds,
# re-runs migrations, reseeds. Use when schema is corrupt or on a fresh machine.
# Content-addressed PDFs under storage/ survive (harmless); pass --wipe-storage to
# clear them too.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Tearing down containers + volumes"
docker compose down -v

echo "==> Bringing infra back up"
docker compose up -d

echo "==> Waiting for Postgres to accept connections"
until docker compose exec -T postgres pg_isready -U real_estate_inferred_intelligence >/dev/null 2>&1; do sleep 1; done

echo "==> Running migrations"
alembic upgrade head

if [[ "${1:-}" == "--wipe-storage" ]]; then
  echo "==> Wiping content-addressed PDF storage"
  rm -rf storage/[0-9a-f]*
fi

echo "==> Reseeding demo (live LLM calls — cold caches)"
python -m scripts.seed_demo
