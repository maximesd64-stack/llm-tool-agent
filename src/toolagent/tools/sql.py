"""Read-only SQL over a SQLite database, with three layers of protection:

1. the file is opened with ``mode=ro`` (the OS-level handle cannot write);
2. an authorizer allows only reads, so INSERT, DROP, ATTACH or PRAGMA writes fail;
3. a progress handler aborts queries that run too long, and results are capped.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from toolagent.tools.base import ToolError

MAX_ROWS = 50
MAX_VM_STEPS = 5_000_000

_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),  # WITH RECURSIVE
}


def _authorizer(action: int, *_: object) -> int:
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


class ReadOnlyDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise ValueError(f"database {self.path} not found")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)
        connection.set_authorizer(_authorizer)
        steps = {"count": 0}

        def guard() -> int:
            steps["count"] += 1000
            return 1 if steps["count"] > MAX_VM_STEPS else 0  # non-zero aborts the query

        connection.set_progress_handler(guard, 1000)
        return connection

    def describe(self) -> str:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
            counts = {
                name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
                for name, _ in rows
            }
        finally:
            connection.close()
        return "\n\n".join(f"-- {counts[name]} rows\n{sql};" for name, sql in rows)

    def query(self, sql: str) -> str:
        connection = self._connect()
        try:
            cursor = connection.execute(sql)
            rows = cursor.fetchmany(MAX_ROWS + 1)
            columns = [d[0] for d in cursor.description or []]
        except sqlite3.Error as exc:
            raise ToolError(f"SQL error: {exc}") from exc
        finally:
            connection.close()
        if not columns:
            return "(no result set)"
        lines = [" | ".join(columns)]
        lines += [
            " | ".join("NULL" if v is None else str(v) for v in row) for row in rows[:MAX_ROWS]
        ]
        if len(rows) > MAX_ROWS:
            lines.append(f"[... more than {MAX_ROWS} rows; refine the query or aggregate]")
        return "\n".join(lines)
