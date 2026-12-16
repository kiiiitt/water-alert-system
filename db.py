import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from core.tree import PipeNode


DB_PATH = Path(__file__).with_name("water-alert-system.db")
SEED_PATH = Path(__file__).with_name("seed.json")


class DuplicateSubscriberError(ValueError):
    pass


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
            CREATE TABLE IF NOT EXISTS subscribers (
                email TEXT NOT NULL,
                purok_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                unsubscribe_token TEXT NOT NULL UNIQUE,
                UNIQUE (email, purok_id)
            );
            """
        )
        connection.execute(
            "UPDATE pipes SET reason = NULL WHERE state = 'OPEN' AND reason IS NOT NULL"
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
        elif Path(seed_path).exists():
            with open(seed_path, encoding="utf-8") as seed_file:
                records = json.load(seed_file)
            _sync_seed_coordinates(connection, records)


def _sync_seed_coordinates(connection: sqlite3.Connection, records: list) -> None:
    for record in records:
        if "coordinates" in record:
            connection.execute(
                "UPDATE pipes SET coordinates = ? WHERE id = ?",
                (json.dumps(record["coordinates"] or []), record["id"]),
            )
        if "valve_coordinates" in record:
            valve = record["valve_coordinates"]
            connection.execute(
                "UPDATE pipes SET valve_coordinates = ? WHERE id = ?",
                (json.dumps(valve) if valve is not None else None, record["id"]),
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


def add_subscriber(email: str, purok_id: str, database_path=DB_PATH) -> str:
    if not isinstance(email, str) or not isinstance(purok_id, str):
        raise ValueError("Email and purok are required")
    email = email.strip().lower()
    purok_id = purok_id.strip()
    if "@" not in email or "." not in email:
        raise ValueError("Enter a valid email address")
    if not purok_id:
        raise ValueError("Purok is required")

    token = secrets.token_urlsafe(32)
    created_at = datetime.now().isoformat(timespec="seconds")
    with _connection(database_path) as connection:
        pipe = connection.execute(
            "SELECT level FROM pipes WHERE id = ?",
            (purok_id,),
        ).fetchone()
        if pipe is None or pipe["level"] != 2:
            raise ValueError("Only purok pipes can have subscribers")
        duplicate = connection.execute(
            "SELECT 1 FROM subscribers WHERE email = ? AND purok_id = ?",
            (email, purok_id),
        ).fetchone()
        if duplicate is not None:
            raise DuplicateSubscriberError("Already subscribed to this purok")
        try:
            connection.execute(
                """
                INSERT INTO subscribers (email, purok_id, created_at, unsubscribe_token)
                VALUES (?, ?, ?, ?)
                """,
                (email, purok_id, created_at, token),
            )
        except sqlite3.IntegrityError as error:
            duplicate = connection.execute(
                "SELECT 1 FROM subscribers WHERE email = ? AND purok_id = ?",
                (email, purok_id),
            ).fetchone()
            if duplicate is not None:
                raise DuplicateSubscriberError(
                    "Already subscribed to this purok"
                ) from error
            raise
    return token


def get_subscribers(purok_id: str, database_path=DB_PATH) -> List[str]:
    with _connection(database_path) as connection:
        rows = connection.execute(
            "SELECT email FROM subscribers WHERE purok_id = ? ORDER BY rowid",
            (purok_id,),
        ).fetchall()
    return [row["email"] for row in rows]


def load_subscribers(database_path=DB_PATH) -> Dict[str, List[str]]:
    with _connection(database_path) as connection:
        rows = connection.execute(
            "SELECT purok_id, email FROM subscribers ORDER BY rowid"
        ).fetchall()
    subscribers_by_purok: Dict[str, List[str]] = {}
    for row in rows:
        subscribers_by_purok.setdefault(row["purok_id"], []).append(row["email"])
    return subscribers_by_purok


def load_subscriber_tokens(database_path=DB_PATH) -> Dict[str, Dict[str, str]]:
    with _connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT purok_id, email, unsubscribe_token
            FROM subscribers
            ORDER BY rowid
            """
        ).fetchall()
    tokens_by_purok: Dict[str, Dict[str, str]] = {}
    for row in rows:
        tokens_by_purok.setdefault(row["purok_id"], {})[row["email"]] = (
            row["unsubscribe_token"]
        )
    return tokens_by_purok


def remove_subscriber(
    token: str, database_path=DB_PATH
) -> Optional[Tuple[str, str]]:
    with _connection(database_path) as connection:
        row = connection.execute(
            "SELECT purok_id, email FROM subscribers WHERE unsubscribe_token = ?",
            (token,),
        ).fetchone()
        if row is None:
            return None
        connection.execute(
            "DELETE FROM subscribers WHERE unsubscribe_token = ?",
            (token,),
        )
    return row["purok_id"], row["email"]


def clear_log(database_path=DB_PATH) -> None:
    with _connection(database_path) as connection:
        connection.execute("DELETE FROM log")