"""
Database configuration and connection management
"""
from typing import AsyncGenerator, Callable

from loguru import logger
from sqlalchemy import Connection, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base

from utils.portable_paths import get_database_path, get_logs_dir

# Ordered data migrations tracked with PRAGMA user_version.
_MIGRATIONS: list[Callable[[Connection], None]] = []

# Create async engine
engine = create_async_engine(
    f"sqlite+aiosqlite:///{get_database_path()}",
    echo=False,
)


@event.listens_for(engine.sync_engine, "connect")
def _configure_sqlite(connection, _record) -> None:
    """SQLite ignores foreign keys, including cascades, unless asked."""
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=5000")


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


def _column_default_sql(column) -> str:
    """Format a safe SQLite DEFAULT clause for a scalar SQLAlchemy default."""
    if column.default is None or not getattr(column.default, "is_scalar", False):
        return ""
    value = column.default.arg
    if isinstance(value, bool):
        return f" DEFAULT {1 if value else 0}"
    if isinstance(value, (int, float)):
        return f" DEFAULT {value}"
    if isinstance(value, str):
        return " DEFAULT '" + value.replace("'", "''") + "'"
    return ""


def _migrate_schema(connection: Connection) -> None:
    """Add missing columns to existing tables and run pending versioned migrations."""
    for table in Base.metadata.tables.values():
        rows = connection.execute(text(f'PRAGMA table_info("{table.name}")')).fetchall()
        existing = {row[1] for row in rows}
        if not existing:
            continue
        for column in table.columns:
            if column.name in existing:
                continue
            col_type = column.type.compile(dialect=connection.dialect)
            default_sql = _column_default_sql(column)
            null_sql = " NOT NULL" if not column.nullable and default_sql else ""
            logger.info("Adding column {}.{}", table.name, column.name)
            connection.execute(
                text(
                    f'ALTER TABLE "{table.name}" '
                    f'ADD COLUMN "{column.name}" {col_type}{null_sql}{default_sql}'
                )
            )
    version = connection.execute(text("PRAGMA user_version")).scalar() or 0
    for target, migration in enumerate(_MIGRATIONS, start=1):
        if target > version:
            logger.info("Running database migration {}", target)
            migration(connection)
            connection.execute(text(f"PRAGMA user_version = {target}"))


async def init_db() -> None:
    """
    Initialize database - create all tables and apply lightweight migrations
    """
    logger.info("Initializing database...")

    # Import all models to register them with Base
    from database import models  # noqa

    async with engine.begin() as conn:
        # Create all tables
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_migrate_schema)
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
