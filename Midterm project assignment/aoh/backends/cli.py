"""Brain #2: any coding CLI that takes a prompt and prints an answer
(`codex exec`, `gemini -p`, `claude -p`, an Antigravity/other agent CLI...).

This shows the harness is engine-agnostic: the inbox, timers, memory,
outbox and budgets all still work. What a plain CLI can't give us is a hook
on each tool call, so two things degrade, on purpose and visibly:
  * permissions: the harness can't intercept tool calls inside the CLI. Run
    the CLI in its own read-only / sandbox mode (e.g. `codex exec --sandbox
    read-only`), and treat the harness policy as a gate on the actions below.
  * harness tools: the CLI can't call them directly, so it asks for them in
    its answer, one per line, and the harness carries them out after the run:
        @remember <topic> | <fact>
        @followup <minutes> | <prompt>
        @schedule <cron> | <prompt>
        @send <text>
    These still pass through the permission gate (as mcp__harness__*).
"""
from __future__ import annotations

import asyncio
import re

from aoh.backends.base import Turn, TurnResult

PROTOCOL = """
You cannot call harness tools directly. To use one, put a line in your answer:
  @remember <topic> | <fact>       save to long-term memory
  @followup <minutes> | <prompt>   wake yourself up later with a self-contained prompt
  @schedule <cron> | <prompt>      repeat on a cron schedule (local time)
  @send <text>                     send an extra message right away
These lines are removed before the person sees your answer."""

DIRECTIVE = re.compile(r"^@(remember|followup|schedule|send)\s+(.*)$", re.M)


class CLIBackend:
    name = "cli"

    def __init__(self, command: list[str], timeout_s: int = 900):
        self.command, self.timeout_s = command, timeout_s

    async def run(self, turn: Turn) -> TurnResult:
        prompt = f"{turn.system_prompt}\n{PROTOCOL}\n\n---\n\n{turn.prompt}"
        proc = await asyncio.create_subprocess_exec(
            *self.command, prompt, cwd=turn.workspace,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), self.timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError(f"{self.command[0]} timed out after {self.timeout_s}s")
        if proc.returncode != 0:
            raise RuntimeError(f"{self.command[0]} exited {proc.returncode}: {err.decode()[-500:]}")
        text = out.decode().strip()
        calls = 0
        for verb, rest in DIRECTIVE.findall(text):
            first, _, second = (s.strip() for s in rest.partition("|"))
            if verb == "remember":
                name, args = "remember", {"topic": first, "fact": second}
            elif verb == "followup":
                try:
                    name, args = "set_followup", {"in_minutes": float(first), "prompt": second}
                except ValueError:
                    turn.log("bad_directive", {"line": rest})
                    continue
            elif verb == "schedule":
                name, args = "create_schedule", {"cron": first, "prompt": second}
            else:
                name, args = "send_message", {"text": rest.strip()}
            ok, why = await turn.gate.check(f"mcp__harness__{name}", args)
            turn.log("tool_use", {"tool": name, "input": args, "allowed": ok})
            if ok:
                turn.tools.call(name, args)
                calls += 1
        return TurnResult(text=DIRECTIVE.sub("", text).strip(), tool_calls=calls)
