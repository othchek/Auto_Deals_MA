import json
import logging
from typing import Any

import redis.asyncio as aioredis

from config.settings import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

redis_client = aioredis.from_url(
    settings.redis_url,
    decode_responses=True,
    max_connections=20,
)

DEFAULT_TTL = 300  # 5 minutes


async def cache_get(key: str) -> Any | None:
    try:
        data = await redis_client.get(key)
        if data:
            return json.loads(data)
    except Exception:
        logger.warning("Redis cache_get failed for key=%s", key, exc_info=True)
    return None


async def cache_set(key: str, value: Any, ttl: int = DEFAULT_TTL) -> None:
    try:
        await redis_client.set(key, json.dumps(value, default=str), ex=ttl)
    except Exception:
        logger.warning("Redis cache_set failed for key=%s", key, exc_info=True)


async def cache_delete_pattern(pattern: str) -> None:
    try:
        keys = []
        async for key in redis_client.scan_iter(match=pattern):
            keys.append(key)
        if keys:
            await redis_client.delete(*keys)
    except Exception:
        logger.warning("Redis cache_delete_pattern failed for pattern=%s", pattern, exc_info=True)
