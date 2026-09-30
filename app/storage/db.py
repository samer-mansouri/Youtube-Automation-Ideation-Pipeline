"""SQLite database management, session lifecycle, and schema migration verification."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.storage.models import Base, SchemaVersionModel

CURRENT_SCHEMA_VERSION = "1.0"


class DatabaseSchemaMismatchError(Exception):
    """Raised when the database schema version is incompatible with current code."""

    pass


class DatabaseManager:
    """Manages SQLite engine, connections with WAL pragmas, and session scoping."""

    def __init__(
        self,
        db_path_or_url: str | Path | None = None,
        echo: bool = False,
    ) -> None:
        self.echo = echo
        self._db_path: Path | None = None
        self.url = self._resolve_url_and_path(db_path_or_url)
        self.engine: Engine = self._create_engine()
        self._session_factory = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    @property
    def db_path(self) -> Path | None:
        return self._db_path

    def _resolve_url_and_path(self, target: str | Path | None) -> str:
        if target is None:
            settings = get_settings()
            target = settings.DATABASE_URL

        if isinstance(target, Path):
            self._db_path = target.resolve()
            return f"sqlite:///{self._db_path.as_posix()}"

        target_str = str(target)
        if target_str in (":memory:", "sqlite:///:memory:"):
            self._db_path = None
            return "sqlite:///:memory:"

        if target_str.startswith("sqlite:///"):
            raw_path = target_str[len("sqlite:///") :]
            if raw_path == ":memory:":
                self._db_path = None
                return "sqlite:///:memory:"
            resolved = Path(raw_path).resolve()
            self._db_path = resolved
            return f"sqlite:///{resolved.as_posix()}"

        # Otherwise treat target_str as file path
        resolved = Path(target_str).resolve()
        self._db_path = resolved
        return f"sqlite:///{resolved.as_posix()}"

    def _create_engine(self) -> Engine:
        engine = create_engine(self.url, echo=self.echo)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, connection_record):
            # Disable pysqlite's automatic BEGIN so SQLAlchemy manages transaction boundaries
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.execute("PRAGMA busy_timeout = 5000;")
            cursor.execute("PRAGMA journal_mode = WAL;")
            cursor.execute("PRAGMA synchronous = NORMAL;")
            cursor.close()

        @event.listens_for(engine, "begin")
        def _do_begin(conn):
            # SQLite BEGIN IMMEDIATE to avoid reader-to-writer upgrade deadlocks
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return engine

    def initialize(self) -> None:
        """Create tables if fresh, or verify schema version compatibility."""
        if self._db_path is not None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)

        inspector = inspect(self.engine)
        table_names = inspector.get_table_names()

        if "schema_migrations" not in table_names:
            if table_names:
                backup_target = str(self._db_path) if self._db_path else "memory"
                raise DatabaseSchemaMismatchError(
                    f"Database schema mismatch: missing schema_migrations table (existing tables found). "
                    f"Please back up your database file at '{backup_target}' before migrating."
                )
            # Fresh database: create all tables and record initial migration
            Base.metadata.create_all(self.engine)
            with self.session() as session:
                session.add(
                    SchemaVersionModel(
                        version=CURRENT_SCHEMA_VERSION,
                        applied_at=datetime.now(UTC),
                    )
                )
        else:
            with self.session() as session:
                versions = session.scalars(select(SchemaVersionModel.version)).all()
                if CURRENT_SCHEMA_VERSION not in versions:
                    backup_target = str(self._db_path) if self._db_path else "memory"
                    raise DatabaseSchemaMismatchError(
                        f"Database schema mismatch. Existing versions: {list(versions)}. "
                        f"Expected: '{CURRENT_SCHEMA_VERSION}'. "
                        f"Please back up your database file at '{backup_target}' before migrating."
                    )
            # Ensure any newly added Declarative ORM tables exist
            Base.metadata.create_all(self.engine)
            # Apply additive column migrations for databases created before
            # these columns were added (safe to run on every startup).
            self._apply_additive_migrations()

    def _apply_additive_migrations(self) -> None:
        """Apply safe, additive ALTER TABLE migrations for pre-existing databases.

        Each statement is run independently. SQLite raises ``OperationalError``
        when a column already exists, so we catch and ignore that specific error
        to make every migration idempotent (safe to re-run on every startup).
        """
        additive_stmts = [
            # Stage 10: metadata_json added to duplicate_decisions
            "ALTER TABLE duplicate_decisions ADD COLUMN metadata_json TEXT",
            # Stage 12: qualification added to hooks
            "ALTER TABLE hooks ADD COLUMN qualification TEXT",
            # Stage 13: scenes_json, style_guide_json, evaluation_json added to script_variants
            "ALTER TABLE script_variants ADD COLUMN scenes_json TEXT",
            "ALTER TABLE script_variants ADD COLUMN style_guide_json TEXT",
            "ALTER TABLE script_variants ADD COLUMN evaluation_json TEXT",
            # Stage 15/Harden: origin_mode & quarantine on candidates
            "ALTER TABLE candidates ADD COLUMN origin_mode VARCHAR(32) DEFAULT 'live'",
            "ALTER TABLE candidates ADD COLUMN is_quarantined BOOLEAN DEFAULT 0",
            "ALTER TABLE candidates ADD COLUMN quarantine_reason TEXT",
            # origin_mode & discovery_run_id on candidate_sightings
            "ALTER TABLE candidate_sightings ADD COLUMN origin_mode VARCHAR(32) DEFAULT 'live'",
            "ALTER TABLE candidate_sightings ADD COLUMN discovery_run_id VARCHAR(64)",
            # resolved_url, http_status, etc. on source_documents
            "ALTER TABLE source_documents ADD COLUMN resolved_url VARCHAR(1024)",
            "ALTER TABLE source_documents ADD COLUMN origin_mode VARCHAR(32) DEFAULT 'live'",
            "ALTER TABLE source_documents ADD COLUMN http_status INTEGER",
            "ALTER TABLE source_documents ADD COLUMN is_primary_candidate_url BOOLEAN DEFAULT 0",
            "ALTER TABLE source_documents ADD COLUMN response_headers_json TEXT DEFAULT '{}'",
            # Milestone 7: engine & routing_mode on batch_runs
            "ALTER TABLE batch_runs ADD COLUMN engine VARCHAR(32) DEFAULT 'legacy'",
            "ALTER TABLE batch_runs ADD COLUMN routing_mode VARCHAR(32) DEFAULT 'fixed'",
            # Milestone 5/11: campaign_id on batch_runs
            "ALTER TABLE batch_runs ADD COLUMN campaign_id VARCHAR(64)",
        ]
        with self.engine.connect() as conn:
            for stmt in additive_stmts:
                try:
                    conn.exec_driver_sql(stmt)
                    conn.exec_driver_sql("COMMIT")
                except Exception:
                    # Column already exists or table doesn't exist yet — both fine.
                    try:
                        conn.exec_driver_sql("ROLLBACK")
                    except Exception:
                        pass

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        """Context manager for atomic session operations."""
        sess: Session = self._session_factory()
        try:
            yield sess
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    def close(self) -> None:
        """Dispose of the engine connection pool (vital on Windows to release file locks)."""
        self.engine.dispose()
