"""Typed tools: a Python function becomes a tool the model can call.

The JSON schema sent to the model is generated from the function signature and
the ``Args:`` section of its docstring. The same Pydantic model validates every
input the model sends before the function runs.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, get_type_hints

from pydantic import BaseModel, ValidationError, create_model
from pydantic import Field as PydanticField


class ToolError(Exception):
    """An expected failure, reported to the model as a tool error."""


@dataclass(frozen=True)
class ToolOutcome:
    content: str
    is_error: bool = False


_ARG_LINE = re.compile(r"^\s+(\w+):\s*(.+)$")


def _parse_docstring(doc: str) -> tuple[str, dict[str, str]]:
    summary_lines: list[str] = []
    args: dict[str, str] = {}
    in_args = False
    current: str | None = None
    arg_indent = 0
    for line in doc.splitlines():
        indent = len(line) - len(line.lstrip())
        if line.strip() == "Args:":
            in_args = True
            continue
        if not in_args:
            if line.strip():
                summary_lines.append(line.strip())
            continue
        if not line.strip():
            in_args = False
            continue
        match = _ARG_LINE.match(line)
        if match and (current is None or indent <= arg_indent):
            current, arg_indent = match.group(1), indent
            args[current] = match.group(2).strip()
        elif current is not None:  # continuation of the previous argument
            args[current] += " " + line.strip()
    return " ".join(summary_lines), args


def _clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    schema = {k: v for k, v in schema.items() if k != "title"}
    schema["properties"] = {
        name: {k: v for k, v in prop.items() if k != "title"}
        for name, prop in schema.get("properties", {}).items()
    }
    schema["required"] = list(schema["properties"])
    schema["additionalProperties"] = False
    return schema


@dataclass
class Tool:
    name: str
    description: str
    function: Callable[..., Any]
    input_model: type[BaseModel]
    requires_approval: bool = False

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": _clean_schema(self.input_model.model_json_schema()),
            "strict": True,  # the API guarantees inputs match the schema
        }

    def run(self, raw_input: dict[str, Any]) -> ToolOutcome:
        try:
            arguments = self.input_model.model_validate(raw_input)
        except ValidationError as exc:
            errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return ToolOutcome(f"Invalid input: {errors}", is_error=True)
        try:
            result = self.function(**arguments.model_dump())
        except ToolError as exc:
            return ToolOutcome(str(exc), is_error=True)
        except Exception as exc:  # a tool bug must not crash the agent loop
            return ToolOutcome(f"{type(exc).__name__}: {exc}", is_error=True)
        return ToolOutcome(str(result))


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def tool(self, requires_approval: bool = False) -> Callable[[Callable], Callable]:
        """Decorator registering a function. Every parameter must be annotated and
        documented in an ``Args:`` section."""

        def register(function: Callable) -> Callable:
            description, arg_docs = _parse_docstring(inspect.getdoc(function) or "")
            hints = get_type_hints(function)
            fields: dict[str, Any] = {}
            for name in inspect.signature(function).parameters:
                if name not in hints:
                    raise TypeError(f"{function.__name__}: parameter {name!r} needs a type hint")
                fields[name] = (hints[name], PydanticField(description=arg_docs.get(name, "")))
            model = create_model(f"{function.__name__}_input", **fields)
            self._tools[function.__name__] = Tool(
                function.__name__, description, function, model, requires_approval
            )
            return function

        return register

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def definitions(self) -> list[dict[str, Any]]:
        # Sorted, so the request prefix is stable and can be cached.
        return [self._tools[name].definition() for name in sorted(self._tools)]

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
