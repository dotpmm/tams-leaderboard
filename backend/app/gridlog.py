"""Structured logging for gridboard state changes.

Integrates with the existing Python logging system rather than creating a
parallel one. Emits a single-line JSON record per state change so that every
transition can be traced end-to-end (scheduled vs actual execution, success,
failure, affected board IDs, previous/new state, and source).
"""

import json
import logging
from typing import Any

logger = logging.getLogger("tams.gridstate")


def log_state_change(
    *,
    board_id: int | None = None,
    board_ids: list[int] | None = None,
    event_id: int | None = None,
    venue: str | None = None,
    prev_mode: str | None = None,
    new_mode: str | None = None,
    prev_config: dict[str, Any] | None = None,
    new_config: dict[str, Any] | None = None,
    operation: str | None = None,
    source: str | None = None,
    scheduled_time: str | None = None,
    status: str = "success",
    error: str | None = None,
    level: int = logging.INFO,
) -> None:
    record: dict[str, Any] = {
        "event": "gridboard_state_change",
        "board_id": board_id,
        "board_ids": board_ids,
        "event_id": event_id,
        "venue": venue,
        "previous_state": _state(prev_mode, prev_config),
        "new_state": _state(new_mode, new_config),
        "operation": operation,
        "source": source,
        "scheduled_time": scheduled_time,
        "status": status,
        "error": error,
    }
    if status == "failed" or error:
        level = logging.ERROR
    logger.log(level, json.dumps(record, default=str, ensure_ascii=False))


def _state(mode: str | None, config: dict[str, Any] | None) -> dict[str, Any] | None:
    if mode is None:
        return None
    return {"mode": mode, "config": config or {}}
