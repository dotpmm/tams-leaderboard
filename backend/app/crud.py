import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AppSetting, AuditLog, EventDetail, Gridboard, Score, User


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)
    return f"pbkdf2_sha256$600000${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, digest = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(candidate.hex(), digest)
    except (TypeError, ValueError):
        return False


async def fetch_event_leaderboard(db: AsyncSession, event_id: int) -> list[dict[str, Any]]:
    result = await db.execute(
        select(Score.username, Score.score, Score.school)
        .where(Score.event_id == event_id)
        .order_by(Score.score.desc())
    )
    return [{"username": r.username, "score": r.score, "school": r.school} for r in result]


async def log_audit_action(
    db: AsyncSession,
    action: str,
    moderator_username: str | None = None,
    event_id: int | None = None,
    target_username: str | None = None,
    old_value: str | None = None,
    new_value: str | None = None,
    username: str | None = None,
    role: str | None = None,
    ip_address: str | None = None,
    status: str = "success",
    metadata: dict[str, Any] | None = None,
) -> AuditLog:
    actor = username or moderator_username or "anonymous"
    log_entry = AuditLog(
        username=actor,
        role=role,
        ip_address=ip_address or "unknown",
        moderator_username=actor,
        action=action,
        event_id=event_id,
        target_username=target_username,
        old_value=str(old_value) if old_value is not None else None,
        new_value=str(new_value) if new_value is not None else None,
        timestamp=datetime.utcnow(),
        status=status,
        metadata_json=metadata or {},
    )
    db.add(log_entry)
    await db.commit()
    await db.refresh(log_entry)
    return log_entry


async def list_audit_logs(db: AsyncSession, limit: int = 100) -> list[AuditLog]:
    result = await db.scalars(
        select(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit)
    )
    return list(result)


async def upsert_score_with_audit(
    db: AsyncSession,
    moderator_username: str,
    username: str,
    event_id: int,
    score: int,
    ip_address: str | None = None,
    school: str | None = None,
) -> tuple[str, str | None, int]:
    existing = await db.scalar(
        select(Score).where(Score.username == username, Score.event_id == event_id)
    )
    old_score_str = str(existing.score) if existing else None
    action = "SCORE_EDIT" if existing else "SCORE_ADD"

    stmt = (
        pg_insert(Score)
        .values(username=username, event_id=event_id, score=score, school=school)
        .on_conflict_do_update(
            constraint="uq_user_event",
            set_={"score": score, "school": school},
        )
    )
    await db.execute(stmt)
    await db.commit()

    await log_audit_action(
        db,
        moderator_username=moderator_username,
        username=moderator_username,
        role="moderator",
        ip_address=ip_address,
        action=action,
        event_id=event_id,
        target_username=username,
        old_value=old_score_str,
        new_value=str(score),
    )
    return action, old_score_str, score


async def rename_team_with_audit(
    db: AsyncSession,
    moderator_username: str,
    old_username: str,
    new_username: str,
    event_id: int,
    ip_address: str | None = None,
) -> None:
    existing = await db.scalars(
        select(Score).where(Score.username == old_username, Score.event_id == event_id)
    )
    scores_list = list(existing)
    if not scores_list:
        raise ValueError(f"Team '{old_username}' not found in Event {event_id}")

    for s in scores_list:
        s.username = new_username

    await db.commit()

    await log_audit_action(
        db,
        moderator_username=moderator_username,
        username=moderator_username,
        role="moderator",
        ip_address=ip_address,
        action="TEAM_RENAME",
        event_id=event_id,
        target_username=new_username,
        old_value=old_username,
        new_value=new_username,
    )


async def delete_score_with_audit(
    db: AsyncSession,
    moderator_username: str,
    username: str,
    event_id: int,
    ip_address: str | None = None,
) -> bool:
    existing = await db.scalar(
        select(Score).where(Score.username == username, Score.event_id == event_id)
    )
    if not existing:
        return False
    old_score_str = str(existing.score)
    await db.delete(existing)
    await db.commit()

    await log_audit_action(
        db,
        moderator_username=moderator_username,
        username=moderator_username,
        role="moderator",
        ip_address=ip_address,
        action="SCORE_DELETE",
        event_id=event_id,
        target_username=username,
        old_value=old_score_str,
        new_value=None,
    )
    return True


async def get_user_by_username(db: AsyncSession, username: str) -> User | None:
    return await db.scalar(select(User).where(User.username == username))


async def get_user(db: AsyncSession, user_id: int) -> User | None:
    return await db.get(User, user_id)


async def ensure_admin(db: AsyncSession, username: str, password: str) -> None:
    existing = await get_user_by_username(db, username)
    if existing is None:
        db.add(User(username=username, password_hash=hash_password(password), role="admin"))
        await db.commit()


async def create_gridboard_connection(db: AsyncSession, display_name: str) -> Gridboard:
    connection_id = str(uuid.uuid4())
    clean_name = display_name.strip()
    board = await db.scalar(select(Gridboard).where(Gridboard.display_name == clean_name))
    if board is None:
        board = Gridboard(
            display_name=clean_name,
            current_config={"event_ids": list(range(1, 11))},
        )
        db.add(board)
    board.connection_id = connection_id
    board.connected_at = datetime.utcnow()
    board.last_seen = datetime.utcnow()
    await db.commit()
    await db.refresh(board)
    return board


async def get_gridboard_by_connection(db: AsyncSession, connection_id: str) -> Gridboard | None:
    return await db.scalar(select(Gridboard).where(Gridboard.connection_id == connection_id))


async def create_gridboard_for_event(db: AsyncSession, event_id: int, display_name: str) -> Gridboard:
    connection_id = str(uuid.uuid4())
    board = await db.scalar(select(Gridboard).where(Gridboard.event_id == event_id))
    if board is None:
        board = Gridboard(
            display_name=display_name,
            event_id=event_id,
            current_config={"event_ids": list(range(1, 11))},
        )
        db.add(board)
    if board.event_id is None:
        board.event_id = event_id
    board.display_name = display_name
    board.connection_id = connection_id
    board.connected_at = datetime.utcnow()
    board.last_seen = datetime.utcnow()
    await db.commit()
    await db.refresh(board)
    return board


async def reconnect_gridboard(db: AsyncSession, board_id: int, connection_id: str) -> Gridboard | None:
    board = await db.get(Gridboard, board_id)
    if board is None or board.connection_id != connection_id:
        return None
    board.last_seen = datetime.utcnow()
    board.connected_at = datetime.utcnow()
    await db.commit()
    return board


async def disconnect_gridboard(db: AsyncSession, board_id: int) -> Gridboard | None:
    board = await db.get(Gridboard, board_id)
    if board is None:
        return None
    board.connection_id = None
    board.connected_at = None
    await db.commit()
    return board


async def get_setting(db: AsyncSession, key: str) -> str | None:
    return await db.scalar(select(AppSetting.value).where(AppSetting.key == key))


async def set_setting(db: AsyncSession, key: str, value: str) -> None:
    stmt = pg_insert(AppSetting).values(key=key, value=value).on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    await db.execute(stmt)
    await db.commit()


async def list_event_details(db: AsyncSession) -> dict[int, EventDetail]:
    result = await db.scalars(select(EventDetail))
    return {detail.event_id: detail for detail in result}


async def set_event_venue(db: AsyncSession, event_id: int, venue: str) -> EventDetail:
    detail = await db.get(EventDetail, event_id)
    if detail is None:
        detail = EventDetail(event_id=event_id, venue=venue.strip())
        db.add(detail)
    else:
        detail.venue = venue.strip()
    await db.commit()
    await db.refresh(detail)
    return detail


async def create_moderator(db: AsyncSession, username: str, password: str, event_id: int) -> User:
    if await get_user_by_username(db, username):
        raise ValueError("Username is already in use")
    user = User(username=username, password_hash=hash_password(password), role="moderator", event_id=event_id)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def list_moderators(db: AsyncSession) -> list[User]:
    result = await db.scalars(select(User).where(User.role == "moderator").order_by(User.event_id, User.username))
    return list(result)


async def update_moderator(db: AsyncSession, user: User, *, password: str | None = None, active: bool | None = None) -> User:
    if password:
        user.password_hash = hash_password(password)
    if active is not None:
        user.active = active
    await db.commit()
    await db.refresh(user)
    return user


async def gridboard_state(db: AsyncSession, board_id: int) -> Gridboard:
    board = await db.get(Gridboard, board_id)
    if board is None:
        board = Gridboard(id=board_id, current_config={"event_ids": list(range(1, 11))})
        db.add(board)
        await db.commit()
        await db.refresh(board)
    return board


async def list_gridboards(db: AsyncSession) -> list[Gridboard]:
    result = await db.scalars(select(Gridboard).order_by(Gridboard.id))
    return list(result)


async def update_gridboard(db: AsyncSession, board_id: int, mode: str, config: dict[str, Any]) -> Gridboard:
    board = await gridboard_state(db, board_id)
    board.current_mode = mode
    board.current_config = config
    await db.commit()
    await db.refresh(board)
    return board


async def update_gridboards(db: AsyncSession, board_ids: list[int], mode: str, config: dict[str, Any]) -> list[Gridboard]:
    updated: list[Gridboard] = []
    for board_id in board_ids:
        updated.append(await update_gridboard(db, board_id, mode, dict(config)))
    return updated


async def touch_gridboard(db: AsyncSession, board_id: int) -> Gridboard:
    board = await gridboard_state(db, board_id)
    board.last_seen = datetime.utcnow()
    await db.commit()
    return board


_REGISTRATIONS_CANDIDATES = (
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "finalreglist.json")),
    "/app/finalreglist.json",
    os.path.join(os.getcwd(), "finalreglist.json"),
)

_reg_index: dict[str, Any] | None = None
_reg_mtime: float | None = None


def _locate_registrations_file() -> str | None:
    for candidate in _REGISTRATIONS_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def _load_registrations() -> dict[str, Any]:
    """Load finalreglist.json once, rebuilding only if the file changes on disk."""
    global _reg_index, _reg_mtime
    path = _locate_registrations_file()
    try:
        mtime = os.path.getmtime(path) if path else 0.0
    except OSError:
        mtime = 0.0

    if _reg_index is not None and _reg_mtime == mtime:
        return _reg_index

    entries: list[dict[str, Any]] = []
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                name = (entry.get("Member Name") or "").strip()
                if not name:
                    continue
                school = (entry.get("School") or "").strip()
                norm_parts = _normalize(name).split()
                entries.append({
                    "name": name,
                    "school": school,
                    "key": name.lower(),
                    "parts": norm_parts,
                    "key_norm": " ".join(norm_parts),
                })
        except (OSError, ValueError):
            entries = []

    _reg_index = {"entries": entries, "mtime": mtime}
    _reg_mtime = mtime
    return _reg_index


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _score_match(query: str, entry: dict[str, Any]) -> float:
    key = entry["key"]
    if query in key:
        return 100.0 - key.index(query) * 0.1

    parts = entry["parts"]
    q_words = _normalize(query).split()
    if q_words and parts:
        if all(any(wp in p for p in parts) for wp in q_words):
            score = 60.0
            for wp in q_words:
                score += 2.0 + max(len(p) for p in parts if wp in p)
            return min(99.0, score)

    if entry["key_norm"]:
        ratio = SequenceMatcher(None, _normalize(query), entry["key_norm"]).ratio()
        if ratio >= 0.6:
            return ratio * 60.0

    return 0.0


def search_registrations(query: str, limit: int = 8) -> list[dict[str, str]]:
    q = (query or "").strip().lower()
    if not q:
        return []
    data = _load_registrations()
    entries = data["entries"]
    if not entries:
        return []

    scored = []
    for entry in entries:
        score = _score_match(q, entry)
        if score > 0:
            scored.append((score, entry))

    if not scored:
        return []
    scored.sort(key=lambda pair: (-pair[0], pair[1]["key"]))
    return [{"name": e["name"], "school": e["school"]} for _, e in scored[:limit]]


async def search_registrations_async(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Run the CPU-bound search off the event loop so many concurrent mods don't stall it."""
    import asyncio
    return await asyncio.get_running_loop().run_in_executor(
        None, search_registrations, query, limit
    )
