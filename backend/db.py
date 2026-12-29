from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy import create_engine


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def ensure_column(engine: Engine, table: str, column: str, ddl_type: str) -> None:
    """
    Лёгкая миграция: добавляет недостающую колонку в уже существующую таблицу
    без потери данных (create_all не меняет существующие таблицы).
    """
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return
    if any(item["name"] == column for item in inspector.get_columns(table)):
        return
    with engine.begin() as connection:
        connection.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {ddl_type}'))


def build_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False, "timeout": 30},
            pool_pre_ping=True,
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _connection_record):  # type: ignore[no-untyped-def]
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=30000")
            except Exception:
                pass
            finally:
                cursor.close()

        return engine

    if database_url.startswith("postgresql+psycopg"):
        # Подключение к PostgreSQL (в том числе Supabase).
        # prepare_threshold=None отключает подготовленные выражения на стороне сессии:
        # так работает и Session pooler (5432), и Transaction pooler (6543, PgBouncer).
        return create_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={"prepare_threshold": None, "application_name": "arena"},
            future=True,
        )

    return create_engine(database_url, pool_pre_ping=True, future=True)


def make_session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
