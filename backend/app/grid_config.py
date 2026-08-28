import json
import os
from typing import Any

_GRID_FILE = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..", "grid_converted.json")
)


def _load_grid() -> dict[int, dict[str, Any]]:
    try:
        with open(_GRID_FILE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    result: dict[int, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            event_id = int(item["EventID"])
        except (KeyError, TypeError, ValueError):
            continue
        result[event_id] = {
            "event": str(item.get("Event", "") or "").strip(),
            "building": str(item.get("Building", "") or "").strip(),
            "venue": str(item.get("Venue", "") or "").strip(),
        }
    return result


def _load_event_lookup() -> dict[str, int]:
    result: dict[str, int] = {}
    for event_id in GRID_EVENTS:
        result[str(event_id)] = event_id
    return result


GRID_EVENTS: dict[int, dict[str, Any]] = _load_grid()
EVENT_ID_LOOKUP: dict[str, int] = _load_event_lookup()


def parse_event_identifier(value: str) -> int | None:
    raw = (value or "").strip().lower()
    raw = raw.removeprefix("event").strip(" _-")
    if raw and raw.isdigit():
        event_id = int(raw)
        return event_id if event_id in GRID_EVENTS else None
    return EVENT_ID_LOOKUP.get(raw)