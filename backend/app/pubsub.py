# this file handles redis
# so basically , when u update the db, it gets updated and broadcasts it to its
# subscriber's 

import asyncio
import json
import logging
from typing import Any

import redis.asyncio as aioredis

from .config import EVENT_COUNT, REDIS_CHANNEL, REDIS_URL, VALID_ROOMS

logger = logging.getLogger(__name__)

_client: aioredis.Redis | None = None


class LeaderboardCache:
    def __init__(self) -> None:
        self._data: dict[str, list[dict[str, Any]]] = {r: [] for r in VALID_ROOMS}

    def set(self, room: str, data: list[dict[str, Any]]) -> None:
        self._data[room] = data

    def get(self, room: str) -> list[dict[str, Any]]:
        return self._data.get(room, [])

    def all_events(self) -> dict[str, list[dict[str, Any]]]:
        return {str(i): self._data.get(str(i), []) for i in range(1, EVENT_COUNT + 1)}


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


async def publish_gridboard_update(board_id: int, state: dict[str, Any]) -> None:
    await publish_update(json.dumps({"type": "gridboard_config", "board_id": board_id, "state": state}))


async def publish_settings_update(settings: dict[str, Any]) -> None:
    await publish_update(json.dumps({"type": "settings_update", "settings": settings}))


async def publish_event_metadata_update(events: list[dict[str, Any]]) -> None:
    await publish_update(json.dumps({"type": "event_metadata_update", "events": events}))


async def publish_admin_event(payload: dict[str, Any]) -> None:
    await publish_update(json.dumps({"type": "admin_event", **payload}))


async def publish_final_winner_update(final_winners: list[dict[str, Any]]) -> None:
    await publish_update(json.dumps({"type": "final_winner_update", "final_winners": final_winners}))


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
                    if parsed.get("type") == "gridboard_config":
                        await manager.broadcast_gridboard(str(parsed["board_id"]), json.dumps({
                            "type": "board_config",
                            "state": parsed["state"],
                            "events": cache.all_events(),
                        }))
                        continue

                    if parsed.get("type") == "settings_update":
                        await manager.broadcast_all_gridboards(json.dumps({
                            "type": "settings_update",
                            "settings": parsed["settings"],
                        }))
                        continue

                    if parsed.get("type") == "event_metadata_update":
                        await manager.broadcast_all_gridboards(json.dumps({
                            "type": "event_metadata_update",
                            "events": parsed["events"],
                        }))
                        continue

                    if parsed.get("type") == "final_winner_update":
                        await manager.broadcast_all_gridboards(json.dumps({
                            "type": "final_winner_update",
                            "final_winners": parsed.get("final_winners", []),
                        }))
                        continue

                    if parsed.get("type") == "admin_event":
                        await manager.broadcast_admin(json.dumps(parsed))
                        continue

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
                    await manager.broadcast_all_gridboards(json.dumps({
                        "type": "leaderboard_update",
                        "event_id": int(event_id),
                        "events": cache.all_events(),
                    }))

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
