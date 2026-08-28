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
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS event_id INTEGER"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS venue VARCHAR(200)"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS connection_id VARCHAR(36)"))
        await conn.execute(text("ALTER TABLE gridboards ADD COLUMN IF NOT EXISTS connected_at TIMESTAMP"))
        await conn.execute(text("ALTER TABLE scores ADD COLUMN IF NOT EXISTS school VARCHAR(200)"))
        await conn.execute(text("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS username VARCHAR(100) NOT NULL DEFAULT ''"))
        await conn.execute(text("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS role VARCHAR(20)"))
        await conn.execute(text("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS ip_address VARCHAR(80) NOT NULL DEFAULT ''"))
        await conn.execute(text("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'success'"))
        await conn.execute(text("ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS metadata_json JSON NOT NULL DEFAULT '{}'::json"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_audit_logs_timestamp ON audit_logs (timestamp DESC)"))


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise



