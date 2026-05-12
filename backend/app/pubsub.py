# this file handles redis
# so basically , when u update the db, it gets updated and broadcasts it to its
# subscriber's 

import asyncio
import json
import logging
from typing import Any

import redis.asyncio as aioredis

from .config import REDIS_CHANNEL, REDIS_URL

logger = logging.getLogger(__name__)

_client: aioredis.Redis | None = None

VALID_ROOMS = [str(i) for i in range(1, 11)] + ["gridboard"]


class LeaderboardCache:
    def __init__(self) -> None:
        self._data: dict[str, list[dict[str, Any]]] = {r: [] for r in VALID_ROOMS}

    def set(self, room: str, data: list[dict[str, Any]]) -> None:
        self._data[room] = data

    def get(self, room: str) -> list[dict[str, Any]]:
        return self._data.get(room, [])

    def all_events(self) -> dict[str, list[dict[str, Any]]]:
        # idk if u want it this way, or u want a combined leaderboard , lmk
        return {str(i): self._data.get(str(i), []) for i in range(1, 11)}


cache = LeaderboardCache()


async def init_redis() -> None:
    global _client
    _client = aioredis.from_url(REDIS_URL, decode_responses=True)
    await _client.ping()
    logger.info("Redis connected")


async def close_redis() -> None:
    global _client
    if _client:
        await _client.aclose()
        _client = None


async def publish_update(payload: str) -> None:
    if _client is None:
        raise RuntimeError("Redis client is not initialized")
    await _client.publish(REDIS_CHANNEL, payload)


async def redis_listener(manager: Any) -> None:
    while True:
        pubsub = None
        try:
            if _client is None:
                logger.warning("Redis client is not initialized; retrying in 2s")
                await asyncio.sleep(2)
                continue

            client = _client
            pubsub = client.pubsub()
            await pubsub.subscribe(REDIS_CHANNEL)
            async for message in pubsub.listen():
                if message["type"] != "message":
                    continue
                raw: str = message["data"]
                try:
                    parsed = json.loads(raw)
                    event_id = str(parsed["event_id"])

                    cache.set(event_id, parsed["event_data"])

                    await manager.broadcast(
                        event_id,
                        json.dumps({"type": "update", "data": parsed["event_data"]}),
                    )

                    grid_payload = json.dumps({
                        "type": "full_update",
                        "event_id": int(event_id),
                        "events": cache.all_events(),
                    })
                    await manager.broadcast("gridboard", grid_payload)

                except Exception as exc:
                    logger.warning("Bad Redis message: %s", exc)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Redis listener error: %s : retrying in 2s", exc)
            await asyncio.sleep(2)
        finally:
            if pubsub:
                await pubsub.close()
