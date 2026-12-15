import os
import sqlite3
from contextlib import closing

import pytest

from toolagent.demo import create_demo
from toolagent.tools import build_default_tools
from toolagent.tools.base import ToolError, ToolRegistry
from toolagent.tools.calculator import calculate
from toolagent.tools.files import Workspace
from toolagent.tools.sql import ReadOnlyDatabase


@pytest.fixture
def demo(tmp_path):
    return create_demo(tmp_path)


# ------------------------------------------------------------------ schema
def test_schema_is_generated_from_signature_and_docstring():
    registry = ToolRegistry()

    @registry.tool()
    def greet(name: str, times: int) -> str:
        """Greet someone.

        Args:
            name: Who to greet.
            times: How many times,
                at least once.
        """
        return " ".join([f"hi {name}"] * times)

    (definition,) = registry.definitions()
    schema = definition["input_schema"]
    assert definition["description"] == "Greet someone."
    assert definition["strict"] is True
    assert schema["required"] == ["name", "times"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["times"] == {
        "type": "integer",
        "description": "How many times, at least once.",
    }
    assert registry.get("greet").run({"name": "Ada", "times": 2}).content == "hi Ada hi Ada"


def test_invalid_input_becomes_a_tool_error():
    registry = build_default_tools()
    outcome = registry.get("calculator").run({"expression": 12})
    assert outcome.is_error and "Invalid input" in outcome.content


def test_parameterless_tool_has_an_empty_strict_schema():
    definition = next(
        d for d in build_default_tools().definitions() if d["name"] == "current_datetime"
    )
    assert definition["input_schema"]["properties"] == {}
    assert definition["input_schema"]["required"] == []


def test_tool_without_type_hint_is_refused():
    with pytest.raises(TypeError):
        ToolRegistry().tool()(lambda x: x)


# -------------------------------------------------------------- calculator
@pytest.mark.parametrize(
    "expression,expected",
    [
        ("2 + 3 * 4", "14"),
        ("(1250 - 980) / 1000 * 100", "27"),
        ("sqrt(16) + max(1, 2)", "6"),
        ("-2 ** 2", "-4"),
        ("round(pi, 2)", "3.14"),
    ],
)
def test_calculator(expression, expected):
    assert calculate(expression) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo hacked')",
        "().__class__",
        "open('x')",
        "10 ** 100000",
        "1 / 0",
        "x + 1",
        "2 +",
    ],
)
def test_calculator_rejects_dangerous_or_invalid_input(expression):
    with pytest.raises(ToolError):
        calculate(expression)


# ------------------------------------------------------------------- files
def test_workspace_read_write_list(tmp_path):
    ws = Workspace(tmp_path)
    assert "wrote 5 characters" in ws.write_file("sub/a.txt", "hello")
    assert ws.read_file("sub/a.txt") == "hello"
    assert ws.list_files(".") == "sub/"
    assert "a.txt" in ws.list_files("sub")


@pytest.mark.parametrize("path", ["../secret.txt", "sub/../../secret.txt", "/etc/passwd"])
def test_workspace_blocks_escapes(tmp_path, path):
    (tmp_path / "ws").mkdir()
    ws = Workspace(tmp_path / "ws")
    with pytest.raises(ToolError, match="outside the workspace"):
        ws.read_file(path)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need admin rights on Windows")
def test_workspace_blocks_symlink_escape(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "secret.txt").write_text("s")
    (tmp_path / "ws" / "link.txt").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(ToolError):
        Workspace(tmp_path / "ws").read_file("link.txt")


def test_long_files_are_truncated(tmp_path):
    (tmp_path / "big.txt").write_text("x" * 30_000)
    assert "truncated" in Workspace(tmp_path).read_file("big.txt")


# --------------------------------------------------------------------- sql
def test_sql_select_and_describe(demo):
    db = ReadOnlyDatabase(demo[0])
    assert "CREATE TABLE orders" in db.describe()
    out = db.query("SELECT category, COUNT(*) FROM products GROUP BY category ORDER BY 1")
    assert out.splitlines()[0] == "category | COUNT(*)"


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM orders",
        "DROP TABLE orders",
        "INSERT INTO products VALUES (99,'x','y',1)",
        "UPDATE products SET price = 0",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA journal_mode = DELETE",
    ],
)
def test_sql_refuses_writes(demo, statement):
    db = ReadOnlyDatabase(demo[0])
    with pytest.raises(ToolError):
        db.query(statement)
    with closing(sqlite3.connect(demo[0])) as check:
        assert check.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 600


def test_sql_caps_rows(demo):
    out = ReadOnlyDatabase(demo[0]).query("SELECT * FROM orders")
    assert len(out.splitlines()) == 1 + 50 + 1
    assert "more than 50 rows" in out


def test_sql_aborts_runaway_queries(demo):
    runaway = (
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n"
    )
    with pytest.raises(ToolError, match="interrupted"):
        ReadOnlyDatabase(demo[0]).query(runaway)
