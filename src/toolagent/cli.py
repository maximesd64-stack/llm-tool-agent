"""Command line: ``toolagent init-demo | demo | run | tools``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from toolagent.agent import Agent, AgentResult, ToolCall
from toolagent.demo import DEMO_TASK, MARCH_REVENUE_SQL, create_demo, scripted_demo_client
from toolagent.llm import DEFAULT_MODEL, ClaudeClient
from toolagent.tools import build_default_tools
from toolagent.tools.calculator import calculate
from toolagent.tools.sql import ReadOnlyDatabase
from toolagent.tracing import Tracer


def _short(value: Any, limit: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.replace("\n", " ⏎ ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def print_step(event: str, data: dict[str, Any]) -> None:
    if event == "model":
        if data["text"]:
            print(f"\n[step {data['step']}] {data['text']}")
        for call in data["tool_calls"]:
            print(f"  → {call['name']}({_short(call['input'])})")
    elif event == "tool_result":
        marker = "✗" if data["is_error"] else "←"
        print(f"  {marker} {data['name']}: {_short(data['content'])}")


def ask_approval(call: ToolCall) -> bool:
    print(f"\n  ? The agent wants to run {call.name}({_short(call.input, 300)})")
    try:
        return input("    Allow? [y/N] ").strip().lower() in {"y", "yes", "o", "oui"}
    except EOFError:
        return False


def _report(result: AgentResult) -> int:
    print("\n" + "=" * 70)
    print(result.answer)
    print("=" * 70)
    print(
        f"status={result.status}  steps={result.steps}  tool calls={len(result.tool_calls)}  "
        f"tokens in/out={result.input_tokens}/{result.output_tokens}"
    )
    return 0 if result.status == "completed" else 1


def _init_demo(args: argparse.Namespace) -> int:
    db, workspace = create_demo(args.dir)
    print(f"Created {db} and {workspace}")
    return 0


def _demo(args: argparse.Namespace) -> int:
    db, workspace = create_demo(args.dir)
    revenue = ReadOnlyDatabase(db).query(MARCH_REVENUE_SQL).splitlines()[1]
    gap = calculate(f"round(({revenue} - 50000) / 50000 * 100, 1)")
    agent = Agent(
        scripted_demo_client(revenue, gap),
        build_default_tools(workspace, db),
        tracer=Tracer(args.trace),
        on_step=print_step,
    )
    print(f"Task: {DEMO_TASK}\n(offline replay: scripted model, real tools)")
    return _report(agent.run(DEMO_TASK))


def _run(args: argparse.Namespace) -> int:
    tools = build_default_tools(args.workspace, args.db)
    agent = Agent(
        ClaudeClient(model=args.model, effort=args.effort),
        tools,
        max_steps=args.max_steps,
        approve=(lambda call: True) if args.yes else ask_approval,
        tracer=Tracer(args.trace),
        on_step=print_step,
    )
    return _report(agent.run(args.task))


def _tools(args: argparse.Namespace) -> int:
    tools = build_default_tools(args.workspace, args.db)
    print(json.dumps(tools.definitions(), indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="toolagent", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init-demo", help="create the demo database and workspace")
    p.add_argument("--dir", default="demo")
    p.set_defaults(func=_init_demo)

    p = sub.add_parser("demo", help="offline run with a scripted model (no API key)")
    p.add_argument("--dir", default="demo")
    p.add_argument("--trace", default="traces/demo.jsonl")
    p.set_defaults(func=_demo)

    p = sub.add_parser("run", help="run the agent with Claude on a task")
    p.add_argument("task")
    p.add_argument("--workspace", type=Path, default=None, help="folder the file tools may use")
    p.add_argument("--db", type=Path, default=None, help="SQLite database (read-only)")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh"])
    p.add_argument("--max-steps", type=int, default=12)
    p.add_argument("--yes", action="store_true", help="approve every write without asking")
    p.add_argument("--trace", default="traces/run.jsonl")
    p.set_defaults(func=_run)

    p = sub.add_parser("tools", help="print the tool definitions sent to the model")
    p.add_argument("--workspace", type=Path, default=None)
    p.add_argument("--db", type=Path, default=None)
    p.set_defaults(func=_tools)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
