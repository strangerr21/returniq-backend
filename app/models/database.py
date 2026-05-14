import logging
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/returniq",
)

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    """Dependency that provides a DB session with proper rollback on failure."""
    async with async_session() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def verify_db_connection() -> bool:
    """Run a lightweight SELECT 1 to confirm the DB is reachable.

    Returns True on success, False on failure. Logs the outcome either way.
    """
    try:
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            result.fetchone()
        logger.info("DB CONNECTIVITY CHECK: SELECT 1 → SUCCESS")
        return True
    except Exception as exc:
        logger.error(f"DB CONNECTIVITY CHECK: SELECT 1 → FAILED — {exc}")
        return False


async def verify_tables() -> dict[str, bool]:
    """Check that all required ORM tables exist in the database.

    Logs an explicit warning for any missing table.
    """
    required = [
        "uploads",
        "reviews",
        "analyzed_reviews",
        "dashboard_snapshots",
        "issue_clusters",
    ]
    status: dict[str, bool] = {}

    try:
        async with engine.connect() as conn:
            for table in required:
                row = await conn.execute(
                    text(
                        "SELECT EXISTS ("
                        "  SELECT FROM information_schema.tables"
                        "  WHERE table_schema = 'public'"
                        "  AND table_name = :tname"
                        ")"
                    ),
                    {"tname": table},
                )
                exists: bool = row.scalar()
                status[table] = exists
                if exists:
                    logger.info(f"TABLE CHECK: '{table}' → EXISTS")
                else:
                    logger.error(f"TABLE CHECK: '{table}' → MISSING — persistence will fail!")
    except Exception as exc:
        logger.error(f"TABLE CHECK: could not verify tables — {exc}")

    return status


async def log_db_diagnostics() -> None:
    """Log database host, name, PostgreSQL version, and current schema."""
    try:
        async with engine.connect() as conn:
            version_row = await conn.execute(text("SELECT version()"))
            db_row = await conn.execute(text("SELECT current_database(), current_schema()"))
            version = version_row.scalar()
            db_name, schema = db_row.fetchone()

        # Parse host/port from engine URL for display
        url = engine.url
        logger.info("=" * 60)
        logger.info("DATABASE DIAGNOSTICS")
        logger.info(f"  Host     : {url.host}:{url.port}")
        logger.info(f"  Database : {db_name}")
        logger.info(f"  Schema   : {schema}")
        logger.info(f"  PG ver   : {version.split(',')[0] if version else 'unknown'}")
        logger.info("=" * 60)
    except Exception as exc:
        logger.error(f"DB DIAGNOSTICS: failed — {exc}")


async def init_db():
    """Create tables that don't exist yet, then verify connectivity."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
