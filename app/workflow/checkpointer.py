"""Persistent SQLite checkpointer for LangGraph candidate execution workflow.

Provides process-crash recovery and schema compatibility checks across workflow state restorations.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

CURRENT_GRAPH_SCHEMA_VERSION = "1.0.0"


def _make_json_safe(obj: Any) -> Any:
    """Recursively sanitize complex or non-msgpack-serializable types into primitives."""
    if isinstance(obj, dict):
        return {k: _make_json_safe(v) for k, v in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [_make_json_safe(v) for v in obj]
    elif hasattr(obj, "unicode_string"):
        return str(obj)
    elif hasattr(obj, "__fspath__"):
        return str(obj)
    elif hasattr(obj, "model_dump"):
        return _make_json_safe(obj.model_dump(mode="json"))
    elif hasattr(obj, "value") and not isinstance(obj, (int, float, bool)):
        return obj.value
    return obj


class SQLiteGraphCheckpointer(BaseCheckpointSaver):
    """SQLite-backed persistent checkpointer for LangGraph state machines."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        serde: SerializerProtocol | None = None,
    ) -> None:
        super().__init__(serde=serde or JsonPlusSerializer())
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS langgraph_checkpoints (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    parent_checkpoint_id TEXT,
                    type TEXT,
                    metadata_type TEXT NOT NULL DEFAULT 'json',
                    checkpoint BLOB NOT NULL,
                    metadata BLOB NOT NULL,
                    schema_version TEXT NOT NULL DEFAULT '1.0.0',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
                )

                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS langgraph_writes (
                    thread_id TEXT NOT NULL,
                    checkpoint_ns TEXT NOT NULL DEFAULT '',
                    checkpoint_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    idx INTEGER NOT NULL,
                    channel TEXT NOT NULL,
                    type TEXT,
                    value BLOB NOT NULL,
                    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                )

                """
            )
            conn.commit()

    def get_tuple(self, config: dict[str, Any]) -> CheckpointTuple | None:
        """Get a checkpoint tuple from SQLite database."""
        configurable = config.get("configurable", {})
        thread_id = configurable.get("thread_id")
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = configurable.get("checkpoint_id")

        if not thread_id:
            return None

        with self._lock, self._get_connection() as conn:
            if checkpoint_id:
                row = conn.execute(
                    """
                    SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, metadata_type, checkpoint, metadata, schema_version
                    FROM langgraph_checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                    """,
                    (thread_id, checkpoint_ns, checkpoint_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, metadata_type, checkpoint, metadata, schema_version
                    FROM langgraph_checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ?
                    ORDER BY checkpoint_id DESC
                    LIMIT 1
                    """,
                    (thread_id, checkpoint_ns),
                ).fetchone()

            if not row:
                return None

            schema_ver = row["schema_version"]
            if schema_ver != CURRENT_GRAPH_SCHEMA_VERSION:
                raise ValueError(
                    f"STATE_INCOMPATIBLE: Checkpoint graph schema version '{schema_ver}' "
                    f"is incompatible with current version '{CURRENT_GRAPH_SCHEMA_VERSION}'."
                )

            type_str = row["type"] or "json"
            meta_type = row["metadata_type"] or "json"
            raw_ckpt = bytes(row["checkpoint"]) if row["checkpoint"] is not None else b""
            raw_meta = bytes(row["metadata"]) if row["metadata"] is not None else b""

            checkpoint = self.serde.loads_typed((type_str, raw_ckpt))
            metadata = self.serde.loads_typed((meta_type, raw_meta))

            # Fetch pending writes if any
            writes_rows = conn.execute(
                """
                SELECT task_id, channel, value, type
                FROM langgraph_writes
                WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                ORDER BY task_id, idx
                """,
                (thread_id, checkpoint_ns, row["checkpoint_id"]),
            ).fetchall()

            pending_writes = []
            for w in writes_rows:
                w_type = w["type"] or "json"
                w_val = bytes(w["value"]) if w["value"] is not None else b""
                pending_writes.append(
                    (w["task_id"], w["channel"], self.serde.loads_typed((w_type, w_val)))
                )

            parent_config = (
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": row["parent_checkpoint_id"],
                    }
                }
                if row["parent_checkpoint_id"]
                else None
            )

            return CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": row["checkpoint_id"],
                    }
                },
                checkpoint=checkpoint,
                metadata=metadata,
                parent_config=parent_config,
                pending_writes=pending_writes,
            )

    def list(
        self,
        config: dict[str, Any] | None,
        *,
        filter: dict[str, Any] | None = None,
        before: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        """List checkpoints from SQLite database matching filters."""
        if not config:
            return

        configurable = config.get("configurable", {})
        thread_id = configurable.get("thread_id")
        checkpoint_ns = configurable.get("checkpoint_ns", "")

        if not thread_id:
            return

        query = """
            SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, checkpoint, metadata, schema_version
            FROM langgraph_checkpoints
            WHERE thread_id = ? AND checkpoint_ns = ?
        """
        params: list[Any] = [thread_id, checkpoint_ns]

        if before and before.get("configurable", {}).get("checkpoint_id"):
            query += " AND checkpoint_id < ?"
            params.append(before["configurable"]["checkpoint_id"])

        query += " ORDER BY checkpoint_id DESC"
        with self._lock, self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            for row in rows:
                type_str = row["type"] or "json"
                raw_ckpt = bytes(row["checkpoint"]) if row["checkpoint"] is not None else b""
                raw_meta = bytes(row["metadata"]) if row["metadata"] is not None else b""

                checkpoint = self.serde.loads_typed((type_str, raw_ckpt))
                metadata = self.serde.loads_typed(("json", raw_meta))

                yield CheckpointTuple(
                    config={
                        "configurable": {
                            "thread_id": thread_id,
                            "checkpoint_ns": checkpoint_ns,
                            "checkpoint_id": row["checkpoint_id"],
                        }
                    },
                    checkpoint=checkpoint,
                    metadata=metadata,
                    parent_config=(
                        {
                            "configurable": {
                                "thread_id": thread_id,
                                "checkpoint_ns": checkpoint_ns,
                                "checkpoint_id": row["parent_checkpoint_id"],
                            }
                        }
                        if row["parent_checkpoint_id"]
                        else None
                    ),
                )

    def put(
        self,
        config: dict[str, Any],
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: dict[str, Any],
    ) -> dict[str, Any]:
        """Save a checkpoint to SQLite database."""
        configurable = config.get("configurable", {})
        thread_id = configurable.get("thread_id")
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = checkpoint["id"]
        parent_checkpoint_id = configurable.get("checkpoint_id")

        safe_ckpt = _make_json_safe(checkpoint)
        safe_meta = _make_json_safe(metadata)
        type_str, ckpt_bytes = self.serde.dumps_typed(safe_ckpt)
        meta_type, meta_bytes = self.serde.dumps_typed(safe_meta)

        with self._lock, self._get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO langgraph_checkpoints
                (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, metadata_type, checkpoint, metadata, schema_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread_id,
                    checkpoint_ns,
                    checkpoint_id,
                    parent_checkpoint_id,
                    type_str,
                    meta_type,
                    ckpt_bytes,
                    meta_bytes,
                    CURRENT_GRAPH_SCHEMA_VERSION,
                ),
            )
            conn.commit()

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    def put_writes(
        self,
        config: dict[str, Any],
        writes: Sequence[tuple[str, Any]],
        task_id: str,
    ) -> None:
        """Save intermediate writes to SQLite database."""
        configurable = config.get("configurable", {})
        thread_id = configurable.get("thread_id")
        checkpoint_ns = configurable.get("checkpoint_ns", "")
        checkpoint_id = configurable.get("checkpoint_id")

        if not thread_id or not checkpoint_id:
            return

        with self._lock, self._get_connection() as conn:
            for idx, (channel, value) in enumerate(writes):
                safe_val = _make_json_safe(value)
                w_type, w_bytes = self.serde.dumps_typed(safe_val)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO langgraph_writes
                    (thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        thread_id,
                        checkpoint_ns,
                        checkpoint_id,
                        task_id,
                        idx,
                        channel,
                        w_type,
                        w_bytes,
                    ),
                )
            conn.commit()
