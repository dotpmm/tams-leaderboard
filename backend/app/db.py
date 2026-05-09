from typing import Any, AsyncGenerator

from sqlalchemy import Index, Integer, String, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .config import DATABASE_URL


# josh, lmk DO specific configs for this
engine = create_async_engine(
    DATABASE_URL,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    class_=AsyncSession,
)


class Base(DeclarativeBase):
    pass


class Score(Base):
    __tablename__ = "scores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(100), nullable=False)
    event_id: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("username", "event_id", name="uq_user_event"),
        Index("idx_scores_event_score", "event_id", "score"),
    )


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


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
