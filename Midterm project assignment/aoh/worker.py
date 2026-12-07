"""The worker: the always-on loop. It is the only thing that runs the agent.

    forever:
        event = claim the oldest pending inbox event
        if it's a harness command (/new, /reflect, /status): handle it, no LLM
        if it's chat: batch other pending chat messages into the same run,
                      resume the chat session (or start fresh with recent context)
        if it's a timer: fresh session, the timer prompt stands alone
        check the daily budget
        build the system prompt: role + standing orders + memory index + now
        run the backend with the harness tools and the permission gate
        chat   -> final answer goes to the outbox
        timer  -> final answer is NOT delivered (nobody asked); the agent
                  speaks with send_message if it has something to say
        record the run (tokens, cost, tool calls, transcript) for the audit trail

One run at a time, on purpose: memory files and sessions never race.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime

from aoh.backends.base import Backend, Turn, make_backend
from aoh.config import Config
from aoh.memory import Memory
from aoh.permissions import Gate, Policy, parse_approval_reply, resolve
from aoh.store import Store
from aoh.tools import HarnessTools

SYSTEM_PROMPT = """\
You are a personal agent that lives on a server and can be reached at any time.
You are not running continuously: a harness wakes you for each event (a chat
message, or a timer you set), you handle it in one run, and you stop.

- The person only sees your FINAL message of a chat run. Make it complete and
  write it like a chat message. Use send_message only for a short heads-up
  before slow work.
- For anything later or repeating, use set_followup / create_schedule. The run
  that fires starts with no memory of this chat, so write self-contained prompts.
- In a timer run nobody reads your final message: if the person should hear
  something, call send_message; otherwise stay quiet.
- Memory: the index below lists what you know. Use recall() before saying you
  don't know something about the person, remember() for durable facts they
  tell you, add_standing_order() for "from now on..." instructions.
- Some actions need the person's approval; the tool call waits for them. If a
  call is denied, do not try another route to the same result. Say what you
  couldn't do.
"""

REFLECT_PROMPT = """\
[Reflect] Nightly memory maintenance. Nobody is waiting for an answer.
Here are the conversations since the last reflection:

{transcript}

Using recall/remember/forget: save durable facts the person stated that are
not yet in memory, fix facts that changed, and remove duplicates. Do not save
your own suggestions, search results, or one-off details. Then stop."""

COMMANDS = {"/new", "/reflect", "/status", "/help"}
CHAT_SOURCES = ("cli", "web", "telegram")


def ingest(store: Store, text: str, source: str = "cli", channel: str | None = None) -> str:
    """The one way into the inbox, used by every channel. 'approve 3' / 'deny 3'
    are answered right here, not queued: the worker may be blocked inside the
    very run that is waiting for that answer."""
    channel = channel or source
    reply = parse_approval_reply(text)
    if reply:
        result = resolve(store, *reply)
        store.send(channel, result, kind="notice")
        return result
    event_id = store.enqueue(text, source=source, channel=channel)
    return f"queued as event #{event_id}"


class Worker:
    def __init__(self, config: Config, backend: Backend | None = None, log=print):
        self.config = config
        self.store = Store(config.db_path)
        self.memory = Memory(config.memory_dir)
        self.policy = Policy(config.workspace, config.permissions)
        self.backend = backend or make_backend(config)
        self.say = log
        config.logs_dir.mkdir(parents=True, exist_ok=True)
        self.prepare_workspace()

    def prepare_workspace(self):
        ws = self.config.workspace
        ws.mkdir(parents=True, exist_ok=True)
        claude_md = ws / "CLAUDE.md"
        if not claude_md.exists():
            claude_md.write_text("# Agent workspace\n\nYour files, notes and memory live here. "
                                 "Memory is in memory/ (see MEMORY.md).\n")

    # ---- helpers ---------------------------------------------------------------
    def reply(self, events, text: str, deliver: bool = True, status: str = "done"):
        self.store.finish(events, text, status)
        if deliver and text:
            self.store.send(events[0]["channel"], text)

    def system_prompt(self, channel: str) -> str:
        now = datetime.now().astimezone().strftime("%A %Y-%m-%d %H:%M %Z")
        return (f"{SYSTEM_PROMPT}\nNow: {now}. Reply channel: {channel}.\n\n"
                f"=== Your memory ===\n{self.memory.for_prompt()}\n")

    def recent_chat(self, before_id: int, pairs: int = 3) -> str:
        rows = self.store.x(f"""SELECT text, reply FROM events
                                WHERE source IN ({','.join('?' * len(CHAT_SOURCES))})
                                AND status = 'done' AND id < ? AND substr(text, 1, 1) != '/'
                                AND id > (SELECT coalesce(max(id), 0) FROM events WHERE trim(text) = '/new')
                                ORDER BY id DESC LIMIT ?""",
                            (*CHAT_SOURCES, before_id, pairs)).fetchall()
        return "\n\n".join(f"Person: {r['text']}\nYou: {(r['reply'] or '')[:800]}" for r in reversed(rows))

    # ---- harness commands ----------------------------------------------------
    async def command(self, event):
        cmd = event["text"].strip().split()[0]
        if cmd == "/new":
            self.store.clear_session()
            return self.reply([event], "Started a new conversation. (Memory is kept.)")
        if cmd == "/status":
            s = self.store
            pending = s.x("SELECT count(*) FROM events WHERE status = 'pending'").fetchone()[0]
            timers = s.x("SELECT count(*) FROM timers WHERE status = 'pending'").fetchone()[0]
            runs = s.x("SELECT count(*) FROM runs").fetchone()[0]
            return self.reply([event], f"backend={self.backend.name} | inbox pending={pending} | "
                              f"timers={timers} | runs={runs} | spent today=${s.spent_today():.4f} "
                              f"of ${self.config.max_daily_usd:.2f} | memory topics={len(self.memory.topics())}")
        if cmd == "/help":
            return self.reply([event], "Commands: /new (fresh conversation), /status, /reflect "
                              "(tidy memory now), approve N / deny N (answer an approval).")
        if cmd == "/reflect":
            summary = self.memory.consolidate()
            if self.backend.name != "scripted":     # an LLM can also merge and rewrite
                rows = self.store.x("""SELECT text, reply FROM events WHERE source != 'timer'
                    AND created_at > datetime('now', '-1 day') AND substr(text, 1, 1) != '/'
                    ORDER BY id""").fetchall()
                if rows:
                    transcript = "\n\n".join(f"Person: {r['text']}\nYou: {(r['reply'] or '')[:500]}" for r in rows)
                    result = await self.run_agent([event], REFLECT_PROMPT.format(transcript=transcript),
                                                  session_id=None, deliver=False, keep_session=False)
                    summary += f"; agent review: {result or 'failed'}"
            deliver = event["source"] != "timer"       # the nightly run stays quiet
            return self.reply([event], summary, deliver=deliver)

    # ---- the agent -------------------------------------------------------------
    async def run_agent(self, events, prompt: str, session_id: str | None, deliver: bool,
                        keep_session: bool = True):
        channel = events[0]["channel"]
        run_log = self.config.logs_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{events[0]['id']}.jsonl"
        log_file = run_log.open("a")

        def log(kind: str, data: dict):
            log_file.write(json.dumps({"t": time.time(), "kind": kind, **data}, default=str) + "\n")
            log_file.flush()
            if kind in ("tool_use", "permission", "approval", "harness_tool"):
                brief = {k: v for k, v in data.items() if k in ("tool", "verdict", "status", "result", "request")}
                self.say(f"        {kind}: {json.dumps(brief, default=str)[:160]}")

        gate = Gate(self.policy, self.store, channel, self.config.approval_timeout_s, on_log=log)
        tools = HarnessTools(self.store, self.memory, channel, self.config.max_schedules, on_log=log)
        turn = Turn(prompt=prompt, system_prompt=self.system_prompt(channel), session_id=session_id,
                    tools=tools, gate=gate, workspace=self.config.workspace, log=log)
        log("start", {"prompt": prompt, "session_id": session_id, "backend": self.backend.name})
        started = time.time()
        ids = ",".join(str(e["id"]) for e in events)
        try:
            result = await asyncio.wait_for(self.backend.run(turn), self.config.run_timeout_s)
        except Exception as error:
            message = str(error) or type(error).__name__
            log("error", {"error": message})
            log_file.close()
            self.store.record_run(event_ids=ids, backend=self.backend.name, session_id=session_id,
                                  status="error", duration_s=time.time() - started, log_path=str(run_log))
            self.reply(events, f"Sorry, that run failed: {message[:300]}", deliver=deliver, status="failed")
            self.say(f"worker: #{ids} failed: {message[:200]}")
            return None
        log("result", {"text": result.text, "cost_usd": result.cost_usd, "denials": gate.denials})
        log_file.close()
        self.store.record_run(event_ids=ids, backend=self.backend.name, session_id=result.session_id,
                              status="ok", cost_usd=result.cost_usd, input_tokens=result.input_tokens,
                              output_tokens=result.output_tokens, tool_calls=result.tool_calls,
                              duration_s=round(time.time() - started, 2), log_path=str(run_log))
        if keep_session and events[0]["source"] in CHAT_SOURCES and result.session_id:
            self.store.save_session(result.session_id)
        self.reply(events, result.text, deliver=deliver)
        self.say(f"worker: #{ids} done in {time.time() - started:.1f}s  tools={result.tool_calls} "
                 f"cost=${result.cost_usd:.4f}  reply={result.text[:100]!r}")
        return result.text

    async def handle(self, event):
        text = event["text"].strip()
        if text.split()[0] in COMMANDS if text else False:
            self.say(f"worker: #{event['id']} command {text}")
            return await self.command(event)

        events = [event]
        if event["source"] in CHAT_SOURCES:
            events += self.store.claim_more_from(event["channel"])
            events.sort(key=lambda e: e["id"])
        ids = " ".join(f"#{e['id']}" for e in events)
        self.say(f"worker: {ids} [{event['source']}] pending -> processing: {text[:80]!r}")

        if self.store.spent_today() >= self.config.max_daily_usd:
            self.store.record_run(event_ids=",".join(str(e['id']) for e in events),
                                  backend=self.backend.name, status="refused")
            return self.reply(events, f"Daily budget of ${self.config.max_daily_usd:.2f} reached; "
                              "I'll pick up new work tomorrow.", deliver=event["source"] in CHAT_SOURCES)

        if len(events) == 1:
            prompt = text
        else:
            prompt = "The person sent several messages. Answer them together:\n" + "\n".join(
                f"- {e['text']}" for e in events)

        if event["source"] in CHAT_SOURCES:
            row = self.store.get_session()
            if row and row["idle_min"] < self.config.session_idle_minutes:
                session_id = row["session_id"]
                self.say(f"        session: resume {session_id} (idle {row['idle_min']:.0f} min)")
            else:
                session_id = None
                history = self.recent_chat(events[0]["id"])
                if history:
                    prompt = f"[Earlier in this chat, already answered]\n\n{history}\n\n[New message]\n\n{prompt}"
                self.say(f"        session: new{' (with recent context)' if history else ''}")
            return await self.run_agent(events, prompt, session_id, deliver=True)
        # timers and system events: a fresh session; the final text is not delivered
        self.say("        session: new (timer runs stand alone)")
        return await self.run_agent(events, prompt, None, deliver=False)

    async def run_forever(self, poll: float = 0.5):
        recovered = self.store.recover()
        if recovered:
            self.say(f"worker: recovered {recovered} event(s) left mid-run by a crash")
        self.say(f"worker: waiting for events (backend: {self.backend.name})")
        while True:
            event = self.store.claim_next()
            if event is None:
                await asyncio.sleep(poll)
                continue
            try:
                await self.handle(event)
            except Exception as error:          # the loop must survive anything
                self.say(f"worker: #{event['id']} crashed: {error!r}")
                self.store.finish([event], f"internal error: {error!r}", "failed")

    async def drain(self):
        """Process everything currently pending, then return (tests, demos)."""
        while (event := self.store.claim_next()) is not None:
            await self.handle(event)
