"""Model clients.

:class:`ClaudeClient` calls the Claude Messages API. :class:`ScriptedClient`
replays pre-written responses: it powers the offline demo and the tests, so the
whole agent loop is exercised without network access or API costs.
"""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any, Protocol

import anthropic

DEFAULT_MODEL = "claude-opus-5-5"


class LLMClient(Protocol):
    model: str

    def create(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Any:
        """Return a message with ``content``, ``stop_reason`` and ``usage``."""
        ...


class ClaudeClient:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
        max_tokens: int = 16000,
        client: Any | None = None,
    ) -> None:
        # The zero-argument client reads ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = client if client is not None else anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens

    def create(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Any:
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=messages,
            tools=tools,
            output_config={"effort": self.effort},
            # On a policy decline, the API retries on its default fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )


# ----------------------------------------------------------------- scripted client
def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def tool_use_block(name: str, tool_input: dict[str, Any], id: str) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, input=tool_input, id=id)


def scripted_message(
    *blocks: SimpleNamespace, stop_reason: str | None = None, tokens: tuple[int, int] = (100, 20)
) -> SimpleNamespace:
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(
        content=list(blocks),
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
    )


class ScriptedClient:
    """Returns the given messages in order and records every request."""

    model = "scripted"

    def __init__(self, responses: Sequence[SimpleNamespace]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def create(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Any:
        self.requests.append({"system": system, "messages": list(messages), "tools": tools})
        if not self.responses:
            raise RuntimeError("ScriptedClient has no response left")
        return self.responses.pop(0)
