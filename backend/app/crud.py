from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Score


async def fetch_event_leaderboard(db: AsyncSession, event_id: int) -> list[dict[str, Any]]:
    result = await db.execute(
        select(Score.username, Score.score)
        .where(Score.event_id == event_id)
        .order_by(Score.score.desc())
    )
    return [{"username": r.username, "score": r.score} for r in result]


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
