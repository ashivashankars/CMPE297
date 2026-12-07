"""Integration tests: the worker loop, the channels, and each backend's wiring."""
import asyncio
import json
import sys
import threading
import urllib.request

import pytest

from aoh.backends.base import Turn, TurnResult
from aoh.memory import Memory
from aoh.permissions import Gate, Policy
from aoh.store import Store
from aoh.tools import HarnessTools
from aoh.worker import Worker, ingest


def outbox(worker, kind=None):
    rows = worker.store.x("SELECT * FROM outbox ORDER BY id").fetchall()
    return [r["text"] for r in rows if kind is None or r["kind"] == kind]


async def test_chat_round_trip_and_memory_across_sessions(worker):
    ingest(worker.store, "remember that my name is Archana")
    await worker.drain()
    ingest(worker.store, "/new")
    await worker.drain()
    assert worker.store.get_session() is None
    ingest(worker.store, "hi")
    await worker.drain()
    assert outbox(worker)[-1].startswith("Hi Archana")
    assert worker.store.get_session() is not None


async def test_batching(worker):
    for t in ("remember that I like tea", "remember that I like chess", "what do you remember"):
        ingest(worker.store, t)
    await worker.drain()
    runs = worker.store.x("SELECT event_ids FROM runs").fetchall()
    assert [r["event_ids"] for r in runs] == ["1,2,3"]
    assert len(outbox(worker)) == 1


async def test_timer_run_speaks_only_via_send_message(worker):
    worker.store.enqueue("[Timer] Your follow-up #1 fired: Remind the person: stretch", source="timer",
                         channel="cli")
    await worker.drain()
    assert outbox(worker) == ["⏰ Reminder: stretch"]          # not the run's final text
    assert worker.store.get_session() is None                   # timers don't hijack the chat


class FakeBrain:
    name = "fake"

    def __init__(self):
        self.turns = []

    async def run(self, turn):
        self.turns.append(turn)
        return TurnResult(text="ok", session_id="s-1", cost_usd=0.75)


async def test_session_policy_and_budget(cfg):
    brain = FakeBrain()
    w = Worker(cfg, backend=brain, log=lambda *a: None)
    ingest(w.store, "first")
    await w.drain()
    ingest(w.store, "second")
    await w.drain()
    assert [t.session_id for t in brain.turns] == [None, "s-1"]      # resumed
    w.store.x("UPDATE sessions SET updated_at = datetime('now', '-2 hours')")
    ingest(w.store, "third")
    await w.drain()
    assert brain.turns[-1].session_id is None                         # idle -> new session ...
    assert "Person: second" in brain.turns[-1].prompt                 # ... with recent context
    assert "=== Your memory ===" in brain.turns[-1].system_prompt
    w.config.max_daily_usd = 2.0                                      # 3 x 0.75 spent
    ingest(w.store, "fourth")
    await w.drain()
    assert len(brain.turns) == 3 and "budget" in outbox(w)[-1]


async def test_failed_run_is_reported_and_loop_survives(cfg):
    class Broken:
        name = "broken"
        async def run(self, turn):
            raise RuntimeError("model unavailable")
    w = Worker(cfg, backend=Broken(), log=lambda *a: None)
    ingest(w.store, "hello")
    await w.drain()
    assert "model unavailable" in outbox(w)[-1]
    assert w.store.x("SELECT status FROM events").fetchone()["status"] == "failed"
    assert w.store.x("SELECT status FROM runs").fetchone()["status"] == "error"


async def test_approval_answered_while_worker_is_blocked(worker):
    ingest(worker.store, "push my changes")
    run = asyncio.create_task(worker.drain())
    for _ in range(40):
        await asyncio.sleep(0.1)
        if worker.store.x("SELECT 1 FROM approvals WHERE status='pending'").fetchone():
            break
    assert "queue" not in ingest(worker.store, "deny 1")         # answered directly, never queued
    await run
    assert "didn't push" in outbox(worker, "message")[-1]


async def test_commands(worker):
    ingest(worker.store, "/status")
    ingest(worker.store, "/reflect")
    await worker.drain()
    assert outbox(worker)[0].startswith("backend=scripted")
    assert "memory consolidated" in outbox(worker)[1]


# ---- channels -----------------------------------------------------------------------
def test_gateway(cfg):
    from aoh.channels.gateway import make_server
    cfg.gateway_port = 0
    server = make_server(cfg)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"

    def post(path, data=None):
        req = urllib.request.Request(base + path, data=json.dumps(data or {}).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())
    assert "queued" in post("/api/message", {"text": "hi"})["ok"]
    state = json.loads(urllib.request.urlopen(base + "/api/state").read())
    assert state["inbox"][0]["source"] == "web"
    assert b"always-on harness" in urllib.request.urlopen(base + "/").read()
    s = Store(cfg.db_path)
    s.x("INSERT INTO approvals (channel, tool, request) VALUES ('web', 'Bash', 'x')")
    assert "approved" in post("/api/approvals/1/approve")["ok"]
    s.send("web", "reply")
    assert [m["text"] for m in json.loads(urllib.request.urlopen(base + "/api/web/messages").read())] == ["reply"]
    server.shutdown()


# ---- backend wiring ---------------------------------------------------------------------
def make_turn(cfg, store):
    log = lambda *a: None
    return Turn(prompt="p", system_prompt="sys", session_id="abc",
                tools=HarnessTools(store, Memory(cfg.memory_dir), "cli"),
                gate=Gate(Policy(cfg.workspace), store, "cli", timeout_s=1),
                workspace=cfg.workspace, log=log)


async def test_claude_sdk_wiring(cfg):
    """Everything up to the network call: options, MCP tools, permission hook."""
    pytest.importorskip("claude_agent_sdk")
    from aoh.backends.claude_sdk import ClaudeSDKBackend, harness_mcp_server
    store = Store(cfg.db_path)
    cfg.workspace.mkdir(parents=True, exist_ok=True)
    turn = make_turn(cfg, store)
    opts = ClaudeSDKBackend("claude-sonnet-4-5", 10, 0.5, 60).options(turn)
    assert opts.resume == "abc" and opts.cwd == str(cfg.workspace) and opts.max_budget_usd == 0.5
    assert opts.system_prompt["append"] == "sys" and "CronCreate" in opts.disallowed_tools
    assert "harness" in opts.mcp_servers
    # the PreToolUse hook runs our gate
    hook = opts.hooks["PreToolUse"][0].hooks[0]
    allow = await hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}, "t1", None)
    deny = await hook({"tool_name": "Bash", "tool_input": {"command": "rm -rf /"}}, "t2", None)
    assert allow["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    result = await opts.can_use_tool("Write", {"file_path": "/etc/x", "content": ""}, None)
    assert result.behavior == "deny"
    # the MCP tools reach the harness
    from aoh.backends.claude_sdk import harness_sdk_tools
    tools = {t.name: t for t in harness_sdk_tools(turn)}
    assert {"send_message", "set_followup", "remember", "recall"} <= set(tools)
    assert tools["set_followup"].input_schema["required"] == ["prompt"]
    out = await tools["remember"].handler({"topic": "work", "fact": "TPM"})
    assert "saved" in out["content"][0]["text"]
    out = await tools["set_followup"].handler({"prompt": "check", "in_minutes": 5, "at": ""})
    assert "set for" in out["content"][0]["text"]
    assert "TPM" in Memory(cfg.memory_dir).recall("work")


async def test_cli_backend_directives(cfg):
    from aoh.backends.cli import CLIBackend
    store = Store(cfg.db_path)
    cfg.workspace.mkdir(parents=True, exist_ok=True)
    fake_cli = [sys.executable, "-c",
                "print('Sure!'); print('@remember work | is a TPM'); print('@followup 5 | check the build')"]
    result = await CLIBackend(fake_cli).run(make_turn(cfg, store))
    assert result.text == "Sure!" and result.tool_calls == 2
    assert "TPM" in Memory(cfg.memory_dir).recall("work")
    assert store.x("SELECT count(*) FROM timers").fetchone()[0] == 1
