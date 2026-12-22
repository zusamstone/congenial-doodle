"""
Database configuration and connection management
"""
from typing import AsyncGenerator

from loguru import logger
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

from utils.portable_paths import get_database_path, get_logs_dir

# Create async engine
engine = create_async_engine(
    f"sqlite+aiosqlite:///{get_database_path()}",
    echo=False,
)


@event.listens_for(engine.sync_engine, "connect")
def _enable_foreign_keys(connection, _record) -> None:
    """SQLite ignores foreign keys, including cascades, unless asked."""
    connection.execute("PRAGMA foreign_keys=ON")


# Create async session factory
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Base class for all models
Base = declarative_base()


def why_not_saved(error: OperationalError) -> str:
    """The reason that something couldn't be stored, worded for the person."""
    if "disk is full" in str(error.orig):
        return "Your disk is full, so this couldn't be saved. Free some space and try again."
    return f"This couldn't be saved. Details are in {get_logs_dir()}."


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency to get database session
    
    Usage in FastAPI routes:
    @app.get("/items")
    async def get_items(db: AsyncSession = Depends(get_db)):
        ...
    """
    async with async_session_maker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db() -> None:
    """
    Initialize database - create all tables
    """
    logger.info("Initializing database...")
    
    # Import all models to register them with Base
    from database import models  # noqa
    
    async with engine.begin() as conn:
        # Create all tables
        await conn.run_sync(Base.metadata.create_all)
        logger.info("Database tables created")
    
    # Create indexes
    await _create_indexes()
    logger.info("Database initialization complete")


async def _create_indexes() -> None:
    """
    Create database indexes for performance
    """
    indexes = {
        "idx_messages_chat_id": "messages(chat_id)",
        "idx_messages_created_at": "messages(created_at)",
        "idx_chats_updated_at": "chats(updated_at)",
        "idx_chats_folder_id": "chats(folder_id)",
        "idx_chats_pinned": "chats(pinned)",
    }
    async with engine.begin() as conn:
        for name, columns in indexes.items():
            await conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {columns}"))
    logger.info("Database indexes created")


async def close_db() -> None:
    """
    Close database connections
    """
    await engine.dispose()
    logger.info("Database connections closed")
