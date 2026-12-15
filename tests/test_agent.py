import json
from types import SimpleNamespace

import pytest

from toolagent.agent import Agent
from toolagent.cli import main
from toolagent.demo import create_demo
from toolagent.llm import ClaudeClient, ScriptedClient, scripted_message, text_block, tool_use_block
from toolagent.tools import build_default_tools
from toolagent.tracing import Tracer


def agent_with(responses, tmp_path, **kwargs):
    client = ScriptedClient(responses)
    db, workspace = create_demo(tmp_path / "demo")
    return Agent(client, build_default_tools(workspace, db), **kwargs), client, workspace


def tool_results(client, request_index):
    return client.requests[request_index]["messages"][-1]["content"]


def test_tool_result_is_fed_back_and_loop_ends(tmp_path):
    agent, client, _ = agent_with(
        [
            scripted_message(tool_use_block("calculator", {"expression": "6 * 7"}, id="t1")),
            scripted_message(text_block("La réponse est 42.")),
        ],
        tmp_path,
    )
    result = agent.run("Combien font 6 fois 7 ?")
    assert result.status == "completed"
    assert result.answer == "La réponse est 42."
    assert result.steps == 2
    (fed_back,) = tool_results(client, 1)
    assert fed_back == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": "42",
        "is_error": False,
    }
    assert result.input_tokens == 200 and result.output_tokens == 40


def test_parallel_calls_return_in_a_single_message(tmp_path):
    agent, client, _ = agent_with(
        [
            scripted_message(
                tool_use_block("calculator", {"expression": "1 + 1"}, id="a"),
                tool_use_block("read_file", {"path": "notes.md"}, id="b"),
            ),
            scripted_message(text_block("ok")),
        ],
        tmp_path,
    )
    agent.run("go")
    results = tool_results(client, 1)
    assert [r["tool_use_id"] for r in results] == ["a", "b"]
    assert "50 000" in results[1]["content"]


def test_errors_are_reported_to_the_model_not_raised(tmp_path):
    agent, client, _ = agent_with(
        [
            scripted_message(
                tool_use_block("no_such_tool", {}, id="a"),
                tool_use_block("sql_query", {"query": "DROP TABLE orders"}, id="b"),
                tool_use_block("read_file", {"path": "../../etc/passwd"}, id="c"),
            ),
            scripted_message(text_block("Je n'ai pas pu.")),
        ],
        tmp_path,
    )
    assert agent.run("casse tout").status == "completed"
    results = tool_results(client, 1)
    assert all(r["is_error"] for r in results)
    assert "Unknown tool" in results[0]["content"]
    assert "outside the workspace" in results[2]["content"]


@pytest.mark.parametrize("approved", [True, False])
def test_writes_need_approval(tmp_path, approved):
    asked = []
    agent, client, workspace = agent_with(
        [
            scripted_message(
                tool_use_block("write_file", {"path": "rapport.md", "content": "# R"}, id="w")
            ),
            scripted_message(text_block("fini")),
        ],
        tmp_path,
        approve=lambda call: asked.append(call.name) or approved,
    )
    agent.run("écris un rapport")
    assert asked == ["write_file"]
    assert (workspace / "rapport.md").exists() is approved
    assert tool_results(client, 1)[0]["is_error"] is not approved


def test_writes_are_denied_by_default(tmp_path):
    agent, _, workspace = agent_with(
        [
            scripted_message(tool_use_block("write_file", {"path": "x.md", "content": "x"}, "w")),
            scripted_message(text_block("ok")),
        ],
        tmp_path,
    )
    agent.run("écris")
    assert not (workspace / "x.md").exists()


def test_step_budget_stops_a_looping_model(tmp_path):
    loop = [
        scripted_message(tool_use_block("calculator", {"expression": "1"}, id=f"t{i}"))
        for i in range(5)
    ]
    agent, _, _ = agent_with(loop, tmp_path, max_steps=3)
    result = agent.run("boucle")
    assert result.status == "max_steps" and result.steps == 3


def test_refusal_and_truncation(tmp_path):
    agent, _, _ = agent_with([scripted_message(stop_reason="refusal")], tmp_path)
    assert agent.run("x").status == "refused"
    agent, _, _ = agent_with(
        [scripted_message(text_block("début"), stop_reason="max_tokens")], tmp_path
    )
    result = agent.run("x")
    assert result.status == "truncated" and result.answer == "début"


def test_trace_is_written(tmp_path):
    trace = tmp_path / "trace.jsonl"
    agent, _, _ = agent_with(
        [
            scripted_message(tool_use_block("calculator", {"expression": "2*2"}, id="t")),
            scripted_message(text_block("4")),
        ],
        tmp_path,
        tracer=Tracer(trace),
    )
    agent.run("2*2")
    events = [json.loads(line)["event"] for line in trace.read_text().splitlines()]
    assert events == ["task", "model", "tool_result", "model", "done"]


def test_claude_client_request_shape():
    calls = []
    fake_sdk = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: calls.append(kw)))
    )
    tools = build_default_tools().definitions()
    ClaudeClient(client=fake_sdk).create("system", [{"role": "user", "content": "hi"}], tools)
    (request,) = calls
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "medium"}
    assert request["fallbacks"] == "default"
    assert all(t["strict"] for t in request["tools"])
    assert [t["name"] for t in request["tools"]] == sorted(t["name"] for t in tools)


def test_offline_demo_end_to_end(tmp_path, capsys):
    code = main(["demo", "--dir", str(tmp_path / "demo"), "--trace", str(tmp_path / "t.jsonl")])
    out = capsys.readouterr().out
    assert code == 0
    assert "sql_query" in out and "status=completed" in out
    assert "objectif" in out
