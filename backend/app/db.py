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
        ct_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(competitor_teardowns)").fetchall()}
        if ct_cols:
            for col_name, col_def in (
                ("research_mode", "VARCHAR(40) DEFAULT 'topic_discovery'"),
                ("account_style", "VARCHAR(160) DEFAULT ''"),
                ("video_length_sec", "INTEGER"),
                ("avg_cut_sec", "FLOAT"),
                ("hook_0_2s_visual", "TEXT DEFAULT ''"),
                ("hook_0_2s_spoken", "TEXT DEFAULT ''"),
                ("coaching_cues_style", "TEXT DEFAULT ''"),
                ("visual_overlays_used", "TEXT DEFAULT ''"),
                ("audio_music_arc", "TEXT DEFAULT ''"),
                ("adaptable_takeaways", "TEXT DEFAULT '[]'"),
            ):
                if col_name not in ct_cols:
                    conn.exec_driver_sql(f"ALTER TABLE competitor_teardowns ADD COLUMN {col_name} {col_def}")
        vs_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(viral_synthesis_reports)").fetchall()}
        if vs_cols:
            for col_name, col_def in (
                ("research_mode", "VARCHAR(40) DEFAULT 'topic_discovery'"),
                ("push_status", "VARCHAR(40) DEFAULT 'REVIEW_ONLY'"),
                ("staged_takeaways", "TEXT DEFAULT '[]'"),
                ("pushed_rule_ids", "TEXT DEFAULT '[]'"),
            ):
                if col_name not in vs_cols:
                    conn.exec_driver_sql(f"ALTER TABLE viral_synthesis_reports ADD COLUMN {col_name} {col_def}")
        mt_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(music_library_tracks)").fetchall()}
        if mt_cols and "track_role" not in mt_cols:
            conn.exec_driver_sql("ALTER TABLE music_library_tracks ADD COLUMN track_role VARCHAR(40) DEFAULT 'primary_bed'")
        pp_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(production_packets)").fetchall()}
        if pp_cols:
            if "music_direction_json" not in pp_cols:
                conn.exec_driver_sql("ALTER TABLE production_packets ADD COLUMN music_direction_json TEXT DEFAULT '{}'")
            if "packet_history_json" not in pp_cols:
                conn.exec_driver_sql("ALTER TABLE production_packets ADD COLUMN packet_history_json TEXT DEFAULT '[]'")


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
