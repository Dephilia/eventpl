from sqlalchemy import create_engine

import app.db as db_module
from app.models import DuplicatePolicy


def test_legacy_sqlite_events_upgrade_preserves_rows_and_maps_duplicate_flag(tmp_path, monkeypatch):
    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy.sqlite3'}")
    with legacy_engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE events (
                id INTEGER PRIMARY KEY,
                public_token VARCHAR(64) NOT NULL UNIQUE,
                name VARCHAR(200) NOT NULL,
                topic VARCHAR(1000) NOT NULL,
                event_date VARCHAR(40),
                status VARCHAR(8) NOT NULL,
                max_video_duration INTEGER NOT NULL,
                max_queue_length INTEGER NOT NULL,
                allow_youtube BOOLEAN NOT NULL,
                allow_niconico BOOLEAN NOT NULL,
                allow_duplicates BOOLEAN NOT NULL,
                require_approval BOOLEAN NOT NULL,
                playback_command VARCHAR(20) NOT NULL,
                playback_command_at DATETIME,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            INSERT INTO events VALUES
            (1, 'legacy-false', 'Legacy false', '', NULL, 'active', 900, 10, 1, 0, 0, 1, 'none', NULL, '2026-01-01', '2026-01-01'),
            (2, 'legacy-true', 'Legacy true', '', NULL, 'active', 900, 10, 1, 0, 1, 0, 'none', NULL, '2026-01-02', '2026-01-02')
            """
        )

    monkeypatch.setattr(db_module, "engine", legacy_engine)
    db_module.ensure_sqlite_schema_compatibility()

    with legacy_engine.connect() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(events)")}
        rows = connection.exec_driver_sql(
            "SELECT id, public_token, name, duplicate_policy FROM events ORDER BY id"
        ).fetchall()

    assert "allow_duplicates" not in columns
    assert rows == [
        (1, "legacy-false", "Legacy false", DuplicatePolicy.event_history.value),
        (2, "legacy-true", "Legacy true", DuplicatePolicy.allow_all.value),
    ]
    legacy_engine.dispose()
