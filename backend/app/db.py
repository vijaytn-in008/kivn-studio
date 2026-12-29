from __future__ import annotations

from collections.abc import Generator
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def make_engine(db_path: str | None = None) -> Engine:
    target = db_path or str(settings.db_path)
    if target != ":memory:":
        from pathlib import Path

        Path(target).parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{target}" if target != ":memory:" else "sqlite:///:memory:"
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        if target != ":memory:":
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.close()

    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _ensure_phase2_columns(target_engine: Engine) -> None:
    """Idempotently add new Phase 2/3 columns on existing SQLite DBs without losing data."""
    with target_engine.begin() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(assets)").fetchall()}
        if cols:
            if "usage_count" not in cols:
                conn.exec_driver_sql("ALTER TABLE assets ADD COLUMN usage_count INTEGER DEFAULT 0")
            if "last_used_at" not in cols:
                conn.exec_driver_sql("ALTER TABLE assets ADD COLUMN last_used_at DATETIME")
        pub_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(publishing_records)").fetchall()}
        if pub_cols and "synthetic_content_disclosed" not in pub_cols:
            conn.exec_driver_sql("ALTER TABLE publishing_records ADD COLUMN synthetic_content_disclosed BOOLEAN DEFAULT 0")
        cb_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(channel_brains)").fetchall()}
        if cb_cols:
            if "editing_profile_json" not in cb_cols:
                conn.exec_driver_sql("ALTER TABLE channel_brains ADD COLUMN editing_profile_json TEXT DEFAULT '{}'")
            if "audio_profile_json" not in cb_cols:
                conn.exec_driver_sql("ALTER TABLE channel_brains ADD COLUMN audio_profile_json TEXT DEFAULT '{}'")
            if "emotions_json" not in cb_cols:
                conn.exec_driver_sql("ALTER TABLE channel_brains ADD COLUMN emotions_json TEXT DEFAULT '[]'")
            if "props_library_json" not in cb_cols:
                conn.exec_driver_sql("ALTER TABLE channel_brains ADD COLUMN props_library_json TEXT DEFAULT '[]'")
        proj_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()}
        if proj_cols and "source_concept_key" not in proj_cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN source_concept_key VARCHAR(220)")


def init_db(target_engine: Engine | None = None) -> None:
    from app import models  # noqa: F401 — ensure ORM metadata is registered

    eng = target_engine or engine
    settings.ensure_directories()
    Base.metadata.create_all(bind=eng)
    _ensure_phase2_columns(eng)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
