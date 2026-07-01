import json

from redis.asyncio import Redis

from src.config import settings

_redis: Redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)

_TTL_SECONDS = 86400  # 24h


def build_extraction_key(sha256: str, prompt_version: str) -> str:
    return f"extraction:{sha256}:{prompt_version}"


async def get_cached(sha256: str, prompt_version: str) -> dict | None:
    raw = await _redis.get(build_extraction_key(sha256, prompt_version))
    if raw is None:
        return None
    return json.loads(raw)


async def set_cached(sha256: str, prompt_version: str, payload: dict) -> None:
    await _redis.setex(
        build_extraction_key(sha256, prompt_version), _TTL_SECONDS, json.dumps(payload)
    )


# Explanation cache — keyed by a hash of the scored inputs, not offer_id (the offer
# row does not exist yet when the Gemini call is made). Identical scored inputs reuse
# the same explanation and burn no extra Gemini quota.
def build_explanation_key(inputs_hash: str, rubric_version: str, prompt_version: str) -> str:
    return f"explanation:{inputs_hash}:{rubric_version}:{prompt_version}"


async def get_explanation(inputs_hash: str, rubric_version: str, prompt_version: str) -> dict | None:
    raw = await _redis.get(build_explanation_key(inputs_hash, rubric_version, prompt_version))
    if raw is None:
        return None
    return json.loads(raw)


async def set_explanation(
    inputs_hash: str, rubric_version: str, prompt_version: str, payload: dict
) -> None:
    await _redis.setex(
        build_explanation_key(inputs_hash, rubric_version, prompt_version),
        _TTL_SECONDS,
        json.dumps(payload),
    )
