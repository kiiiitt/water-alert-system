import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator

from core.tree import PipeNode


DB_PATH = Path(__file__).with_name("water-alert-system.db")
SEED_PATH = Path(__file__).with_name("seed.json")


@contextmanager
def _connection(database_path=DB_PATH) -> Iterator[sqlite3.Connection]:
    path = Path(database_path)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(database_path=DB_PATH, seed_path=SEED_PATH) -> None:
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with _connection(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS pipes (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                level INTEGER NOT NULL,
                parent_id TEXT,
                state TEXT NOT NULL DEFAULT 'OPEN',
                partial_level INTEGER NOT NULL DEFAULT 1,
                turns INTEGER,
                reason TEXT,
                eta TEXT,
                scheduled_start TEXT,
                since TEXT,
                coordinates TEXT NOT NULL DEFAULT '[]',
                valve_coordinates TEXT
            );
            CREATE TABLE IF NOT EXISTS log (
                id INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,
                pipe_id TEXT NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                level INTEGER,
                reason TEXT,
                eta TEXT,
                cause_pipe_id TEXT,
                admin_id TEXT
            );
            """
        )
        legacy_log = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='logs'"
        ).fetchone()
        if legacy_log is not None:
            connection.execute(
                """
                INSERT OR IGNORE INTO log
                    (id, timestamp, pipe_id, from_state, to_state, level,
                     reason, eta, cause_pipe_id, admin_id)
                SELECT id, timestamp, pipe_id, from_state, to_state, level,
                       reason, eta, cause_pipe_id, admin_id
                FROM logs
                """
            )
        compatibility_view = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='view' AND name='logs'"
        ).fetchone()
        if compatibility_view is None:
            compatibility_table = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='logs'"
            ).fetchone()
            if compatibility_table is None:
                connection.execute("CREATE VIEW logs AS SELECT * FROM log")
        pipe_count = connection.execute("SELECT COUNT(*) FROM pipes").fetchone()[0]
        if pipe_count == 0:
            with open(seed_path, encoding="utf-8") as seed_file:
                records = json.load(seed_file)
            connection.executemany(
                """
                INSERT INTO pipes (id, name, level, parent_id, state, partial_level,
                                   coordinates, valve_coordinates)
                VALUES (?, ?, ?, ?, 'OPEN', 1, ?, ?)
                """,
                [
                    (
                        record["id"],
                        record["name"],
                        record["level"],
                        record.get("parent_id", record.get("parentId")),
                        json.dumps(record.get("coordinates", [])),
                        json.dumps(record["valve_coordinates"])
                        if record.get("valve_coordinates") is not None else None,
                    )
                    for record in records
                ],
            )


def load_pipes(database_path=DB_PATH) -> list:
    with _connection(database_path) as connection:
        rows = connection.execute("SELECT * FROM pipes ORDER BY rowid").fetchall()
    pipes = []
    for row in rows:
        pipe = dict(row)
        pipe["coordinates"] = json.loads(pipe["coordinates"])
        pipe["valve_coordinates"] = (
            json.loads(pipe["valve_coordinates"])
            if pipe["valve_coordinates"] is not None else None
        )
        pipes.append(pipe)
    return pipes


def _pipe_values(pipe: PipeNode) -> tuple:
    return (
        pipe.id,
        pipe.name,
        pipe.level,
        pipe.parent_id,
        pipe.state,
        pipe.partial_level,
        pipe.turns,
        pipe.reason,
        pipe.eta,
        pipe.scheduled_start,
        pipe.since,
        json.dumps(pipe.coordinates),
        json.dumps(pipe.valve_coordinates)
        if pipe.valve_coordinates is not None else None,
    )


def _save_pipe(connection: sqlite3.Connection, pipe: PipeNode) -> None:
    connection.execute(
        """
        INSERT INTO pipes (id, name, level, parent_id, state, partial_level, turns,
                           reason, eta, scheduled_start, since, coordinates,
                           valve_coordinates)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, level=excluded.level, parent_id=excluded.parent_id,
            state=excluded.state, partial_level=excluded.partial_level,
            turns=excluded.turns, reason=excluded.reason, eta=excluded.eta,
            scheduled_start=excluded.scheduled_start, since=excluded.since,
            coordinates=excluded.coordinates,
            valve_coordinates=excluded.valve_coordinates
        """,
        _pipe_values(pipe),
    )


def _insert_log(connection: sqlite3.Connection, entry: Dict) -> None:
    values = (
        entry["timestamp"],
        entry["pipe_id"],
        entry.get("from_state"),
        entry["to_state"],
        entry.get("level"),
        entry.get("reason"),
        entry.get("eta"),
        entry.get("cause_pipe_id"),
        entry.get("admin_id"),
    )
    if entry.get("id") is not None:
        connection.execute(
            """
            INSERT INTO log (id, timestamp, pipe_id, from_state, to_state, level,
                             reason, eta, cause_pipe_id, admin_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (entry["id"], *values),
        )
    else:
        connection.execute(
            """
            INSERT INTO log (timestamp, pipe_id, from_state, to_state, level,
                             reason, eta, cause_pipe_id, admin_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )


def save_pipe(pipe: PipeNode, database_path=DB_PATH) -> None:
    with _connection(database_path) as connection:
        _save_pipe(connection, pipe)


def append_log(entry: Dict, database_path=DB_PATH) -> int:
    with _connection(database_path) as connection:
        _insert_log(connection, entry)
        if entry.get("id") is not None:
            return int(entry["id"])
        return int(connection.execute(
            "SELECT id FROM log ORDER BY id DESC LIMIT 1"
        ).fetchone()[0])


def save_change(pipe: PipeNode, entry: Dict, database_path=DB_PATH) -> int:
    with _connection(database_path) as connection:
        _save_pipe(connection, pipe)
        _insert_log(connection, entry)
        if entry.get("id") is not None:
            return int(entry["id"])
        return int(connection.execute(
            "SELECT id FROM log ORDER BY id DESC LIMIT 1"
        ).fetchone()[0])


def load_log(database_path=DB_PATH) -> list:
    with _connection(database_path) as connection:
        rows = connection.execute("SELECT * FROM log ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def clear_log(database_path=DB_PATH) -> None:
    with _connection(database_path) as connection:
        connection.execute("DELETE FROM log")