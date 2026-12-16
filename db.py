import hashlib
import json
import math
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from core.tree import PipeNode


DB_PATH = Path(__file__).with_name("water-alert-system.db")
SEED_PATH = Path(__file__).with_name("seed.json")

VERIFICATION_TTL = timedelta(hours=24)
RESEND_COOLDOWN = timedelta(seconds=60)
VERIFICATION_RETENTION = timedelta(days=7)


class DuplicateSubscriberError(ValueError):
    pass


class VerificationError(ValueError):
    MESSAGES = {
        "invalid": "This verification link is not valid. It may have been cancelled or mistyped.",
        "used": "This verification link has already been used.",
        "replaced": "A newer verification link was sent, so this one no longer works.",
        "expired": "This verification link has expired. Request a new one from the water alert page.",
        "conflict": "That email address is already subscribed to this zone, so nothing was changed.",
    }

    def __init__(self, reason: str) -> None:
        super().__init__(self.MESSAGES[reason])
        self.reason = reason


class ResendTooSoonError(ValueError):
    def __init__(self, retry_after: int) -> None:
        super().__init__(
            "A verification email was just sent. "
            f"Please wait {retry_after} seconds before requesting another."
        )
        self.retry_after = retry_after


class PendingSubscriptionError(ValueError):
    pass


class SubscriptionNotFoundError(LookupError):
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
            CREATE TABLE IF NOT EXISTS email_verifications (
                token_hash TEXT PRIMARY KEY,
                unsubscribe_token TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('subscribe', 'change')),
                email TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                replaced_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_email_verifications_subscription
                ON email_verifications (unsubscribe_token);
            """
        )
        subscriber_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(subscribers)")
        }
        if "verified_at" not in subscriber_columns:
            connection.execute("ALTER TABLE subscribers ADD COLUMN verified_at TEXT")
            connection.execute(
                "UPDATE subscribers SET verified_at = created_at"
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


def _now(value: Optional[datetime]) -> datetime:
    return value if value is not None else datetime.now()


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise ValueError("Email and purok are required")
    email = email.strip().lower()
    if (
        "@" not in email
        or "." not in email
        or len(email) > 254
        or any(character.isspace() for character in email)
    ):
        raise ValueError("Enter a valid email address")
    return email


def _clean_purok(purok_id: str) -> str:
    if not isinstance(purok_id, str):
        raise ValueError("Email and purok are required")
    purok_id = purok_id.strip()
    if not purok_id:
        raise ValueError("Purok is required")
    return purok_id


def _insert_subscriber(
    connection: sqlite3.Connection,
    email: str,
    purok_id: str,
    now: datetime,
    verified: bool,
) -> str:
    pipe = connection.execute(
        "SELECT level FROM pipes WHERE id = ?", (purok_id,)
    ).fetchone()
    if pipe is None or pipe["level"] != 2:
        raise ValueError("Only purok pipes can have subscribers")
    token = secrets.token_urlsafe(32)
    stamp = _stamp(now)
    try:
        connection.execute(
            """
            INSERT INTO subscribers
                (email, purok_id, created_at, unsubscribe_token, verified_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (email, purok_id, stamp, token, stamp if verified else None),
        )
    except sqlite3.IntegrityError as error:
        raise DuplicateSubscriberError("Already subscribed to this purok") from error
    return token


def _issue_verification(
    connection: sqlite3.Connection,
    subscription_token: str,
    kind: str,
    email: str,
    now: datetime,
    ttl: timedelta,
) -> str:
    stamp = _stamp(now)
    connection.execute(
        """
        UPDATE email_verifications SET replaced_at = ?
        WHERE unsubscribe_token = ? AND kind = ?
          AND used_at IS NULL AND replaced_at IS NULL
        """,
        (stamp, subscription_token, kind),
    )
    token = secrets.token_urlsafe(32)
    connection.execute(
        """
        INSERT INTO email_verifications
            (token_hash, unsubscribe_token, kind, email, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            _hash_token(token), subscription_token, kind, email,
            stamp, _stamp(now + ttl),
        ),
    )
    return token


def _check_resend_cooldown(
    connection: sqlite3.Connection,
    subscription_token: str,
    now: datetime,
    cooldown: timedelta,
) -> None:
    latest = connection.execute(
        """
        SELECT created_at FROM email_verifications
        WHERE unsubscribe_token = ?
        ORDER BY created_at DESC, rowid DESC LIMIT 1
        """,
        (subscription_token,),
    ).fetchone()
    if latest is None:
        return
    remaining = cooldown - (now - datetime.fromisoformat(latest["created_at"]))
    if remaining > timedelta(0):
        raise ResendTooSoonError(max(1, math.ceil(remaining.total_seconds())))


def _purge_expired(connection: sqlite3.Connection, now: datetime) -> None:
    stamp = _stamp(now)
    connection.execute(
        """
        DELETE FROM subscribers
        WHERE verified_at IS NULL
          AND EXISTS (
              SELECT 1 FROM email_verifications v
              WHERE v.unsubscribe_token = subscribers.unsubscribe_token
                AND v.kind = 'subscribe'
          )
          AND NOT EXISTS (
              SELECT 1 FROM email_verifications v
              WHERE v.unsubscribe_token = subscribers.unsubscribe_token
                AND v.kind = 'subscribe'
                AND v.used_at IS NULL AND v.replaced_at IS NULL
                AND v.expires_at > ?
          )
        """,
        (stamp,),
    )
    connection.execute(
        "DELETE FROM email_verifications WHERE expires_at < ?",
        (_stamp(now - VERIFICATION_RETENTION),),
    )


def purge_expired_verifications(database_path=DB_PATH, now=None) -> None:
    with _connection(database_path) as connection:
        _purge_expired(connection, _now(now))


def add_subscriber(
    email: str,
    purok_id: str,
    database_path=DB_PATH,
    verified: bool = True,
    now: Optional[datetime] = None,
) -> str:
    """Create a subscription directly; normal signups use start_subscription."""
    email = normalize_email(email)
    purok_id = _clean_purok(purok_id)
    with _connection(database_path) as connection:
        return _insert_subscriber(
            connection, email, purok_id, _now(now), verified
        )


def start_subscription(
    email: str,
    purok_id: str,
    database_path=DB_PATH,
    now: Optional[datetime] = None,
    ttl: timedelta = VERIFICATION_TTL,
    cooldown: timedelta = RESEND_COOLDOWN,
) -> Dict[str, object]:
    email = normalize_email(email)
    purok_id = _clean_purok(purok_id)
    now = _now(now)
    with _connection(database_path) as connection:
        _purge_expired(connection, now)
        existing = connection.execute(
            """
            SELECT unsubscribe_token, verified_at FROM subscribers
            WHERE email = ? AND purok_id = ?
            """,
            (email, purok_id),
        ).fetchone()
        if existing is not None and existing["verified_at"] is not None:
            raise DuplicateSubscriberError("Already subscribed to this purok")
        if existing is None:
            token = _insert_subscriber(connection, email, purok_id, now, False)
            created = True
        else:
            token = existing["unsubscribe_token"]
            _check_resend_cooldown(connection, token, now, cooldown)
            created = False
        verification_token = _issue_verification(
            connection, token, "subscribe", email, now, ttl
        )
    return {
        "email": email,
        "purok_id": purok_id,
        "unsubscribe_token": token,
        "verification_token": verification_token,
        "created": created,
    }


def start_email_change(
    unsubscribe_token: str,
    new_email: str,
    database_path=DB_PATH,
    now: Optional[datetime] = None,
    ttl: timedelta = VERIFICATION_TTL,
    cooldown: timedelta = RESEND_COOLDOWN,
) -> Dict[str, object]:
    if not isinstance(unsubscribe_token, str) or not unsubscribe_token:
        raise SubscriptionNotFoundError("Subscription not found")
    new_email = normalize_email(new_email)
    now = _now(now)
    with _connection(database_path) as connection:
        _purge_expired(connection, now)
        subscription = connection.execute(
            """
            SELECT email, purok_id, verified_at FROM subscribers
            WHERE unsubscribe_token = ?
            """,
            (unsubscribe_token,),
        ).fetchone()
        if subscription is None:
            raise SubscriptionNotFoundError("Subscription not found")
        if subscription["verified_at"] is None:
            raise PendingSubscriptionError(
                "Verify your current email address before changing it."
            )
        if subscription["email"] == new_email:
            raise ValueError("That is already the email address for this subscription.")
        other = connection.execute(
            """
            SELECT verified_at FROM subscribers
            WHERE email = ? AND purok_id = ? AND unsubscribe_token != ?
            """,
            (new_email, subscription["purok_id"], unsubscribe_token),
        ).fetchone()
        if other is not None and other["verified_at"] is not None:
            raise DuplicateSubscriberError(
                "That address is already subscribed to this zone"
            )
        _check_resend_cooldown(connection, unsubscribe_token, now, cooldown)
        verification_token = _issue_verification(
            connection, unsubscribe_token, "change", new_email, now, ttl
        )
    return {
        "purok_id": subscription["purok_id"],
        "email": subscription["email"],
        "pending_email": new_email,
        "unsubscribe_token": unsubscribe_token,
        "verification_token": verification_token,
    }


def verify_email(
    token: str, database_path=DB_PATH, now: Optional[datetime] = None
) -> Dict[str, object]:
    if not isinstance(token, str) or not token:
        raise VerificationError("invalid")
    now = _now(now)
    stamp = _stamp(now)
    with _connection(database_path) as connection:
        record = connection.execute(
            "SELECT * FROM email_verifications WHERE token_hash = ?",
            (_hash_token(token),),
        ).fetchone()
        if record is None:
            raise VerificationError("invalid")
        if record["used_at"] is not None:
            raise VerificationError("used")
        if record["replaced_at"] is not None:
            raise VerificationError("replaced")
        if now >= datetime.fromisoformat(record["expires_at"]):
            raise VerificationError("expired")
        subscription = connection.execute(
            """
            SELECT email, purok_id, verified_at FROM subscribers
            WHERE unsubscribe_token = ?
            """,
            (record["unsubscribe_token"],),
        ).fetchone()
        if subscription is None:
            raise VerificationError("invalid")

        subscription_token = record["unsubscribe_token"]
        purok_id = subscription["purok_id"]
        verified_email = record["email"]
        previous_email = subscription["email"]
        if record["kind"] == "subscribe":
            connection.execute(
                """
                UPDATE subscribers SET verified_at = COALESCE(verified_at, ?)
                WHERE unsubscribe_token = ?
                """,
                (stamp, subscription_token),
            )
        else:
            other = connection.execute(
                """
                SELECT unsubscribe_token, verified_at FROM subscribers
                WHERE email = ? AND purok_id = ? AND unsubscribe_token != ?
                """,
                (verified_email, purok_id, subscription_token),
            ).fetchone()
            if other is not None and other["verified_at"] is not None:
                raise VerificationError("conflict")
            if other is not None:
                connection.execute(
                    "DELETE FROM subscribers WHERE unsubscribe_token = ?",
                    (other["unsubscribe_token"],),
                )
                connection.execute(
                    "DELETE FROM email_verifications WHERE unsubscribe_token = ?",
                    (other["unsubscribe_token"],),
                )
            try:
                connection.execute(
                    "UPDATE subscribers SET email = ? WHERE unsubscribe_token = ?",
                    (verified_email, subscription_token),
                )
            except sqlite3.IntegrityError as error:
                raise VerificationError("conflict") from error
        connection.execute(
            "UPDATE email_verifications SET used_at = ? WHERE token_hash = ?",
            (stamp, record["token_hash"]),
        )
    return {
        "kind": record["kind"],
        "purok_id": purok_id,
        "email": verified_email,
        "previous_email": previous_email,
        "unsubscribe_token": subscription_token,
    }


def get_subscription(
    unsubscribe_token: str, database_path=DB_PATH, now: Optional[datetime] = None
) -> Optional[Dict[str, object]]:
    if not isinstance(unsubscribe_token, str) or not unsubscribe_token:
        return None
    now = _now(now)
    with _connection(database_path) as connection:
        row = connection.execute(
            """
            SELECT email, purok_id, verified_at FROM subscribers
            WHERE unsubscribe_token = ?
            """,
            (unsubscribe_token,),
        ).fetchone()
        if row is None:
            return None
        change = connection.execute(
            """
            SELECT email FROM email_verifications
            WHERE unsubscribe_token = ? AND kind = 'change'
              AND used_at IS NULL AND replaced_at IS NULL AND expires_at > ?
            ORDER BY created_at DESC, rowid DESC LIMIT 1
            """,
            (unsubscribe_token, _stamp(now)),
        ).fetchone()
    return {
        "purok_id": row["purok_id"],
        "email": row["email"],
        "status": "active" if row["verified_at"] is not None else "pending",
        "pending_email": change["email"] if change is not None else None,
    }


def get_subscribers(purok_id: str, database_path=DB_PATH) -> List[str]:
    with _connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT email FROM subscribers
            WHERE purok_id = ? AND verified_at IS NOT NULL ORDER BY rowid
            """,
            (purok_id,),
        ).fetchall()
    return [row["email"] for row in rows]


def load_subscribers(database_path=DB_PATH) -> Dict[str, List[str]]:
    with _connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT purok_id, email FROM subscribers
            WHERE verified_at IS NOT NULL ORDER BY rowid
            """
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
            WHERE verified_at IS NOT NULL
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
        connection.execute(
            "DELETE FROM email_verifications WHERE unsubscribe_token = ?",
            (token,),
        )
    return row["purok_id"], row["email"]


def clear_log(database_path=DB_PATH) -> None:
    with _connection(database_path) as connection:
        connection.execute("DELETE FROM log")