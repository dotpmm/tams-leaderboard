from typing import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import DATABASE_URL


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



async def init_db() -> None:
    from . import models  # noqa
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS gridboard_id INTEGER"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS display_name VARCHAR(200) NOT NULL DEFAULT ''"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS connection_id VARCHAR(36)"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS connected_at TIMESTAMP"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise



