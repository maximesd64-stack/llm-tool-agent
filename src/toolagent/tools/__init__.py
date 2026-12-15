"""The default tool set."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from toolagent.tools.base import Tool, ToolError, ToolOutcome, ToolRegistry
from toolagent.tools.calculator import calculate
from toolagent.tools.files import Workspace
from toolagent.tools.sql import ReadOnlyDatabase

__all__ = ["Tool", "ToolError", "ToolOutcome", "ToolRegistry", "build_default_tools"]


def build_default_tools(
    workspace: str | Path | None = None, database: str | Path | None = None
) -> ToolRegistry:
    registry = ToolRegistry()

    @registry.tool()
    def calculator(expression: str) -> str:
        """Evaluate an arithmetic expression exactly. Use it for every computation
        instead of doing arithmetic in your head.

        Args:
            expression: Python-style arithmetic, e.g. "(1250 - 980) / 980 * 100".
                Supports + - * / // % **, sqrt, log, log10, exp, sin, cos, tan, abs,
                round, min, max, pi and e.
        """
        return calculate(expression)

    @registry.tool()
    def current_datetime() -> str:
        """Return the current local date and time (ISO 8601) of the machine."""
        return datetime.now().astimezone().isoformat(timespec="seconds")

    if workspace is not None:
        ws = Workspace(workspace)

        @registry.tool()
        def list_files(directory: str) -> str:
            """List files and folders in a workspace directory.

            Args:
                directory: Path relative to the workspace root; "." for the root.
            """
            return ws.list_files(directory)

        @registry.tool()
        def read_file(path: str) -> str:
            """Read a UTF-8 text file from the workspace (truncated after 20,000 characters).

            Args:
                path: File path relative to the workspace root.
            """
            return ws.read_file(path)

        @registry.tool(requires_approval=True)
        def write_file(path: str, content: str) -> str:
            """Create or overwrite a text file in the workspace. A human must approve
            each call; if the call is declined, do not retry it.

            Args:
                path: File path relative to the workspace root.
                content: Full text content of the file.
            """
            return ws.write_file(path, content)

    if database is not None:
        db = ReadOnlyDatabase(database)

        @registry.tool()
        def describe_database() -> str:
            """Show every table of the SQL database with its columns and row count.
            Call this before writing a query."""
            return db.describe()

        @registry.tool()
        def sql_query(query: str) -> str:
            """Run one read-only SQLite SELECT query and return at most 50 rows.
            Aggregate with GROUP BY / SUM / COUNT instead of fetching raw rows.

            Args:
                query: A single SQLite SELECT statement.
            """
            return db.query(query)

    return registry
