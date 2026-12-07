"""The harness tools: how the agent acts on the harness itself (talk to you
mid-run, set timers, use memory). Defined once here, engine-neutral; each
backend adapts them to its engine (an in-process MCP server for the Claude
Agent SDK, direct calls for the scripted brain)."""
from __future__ import annotations

from aoh import timers
from aoh.memory import Memory
from aoh.store import Store

SPECS = {
    "send_message": ("Send the person a chat message right now, mid-run. Your final answer is "
                     "delivered anyway, so use this for a short heads-up before slow work, or to "
                     "speak from a timer run (where nobody reads your final answer).",
                     {"text": str}, None),
    "set_followup": ("Wake yourself up later, once. The run that fires gets ONLY `prompt` (no memory "
                     "of this chat), so make it self-contained. Give in_minutes, or at as local time "
                     "'YYYY-MM-DD HH:MM'.",
                     {"prompt": str, "in_minutes": float, "at": str}, ["prompt"]),
    "create_schedule": ("Run `prompt` repeatedly on a cron schedule in local time, e.g. '0 8 * * 1-5' "
                        "= weekdays 08:00. Each run is a fresh session; write the prompt to stand alone.",
                        {"cron": str, "prompt": str}, None),
    "list_timers": ("List pending follow-ups and schedules.", {}, None),
    "cancel_timer": ("Cancel a follow-up or stop a schedule by id.", {"timer_id": int}, None),
    "remember": ("Save a durable fact about the person or their world to long-term memory, under a "
                 "short topic like 'preferences', 'projects', 'people'. One fact per call.",
                 {"topic": str, "fact": str}, None),
    "recall": ("Search long-term memory. Returns matching facts with their topic.", {"query": str}, None),
    "forget": ("Remove facts containing `contains` from a topic (or the whole topic if contains "
               "is empty). Only when the person asks you to forget something.",
               {"topic": str, "contains": str}, ["topic"]),
    "add_standing_order": ("Save a standing instruction from the person about how you should behave "
                           "from now on ('always reply in bullets').", {"text": str}, None),
}


JSON_TYPES = {str: "string", float: "number", int: "integer"}


def json_schema(name: str) -> dict:
    """SPECS entry -> JSON Schema. `required` None means every field is required."""
    _, fields, required = SPECS[name]
    return {"type": "object",
            "properties": {k: {"type": JSON_TYPES[t]} for k, t in fields.items()},
            "required": list(fields) if required is None else required}


class HarnessTools:
    def __init__(self, store: Store, memory: Memory, channel: str, max_schedules: int = 10,
                 on_log=lambda *a: None):
        self.store, self.memory, self.channel = store, memory, channel
        self.max_schedules, self.log = max_schedules, on_log
        self.messages_sent = 0

    def call(self, name: str, args: dict) -> str:
        if name not in SPECS:
            return f"error: unknown tool {name}"
        try:
            result = getattr(self, name)(**args)
        except TypeError as e:
            result = f"error: bad arguments: {e}"
        self.log("harness_tool", {"tool": name, "args": args, "result": result})
        return result

    def send_message(self, text: str) -> str:
        self.store.send(self.channel, text)
        self.messages_sent += 1
        return "sent"

    def set_followup(self, prompt: str, in_minutes: float | None = None, at: str | None = None) -> str:
        return timers.set_followup(self.store, prompt, in_minutes=in_minutes if not at else None,
                                   at=at or None, channel=self.channel)

    def create_schedule(self, cron: str, prompt: str) -> str:
        return timers.create_schedule(self.store, cron, prompt, channel=self.channel,
                                      max_schedules=self.max_schedules)

    def list_timers(self) -> str:
        return timers.list_timers(self.store)

    def cancel_timer(self, timer_id: int) -> str:
        return timers.cancel_timer(self.store, timer_id)

    def remember(self, topic: str, fact: str) -> str:
        return self.memory.remember(topic, fact)

    def recall(self, query: str = "") -> str:
        return self.memory.recall(query)

    def forget(self, topic: str, contains: str = "") -> str:
        return self.memory.forget(topic, contains)

    def add_standing_order(self, text: str) -> str:
        return self.memory.add_instruction(text)
