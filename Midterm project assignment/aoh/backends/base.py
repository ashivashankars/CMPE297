"""The contract between the harness and a brain. A backend runs ONE turn:
it gets a prompt, a system prompt, maybe a session to resume, the harness
tools and the permission gate, and returns the final text. Everything
always-on (queues, timers, memory, approvals, delivery) stays in the harness,
so swapping Claude for another engine touches only one file."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from aoh.permissions import Gate
from aoh.tools import HarnessTools


@dataclass
class Turn:
    prompt: str
    system_prompt: str
    session_id: str | None
    tools: HarnessTools
    gate: Gate
    workspace: Path
    log: Callable[[str, dict], None]


@dataclass
class TurnResult:
    text: str
    session_id: str | None = None
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    extra: dict = field(default_factory=dict)


class Backend(Protocol):
    name: str

    async def run(self, turn: Turn) -> TurnResult: ...


def make_backend(config) -> Backend:
    if config.backend == "claude":
        from aoh.backends.claude_sdk import ClaudeSDKBackend
        return ClaudeSDKBackend(model=config.model, max_turns=config.max_turns,
                                max_run_usd=config.max_run_usd,
                                hook_timeout_s=config.approval_timeout_s + 30)
    if config.backend == "cli":
        from aoh.backends.cli import CLIBackend
        return CLIBackend(command=config.cli_command, timeout_s=config.run_timeout_s)
    if config.backend == "scripted":
        from aoh.backends.scripted import ScriptedBackend
        return ScriptedBackend()
    raise ValueError(f"unknown backend {config.backend!r}: use claude | cli | scripted")
