"""Redis cache for read-time pool metrics, keyed per property.

Absolute per-offer scores live on the row; relative metrics (rank, effective
escalated price, vs-top, match score, market heat) are recomputed over the whole
pool at read-time and cached here. Invalidated explicitly when a new offer for the
property is submitted (see process_offer), so the next dashboard read recomputes.
"""
import json
from uuid import UUID

from src.llm.cache import _redis  # reuse the existing async Redis client

POOL_CACHE_KEY = "pool_metrics:{property_id}"
POOL_CACHE_TTL = 300  # 5 minutes; also invalidated explicitly on submit


def _key(property_id: UUID) -> str:
    return POOL_CACHE_KEY.format(property_id=property_id)


async def get_cached(property_id: UUID) -> dict | None:
    raw = await _redis.get(_key(property_id))
    if raw is None:
        return None
    return json.loads(raw)


async def set_cached(property_id: UUID, payload: dict) -> None:
    await _redis.setex(_key(property_id), POOL_CACHE_TTL, json.dumps(payload))


async def invalidate(property_id: UUID) -> None:
    await _redis.delete(_key(property_id))
