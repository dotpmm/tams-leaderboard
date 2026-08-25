import hashlib
import hmac
import os
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AppSetting, AuditLog, Gridboard, Score, User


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
        select(Score.username, Score.score)
        .where(Score.event_id == event_id)
        .order_by(Score.score.desc())
    )
    return [{"username": r.username, "score": r.score} for r in result]


async def log_audit_action(
    db: AsyncSession,
    moderator_username: str,
    action: str,
    event_id: int | None,
    target_username: str | None,
    old_value: str | None,
    new_value: str | None,
) -> AuditLog:
    log_entry = AuditLog(
        moderator_username=moderator_username,
        action=action,
        event_id=event_id,
        target_username=target_username,
        old_value=str(old_value) if old_value is not None else None,
        new_value=str(new_value) if new_value is not None else None,
        timestamp=datetime.utcnow(),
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
) -> tuple[str, str | None, int]:
    existing = await db.scalar(
        select(Score).where(Score.username == username, Score.event_id == event_id)
    )
    old_score_str = str(existing.score) if existing else None
    action = "SCORE_EDIT" if existing else "SCORE_ADD"

    stmt = (
        pg_insert(Score)
        .values(username=username, event_id=event_id, score=score)
        .on_conflict_do_update(
            constraint="uq_user_event",
            set_={"score": score},
        )
    )
    await db.execute(stmt)
    await db.commit()

    await log_audit_action(
        db,
        moderator_username=moderator_username,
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
        action="SCORE_DELETE",
        event_id=event_id,
        target_username=username,
        old_value=old_score_str,
        new_value=None,
    )
    return True


async def upsert_score(db: AsyncSession, username: str, event_id: int, score: int) -> None:
    stmt = (
        pg_insert(Score)
        .values(username=username, event_id=event_id, score=score)
        .on_conflict_do_update(
            constraint="uq_user_event",
            set_={"score": score},
        )
    )
    await db.execute(stmt)
    await db.commit()


async def get_user_by_username(db: AsyncSession, username: str) -> User | None:
    return await db.scalar(select(User).where(User.username == username))


async def get_user(db: AsyncSession, user_id: int) -> User | None:
    return await db.get(User, user_id)


async def ensure_admin(db: AsyncSession, username: str, password: str) -> None:
    existing = await get_user_by_username(db, username)
    if existing is None:
        db.add(User(username=username, password_hash=hash_password(password), role="admin"))
        await db.commit()


async def ensure_event_moderators(db: AsyncSession, seed: list[tuple[str, str, int]]) -> list[str]:
    created: list[str] = []
    for username, password, event_id in seed:
        if await get_user_by_username(db, username):
            continue
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                role="moderator",
                event_id=event_id,
            )
        )
        created.append(username)
    if created:
        await db.commit()
    return created


async def ensure_gridboards(db: AsyncSession, seed: list[tuple[str, str, int]]) -> list[str]:
    created: list[str] = []
    for username, password, gridboard_id in seed:
        if await get_user_by_username(db, username):
            continue
        db.add(
            User(
                username=username,
                password_hash=hash_password(password),
                role="gridboard",
                gridboard_id=gridboard_id,
            )
        )
        created.append(username)
        await gridboard_state(db, gridboard_id)
    if created:
        await db.commit()
    return created


async def create_gridboard_account(db: AsyncSession, username: str, password: str, gridboard_id: int) -> User:
    if await get_user_by_username(db, username):
        raise ValueError("Username is already in use")
    user = User(username=username, password_hash=hash_password(password), role="gridboard", gridboard_id=gridboard_id)
    db.add(user)
    await gridboard_state(db, gridboard_id)
    await db.commit()
    await db.refresh(user)
    return user


async def get_setting(db: AsyncSession, key: str) -> str | None:
    return await db.scalar(select(AppSetting.value).where(AppSetting.key == key))


async def set_setting(db: AsyncSession, key: str, value: str) -> None:
    stmt = pg_insert(AppSetting).values(key=key, value=value).on_conflict_do_update(index_elements=[AppSetting.key], set_={"value": value})
    await db.execute(stmt)
    await db.commit()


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


async def touch_gridboard(db: AsyncSession, board_id: int) -> Gridboard:
    board = await gridboard_state(db, board_id)
    board.last_seen = datetime.utcnow()
    await db.commit()
    return board
