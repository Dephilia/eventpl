from sqlalchemy import create_engine
from sqlalchemy import event as sqlalchemy_event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)


if engine.dialect.name == "sqlite":

    @sqlalchemy_event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def ensure_sqlite_schema_compatibility() -> None:
    """Apply small, additive upgrades needed by the current SQLite model.

    ``create_all`` does not add columns to an existing local database. These
    nullable Phase 6 fields are therefore added explicitly and remain safe for
    old submissions/queue items.
    """
    if engine.dialect.name != "sqlite":
        _ensure_phase6_columns_for_server(engine)
        return

    # Use the DB-API connection directly for this one-time SQLite DDL. That
    # keeps inspection, PRAGMA changes, and the rebuild out of SQLAlchemy's
    # autobegin state machine. There is exactly one explicit transaction for
    # the table rebuild, and every exit commits or rolls it back before the
    # foreign-key PRAGMA is restored.
    connection = engine.raw_connection()
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA table_info(events)")
        columns = {row[1] for row in cursor.fetchall()}
        connection.commit()
        if not columns or "duplicate_policy" in columns:
            _ensure_phase6_columns(cursor, connection)
            return
        if "allow_duplicates" not in columns:
            cursor.execute(
                "ALTER TABLE events ADD COLUMN duplicate_policy VARCHAR(12) NOT NULL DEFAULT 'event_history'"
            )
            connection.commit()
            _ensure_phase6_columns(cursor, connection)
            return

        # SQLite cannot add a default to an existing NOT NULL column. Rebuild
        # this one small table so new ORM inserts do not still depend on the
        # removed allow_duplicates column, while preserving event rows and
        # translating the old false/true setting to the safe enum equivalents.
        cursor.execute("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            cursor.execute("BEGIN")
            cursor.execute(
                """
                CREATE TABLE events_phase5 (
                    id INTEGER NOT NULL PRIMARY KEY,
                    public_token VARCHAR(64) NOT NULL UNIQUE,
                    name VARCHAR(200) NOT NULL,
                    topic VARCHAR(1000) NOT NULL,
                    event_date VARCHAR(40),
                    status VARCHAR(8) NOT NULL,
                    max_video_duration INTEGER NOT NULL,
                    max_queue_length INTEGER NOT NULL,
                    allow_youtube BOOLEAN NOT NULL,
                    allow_niconico BOOLEAN NOT NULL,
                    duplicate_policy VARCHAR(12) NOT NULL DEFAULT 'event_history',
                    require_approval BOOLEAN NOT NULL,
                    playback_command VARCHAR(20) NOT NULL,
                    playback_command_at DATETIME,
                    playback_errors_cleared_at DATETIME,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
            cursor.execute(
                """
                INSERT INTO events_phase5
                SELECT id, public_token, name, topic, event_date, status,
                       max_video_duration, max_queue_length, allow_youtube,
                       allow_niconico,
                       CASE WHEN allow_duplicates = 1 THEN 'allow_all' ELSE 'event_history' END,
                       require_approval, playback_command, playback_command_at,
                       NULL, created_at, updated_at
                FROM events
                """
            )
            cursor.execute("DROP TABLE events")
            cursor.execute("ALTER TABLE events_phase5 RENAME TO events")
            cursor.execute("CREATE UNIQUE INDEX ix_events_public_token ON events (public_token)")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.execute("PRAGMA foreign_keys=ON")
            connection.commit()
    finally:
        try:
            _ensure_phase6_columns(cursor, connection)
        finally:
            cursor.close()
            connection.close()


def _ensure_phase6_columns(cursor, connection) -> None:
    """Add optional media/error columns without rebuilding user data."""
    for table, definitions in {
        "events": (("playback_errors_cleared_at", "DATETIME"),),
        "submissions": (
            ("title", "VARCHAR(500)"),
            ("channel_name", "VARCHAR(200)"),
            ("thumbnail_url", "VARCHAR(500)"),
        ),
        "queue_items": (
            ("provider_error_code", "VARCHAR(30)"),
            ("normalized_reason", "VARCHAR(80)"),
        ),
    }.items():
        cursor.execute(f"PRAGMA table_info({table})")
        columns = {row[1] for row in cursor.fetchall()}
        if not columns:
            continue
        for name, definition in definitions:
            if name not in columns:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    connection.commit()


def _ensure_phase6_columns_for_server(database_engine) -> None:
    """Apply the same nullable Phase 6 additions to an existing server DB."""
    connection = database_engine.raw_connection()
    cursor = connection.cursor()
    try:
        tables = {"events": (("playback_errors_cleared_at", "DATETIME"),), "submissions": (("title", "VARCHAR(500)"), ("channel_name", "VARCHAR(200)"), ("thumbnail_url", "VARCHAR(500)")), "queue_items": (("provider_error_code", "VARCHAR(30)"), ("normalized_reason", "VARCHAR(80)"))}
        for table, definitions in tables.items():
            cursor.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                (table,),
            )
            columns = {row[0] for row in cursor.fetchall()}
            for name, definition in definitions:
                if name not in columns:
                    cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
