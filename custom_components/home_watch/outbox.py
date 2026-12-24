"""What still has to reach the app, kept on disk.

A power cut is one of the things this add-on has to report, so nothing may
depend on Home Assistant being shut down properly. SQLite takes care of that.
Everything here blocks: call it from the executor.
"""

from collections.abc import Iterable
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

KEEP_FOR = 7 * 24 * 3600 * 1000
KEEP_AT_MOST = 50_000


class Outbox:
    """Events that wait, and two numbers that may never go back."""

    def __init__(self, path: Path) -> None:
        """Remember where the file is."""
        self._path = path
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

    def open(self) -> None:
        """Open the file. A damaged one is put aside."""
        try:
            self._connect()
        except sqlite3.DatabaseError:
            if self._db:
                self._db.close()
            self._path.replace(self._path.with_suffix(".damaged"))
            self._connect()

    def _connect(self) -> None:
        """Open the file and make its tables."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self._path, check_same_thread=False)
        self._db.executescript(
            """
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = FULL;
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                at INTEGER NOT NULL,
                body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS numbers (
                name TEXT PRIMARY KEY,
                value INTEGER NOT NULL
            );
            """
        )

    def close(self) -> None:
        """Close the file."""
        with self._lock:
            if self._db:
                self._db.close()
                self._db = None

    def delete(self) -> None:
        """Remove everything."""
        self.close()
        for path in self._path.parent.glob(f"{self._path.stem}.*"):
            path.unlink(missing_ok=True)

    def add(self, events: Iterable[dict[str, Any]]) -> None:
        """Keep events until the app has them."""
        with self._lock, self._db as db:
            db.executemany(
                "INSERT INTO events (at, body) VALUES (?, ?)",
                [(event["at"], json.dumps(event)) for event in events],
            )

    def first(self, count: int) -> list[dict[str, Any]]:
        """Return the oldest events."""
        with self._lock:
            rows = self._db.execute(
                "SELECT seq, body FROM events ORDER BY seq LIMIT ?", (count,)
            ).fetchall()
        return [{"seq": seq, **json.loads(body)} for seq, body in rows]

    def waiting(self) -> tuple[int, int | None]:
        """Return how many events wait, and the time of the oldest."""
        with self._lock:
            return self._db.execute("SELECT COUNT(*), MIN(at) FROM events").fetchone()

    def settle(self, accepted_to: int) -> None:
        """Forget the events the app has."""
        with self._lock, self._db as db:
            db.execute("DELETE FROM events WHERE seq <= ?", (accepted_to,))

    def drop(self, seq: int) -> None:
        """Give up on one event, and count it."""
        with self._lock, self._db as db:
            self._count_lost(db, db.execute("DELETE FROM events WHERE seq = ?", (seq,)))

    def drop_old(self, now: int) -> int:
        """Give up on what is older than a week or too much. Return how many."""
        with self._lock, self._db as db:
            old = db.execute("DELETE FROM events WHERE at < ?", (now - KEEP_FOR,))
            lost = self._count_lost(db, old)
            many = db.execute(
                "DELETE FROM events WHERE seq <= "
                "(SELECT seq FROM events ORDER BY seq DESC LIMIT 1 OFFSET ?)",
                (KEEP_AT_MOST,),
            )
            return lost + self._count_lost(db, many)

    def _count_lost(self, db: sqlite3.Connection, cursor: sqlite3.Cursor) -> int:
        """Add deleted events to the number the app is told."""
        if cursor.rowcount > 0:
            self._write(db, "lost", self._read(db, "lost") + cursor.rowcount)
        return cursor.rowcount

    def lost(self) -> int:
        """Return how many events were given up and not reported yet."""
        with self._lock:
            return self._read(self._db, "lost")

    def lost_reported(self, count: int) -> None:
        """Remember that the app knows about lost events."""
        with self._lock, self._db as db:
            self._write(db, "lost", self._read(db, "lost") - count)

    def last_number(self) -> int:
        """Return the number of the last command."""
        with self._lock:
            return self._read(self._db, "command")

    def take_number(self, number: int) -> bool:
        """Use up a command number. False when it was used before."""
        with self._lock, self._db as db:
            if number <= self._read(db, "command"):
                return False
            self._write(db, "command", number)
            return True

    def continue_above(self, accepted_to: int) -> bool:
        """Renumber when the app has a higher number than this file ever gave."""
        with self._lock, self._db as db:
            row = db.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = 'events'"
            ).fetchone()
            if accepted_to <= (row[0] if row else 0):
                return False
            waiting = db.execute("SELECT at, body FROM events ORDER BY seq").fetchall()
            db.execute("DELETE FROM events")
            db.execute("DELETE FROM sqlite_sequence WHERE name = 'events'")
            db.execute(
                "INSERT INTO sqlite_sequence (name, seq) VALUES ('events', ?)",
                (accepted_to,),
            )
            db.executemany("INSERT INTO events (at, body) VALUES (?, ?)", waiting)
            return True

    @staticmethod
    def _read(db: sqlite3.Connection, name: str) -> int:
        """Read one of the numbers."""
        row = db.execute("SELECT value FROM numbers WHERE name = ?", (name,)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def _write(db: sqlite3.Connection, name: str, value: int) -> None:
        """Write one of the numbers."""
        db.execute(
            "INSERT INTO numbers (name, value) VALUES (?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value",
            (name, max(value, 0)),
        )
