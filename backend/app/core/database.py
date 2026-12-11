import logging

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

logger = logging.getLogger("ziyo.db")

from app.core.config import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DATABASE_ECHO,
    poolclass=NullPool if "sqlite" in settings.DATABASE_URL else None,
    future=True,
)

async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    async with async_session_maker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


def _add_missing_columns(sync_conn) -> None:
    """Mavjud jadvallarga yetishmayotgan ustunlarni qo'shadi (faqat ADD COLUMN).

    create_all mavjud jadvalni o'zgartirmaydi, shuning uchun eski SQLite
    bazada yangi ustunlar (masalan materials.user_id) bo'lmasa ORM xato
    beradi. Bu funksiya faqat ustun qo'shadi — hech narsani o'chirmaydi,
    mavjud ma'lumotga tegmaydi. NOT NULL ustun server_default siz qo'shilsa,
    bazada nullable qilib qo'shiladi (yangi yozuvlarda ORM default to'ldiradi).
    """
    inspector = inspect(sync_conn)
    existing_tables = set(inspector.get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue  # create_all bu jadvalni allaqachon yaratgan
        existing_cols = {c["name"] for c in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_cols:
                continue
            col_type = column.type.compile(dialect=sync_conn.dialect)
            stmt = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'
            if not column.nullable and column.server_default is not None:
                stmt += " NOT NULL"
            elif not column.nullable:
                logger.warning(
                    "Adding NOT NULL column %s.%s as nullable (no server_default)",
                    table.name, column.name,
                )
            sync_conn.execute(text(stmt))
            logger.info("Added missing column %s.%s", table.name, column.name)


async def init_db() -> None:
    import app.models  # noqa: F401 — barcha modellar metadata ga tushishi uchun
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


async def close_db() -> None:
    await engine.dispose()