import json
import os
from typing import Any

_EVENTS_FILE = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..", "static", "events", "events.json")
) #                                        ^ cd .. cd .. cd ahh lmao


def _load_config() -> dict[int, dict[str, Any]]:
    try:
        with open(_EVENTS_FILE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    result: dict[int, dict[str, Any]] = {}
    for key, value in raw.items():
        if isinstance(value, dict):
            result[int(key)] = value
    return result


EVENTS_CONFIG: dict[int, dict[str, Any]] = _load_config()


def get_event_metadata(event_id: int) -> dict[str, Any]:
    config = EVENTS_CONFIG.get(event_id, {})
    return {
        "id": event_id,
        "name": config.get("name", f"Event {event_id}"),
        "slug": config.get("slug", f"event-{event_id}"),
        "category": config.get("category", ""),
        "team_size": config.get("team_size", ""),
        "poster": config.get("poster", f"/static/events/event-{event_id:02d}.png"),
        "description": config.get("description", f"Event {event_id}"),
        "accent": config.get("accent", "#3b82f6"),
    }