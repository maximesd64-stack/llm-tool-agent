"""The agent loop, written by hand on the Messages API.

    task ──► model ──► tool_use? ──no──► final answer
               ▲          │yes
               │          ▼
               └── tool_result ◄── approve? ──► run tool (validated, sandboxed)

Owning the loop (rather than using a framework) gives full control over what
the agent may do: a step budget, human approval before side effects, errors
reported to the model instead of crashing, and a trace of every step.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Literal

from toolagent.llm import LLMClient
from toolagent.tools.base import ToolOutcome, ToolRegistry
from toolagent.tracing import Tracer

DEFAULT_SYSTEM_PROMPT = """You are a careful data assistant with access to tools.

- Inspect before you act: list files before reading them, describe the database \
before querying it.
- Use the calculator for every computation; never do arithmetic in your head.
- When a tool returns an error, read it, fix the call and try again.
- If a tool call is declined by the user, do not retry it; explain what you would \
have done.
- Finish with a concise answer that states the figures you found and where they \
came from."""

Status = Literal["completed", "max_steps", "refused", "truncated"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class AgentResult:
    status: Status
    answer: str
    steps: int
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)


Approver = Callable[[ToolCall], bool]
StepCallback = Callable[[str, dict[str, Any]], None]


def _text(content: list[Any]) -> str:
    return "\n".join(b.text for b in content if getattr(b, "type", None) == "text").strip()


class Agent:
    def __init__(
        self,
        client: LLMClient,
        tools: ToolRegistry,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_steps: int = 12,
        approve: Approver | None = None,
        tracer: Tracer | None = None,
        on_step: StepCallback | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        self.client = client
        self.tools = tools
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.approve = approve or (lambda call: False)  # side effects are opt-in
        self.tracer = tracer or Tracer()
        self.on_step = on_step or (lambda event, data: None)

    def _emit(self, event: str, **data: Any) -> None:
        self.tracer.log(event, **data)
        self.on_step(event, data)

    def _execute(self, call: ToolCall, approved: bool) -> ToolOutcome:
        tool = self.tools.get(call.name)
        if tool is None:
            return ToolOutcome(f"Unknown tool {call.name!r}.", is_error=True)
        if tool.requires_approval and not approved:
            return ToolOutcome("The user declined this action.", is_error=True)
        return tool.run(call.input)

    def _run_tools(self, calls: list[ToolCall]) -> list[dict[str, Any]]:
        # Ask for approvals one at a time, then run the calls in parallel.
        approvals = []
        for call in calls:
            tool = self.tools.get(call.name)
            needs = tool is not None and tool.requires_approval
            approvals.append(self.approve(call) if needs else True)
        with ThreadPoolExecutor(max_workers=min(8, len(calls))) as pool:
            outcomes = list(pool.map(self._execute, calls, approvals))

        results = []
        for call, outcome in zip(calls, outcomes, strict=True):
            self._emit(
                "tool_result",
                id=call.id,
                name=call.name,
                is_error=outcome.is_error,
                content=outcome.content[:2000],
            )
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": outcome.content,
                    "is_error": outcome.is_error,
                }
            )
        return results  # all results go back in ONE user message

    def run(self, task: str) -> AgentResult:
        messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
        result = AgentResult(status="max_steps", answer="", steps=0, messages=messages)
        self._emit("task", task=task, model=self.client.model)
        definitions = self.tools.definitions()

        for step in range(1, self.max_steps + 1):
            response = self.client.create(self.system_prompt, messages, definitions)
            result.steps = step
            result.input_tokens += response.usage.input_tokens
            result.output_tokens += response.usage.output_tokens
            # Append the full content (thinking and tool_use blocks included):
            # the API expects the history back exactly as it produced it.
            messages.append({"role": "assistant", "content": response.content})

            text = _text(response.content)
            calls = [
                ToolCall(b.id, b.name, dict(b.input))
                for b in response.content
                if getattr(b, "type", None) == "tool_use"
            ]
            self._emit(
                "model",
                step=step,
                stop_reason=response.stop_reason,
                text=text,
                tool_calls=[{"name": c.name, "input": c.input} for c in calls],
            )

            if response.stop_reason == "refusal":
                result.status, result.answer = "refused", text or "The model declined the task."
                break
            if response.stop_reason == "max_tokens":
                result.status, result.answer = "truncated", text
                break
            if response.stop_reason != "tool_use" or not calls:
                result.status, result.answer = "completed", text
                break

            result.tool_calls.extend(calls)
            messages.append({"role": "user", "content": self._run_tools(calls)})
        else:
            result.answer = f"Stopped after {self.max_steps} steps without a final answer."

        self._emit(
            "done",
            status=result.status,
            steps=result.steps,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        return result
