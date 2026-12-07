"""Brain #3: an offline, deterministic "agent" with no LLM behind it.

It exists so the whole harness can be tested, and demoed, without an API key
or network: it understands a handful of phrasings and then behaves like an
agent would, calling the SAME harness tools and passing every action through
the SAME permission gate as the Claude backend. Everything you see around it
(inbox, batching, timers, memory files, approvals, outbox) is the real harness.

Understood phrasings (case-insensitive):
    remind me in 2 minutes to stretch       remind me at 18:30 to call mom
    every day at 08:00 send me a digest     every minute say hi
    remember that my name is Archana        remember that I prefer short answers
    what do you remember / know about X     forget X
    run: ls -la                             write notes.txt: some text
    push my changes                         list timers / cancel timer 3
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import uuid
from datetime import datetime
from pathlib import Path

from aoh.backends.base import Turn, TurnResult

TOPIC_HINTS = [("name", "identity"), ("prefer", "preferences"), ("like", "preferences"),
               ("work", "work"), ("project", "projects"), ("class", "school"), ("course", "school"),
               ("birthday", "people"), ("live", "identity")]


def topic_for(fact: str) -> str:
    low = fact.lower()
    return next((t for hint, t in TOPIC_HINTS if hint in low), "general")


class ScriptedBackend:
    name = "scripted"

    async def run(self, turn: Turn) -> TurnResult:
        await asyncio.sleep(0.3)                       # look busy, so the dashboard shows 'processing'
        self.turn, self.calls = turn, 0
        prompt = turn.prompt
        # the worker may prepend context; the request is after the last marker
        message = prompt.split("[New message]")[-1].strip()
        answers = []
        lines = [l[2:] for l in message.splitlines() if l.startswith("- ")] \
            if message.startswith("The person sent several messages") else [message]
        for line in lines:
            answers.append(await self.handle(line.strip()))
        return TurnResult(text="\n".join(a for a in answers if a),
                          session_id=turn.session_id or f"scripted-{uuid.uuid4().hex[:8]}",
                          tool_calls=self.calls)

    async def use(self, tool: str, args: dict) -> tuple[bool, str]:
        """A harness tool call, gated exactly like the real backend's."""
        self.calls += 1
        self.turn.log("tool_use", {"tool": tool, "input": args})
        ok, why = await self.turn.gate.check(f"mcp__harness__{tool}", args)
        return (True, self.turn.tools.call(tool, args)) if ok else (False, why)

    async def builtin(self, tool: str, args: dict) -> tuple[bool, str]:
        """A 'Claude Code' built-in tool (Bash, Write), gated, then actually done."""
        self.calls += 1
        self.turn.log("tool_use", {"tool": tool, "input": args})
        ok, why = await self.turn.gate.check(tool, args)
        if not ok:
            return False, why
        ws: Path = self.turn.workspace
        if tool == "Bash":
            p = subprocess.run(args["command"], shell=True, cwd=ws, capture_output=True, text=True, timeout=60)
            return True, (p.stdout + p.stderr).strip()[:1500] or f"(exit {p.returncode}, no output)"
        if tool == "Write":
            path = Path(args["file_path"])
            path = path if path.is_absolute() else ws / path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(args["content"])
            return True, f"wrote {path.relative_to(ws)}"
        return False, "unsupported"

    async def handle(self, text: str) -> str:
        low = text.lower()

        # --- a timer firing: speak up through send_message (the final text of a
        #     timer run is not delivered to anyone)
        if low.startswith("[timer]"):
            task = text.split(":", 1)[-1].strip()
            m = re.match(r"remind the person:?\s*(.*)", task, re.I)
            msg = f"⏰ Reminder: {m.group(1)}" if m else f"⏰ Scheduled task ran: {task}"
            if "digest" in task.lower():
                facts = self.turn.tools.memory.recall("")
                msg = f"📰 Your digest ({datetime.now():%H:%M}). Things I know:\n{facts}"
            ok, out = await self.use("send_message", {"text": msg})
            return f"timer handled ({out})"

        # --- timers
        if m := re.match(r"remind me in (\d+(?:\.\d+)?)\s*(s|sec|second|seconds|m|min|minute|minutes)\s+(?:to\s+)?(.*)", low):
            n, unit, what = float(m.group(1)), m.group(2), text[m.start(3):]
            minutes = n / 60 if unit.startswith("s") else n
            ok, out = await self.use("set_followup", {"prompt": f"Remind the person: {what}", "in_minutes": minutes})
            return f"Okay, I'll remind you to {what}. ({out})" if ok else out
        if m := re.match(r"remind me at (\d{1,2}):(\d{2})\s+(?:to\s+)?(.*)", low):
            at = datetime.now().replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0)
            what = text[m.start(3):]
            ok, out = await self.use("set_followup", {"prompt": f"Remind the person: {what}",
                                                      "at": at.strftime("%Y-%m-%d %H:%M")})
            return f"Okay. ({out})"
        if m := re.match(r"every (minute|day at (\d{1,2}):(\d{2}))\s+(.*)", low):
            cron = "* * * * *" if m.group(1) == "minute" else f"{int(m.group(3))} {int(m.group(2))} * * *"
            what = text[m.start(4):]
            ok, out = await self.use("create_schedule", {"cron": cron, "prompt": what})
            return f"Scheduled. ({out})"
        if low.startswith("list timers") or low.startswith("what timers"):
            return (await self.use("list_timers", {}))[1]
        if m := re.match(r"cancel timer #?(\d+)", low):
            return (await self.use("cancel_timer", {"timer_id": int(m.group(1))}))[1]

        # --- memory
        if m := re.match(r"remember (?:that )?(.*)", text, re.I):
            fact = m.group(1).rstrip(".")
            ok, out = await self.use("remember", {"topic": topic_for(fact), "fact": fact})
            return f"Got it, I'll remember that. ({out})"
        if m := re.match(r"(?:from now on|always) (.*)", text, re.I):
            ok, out = await self.use("add_standing_order", {"text": m.group(0)})
            return f"Understood. ({out})"
        if m := re.match(r"what do you (?:remember|know)(?: about (.*?))?\??$", low):
            ok, out = await self.use("recall", {"query": m.group(1) or ""})
            return f"Here's what I have in memory:\n{out}"
        if m := re.match(r"forget (?:that )?(.*)", low):
            topics = self.turn.tools.memory.topics()
            hit = next((t for t, facts in topics.items() for f in facts if m.group(1) in f.lower()), None)
            if not hit:
                return "I don't have anything like that in memory."
            ok, out = await self.use("forget", {"topic": hit, "contains": m.group(1)})
            return f"Done. ({out})"

        # --- acting on the machine (gated)
        if m := re.match(r"run:?\s+`?(.+?)`?$", text, re.I):
            ok, out = await self.builtin("Bash", {"command": m.group(1)})
            return f"$ {m.group(1)}\n{out}" if ok else f"I couldn't run that: {out}"
        if m := re.match(r"write ([^:]+):\s*(.*)", text, re.I | re.S):
            ok, out = await self.builtin("Write", {"file_path": m.group(1).strip(), "content": m.group(2)})
            return out if ok else f"I couldn't write that: {out}"
        if "push" in low:
            ok, out = await self.builtin("Bash", {"command": "git push origin main"})
            return f"Pushed. {out}" if ok else f"I didn't push: {out}"

        # --- small talk, personalised from memory
        if re.match(r"(hi|hello|hey)\b", low):
            name = re.search(r"my name is (\w+)", self.turn.tools.memory.recall("name"), re.I)
            return f"Hi{' ' + name.group(1) if name else ''}! I'm your always-on agent (offline scripted brain)."
        return ("(scripted brain) I understand: remind me in/at..., every minute/day at..., remember that..., "
                "what do you remember, forget..., run: <cmd>, write <file>: <text>, push, list timers.")
