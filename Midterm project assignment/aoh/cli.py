"""The `aoh` command: run the harness, and poke it from a terminal.

    aoh run                 worker + scheduler + web dashboard (+ Telegram if configured)
    aoh chat                interactive chat on the 'cli' channel (approve N / deny N work here)
    aoh say "text"          queue one message (add --wait to print the reply)
    aoh watch               print everything the outbox sends to the 'cli' channel
    aoh status              counts, budget, backend
    aoh inbox | outbox | timers | approvals | runs | memory
    aoh approve N | deny N  answer a permission request
    aoh demo                a guided, offline tour of all five pieces (scripted brain)
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import threading
import time

from aoh import config as config_mod
from aoh.memory import Memory
from aoh.permissions import resolve
from aoh.store import Store, local_text
from aoh.worker import ingest

C = {"dim": "\033[2m", "b": "\033[1m", "g": "\033[32m", "y": "\033[33m", "r": "\033[31m",
     "c": "\033[36m", "m": "\033[35m", "x": "\033[0m"}


def stamp(msg: str):
    print(f"{C['dim']}{time.strftime('%H:%M:%S')}{C['x']} {msg}", flush=True)


async def run_all(cfg, with_gateway=True):
    from aoh.timers import run_scheduler
    from aoh.worker import Worker
    worker = Worker(cfg, log=stamp)
    tasks = [worker.run_forever(), run_scheduler(Store(cfg.db_path), cfg.reflect_cron, log=stamp)]
    if with_gateway:
        from aoh.channels.gateway import start_in_thread
        start_in_thread(cfg, log=stamp)
    if cfg.telegram_token and cfg.telegram_chat_id:
        from aoh.channels.telegram import Telegram
        tasks.append(Telegram(cfg, log=stamp).run())
    await asyncio.gather(*tasks)


def print_outbox(store: Store, channels=("cli",)):
    for row in store.claim_outbox(channels):
        color = C["r"] if row["kind"] == "approval" else C["g"]
        label = {"approval": "needs approval", "notice": "harness"}.get(row["kind"], "agent")
        print(f"\n{color}{C['b']}[{label}]{C['x']} {row['text']}", flush=True)


def watch(store: Store, stop: threading.Event | None = None):
    while not (stop and stop.is_set()):
        print_outbox(store)
        time.sleep(0.5)


def chat(cfg):
    store = Store(cfg.db_path)
    out = Store(cfg.db_path)
    print(f"{C['b']}Chatting on the 'cli' channel.{C['x']} The harness must be running (`aoh run`).\n"
          "Type a message; `approve N` / `deny N` answers a permission request; Ctrl-D to quit.")
    stop = threading.Event()
    threading.Thread(target=watch, args=(out, stop), daemon=True).start()
    try:
        while True:
            text = input(f"{C['c']}you>{C['x']} ").strip()
            if text:
                ingest(store, text, source="cli")
    except (EOFError, KeyboardInterrupt):
        stop.set()
        print()


def table(rows, cols):
    if not rows:
        print(f"{C['dim']}(empty){C['x']}")
        return
    for r in rows:
        print("  ".join(f"{str(r[c])[:70]:<{w}}" for c, w in cols))


def main(argv=None):
    p = argparse.ArgumentParser(prog="aoh", description="A minimal always-on agent harness.")
    p.add_argument("--config", help="path to config.toml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run").add_argument("--no-gateway", action="store_true")
    sub.add_parser("chat")
    s = sub.add_parser("say")
    s.add_argument("text", nargs="+")
    s.add_argument("--wait", action="store_true", help="wait for and print the reply")
    for name in ("watch", "status", "inbox", "outbox", "timers", "approvals", "runs", "memory"):
        sub.add_parser(name)
    for name in ("approve", "deny"):
        sub.add_parser(name).add_argument("id", type=int)
    d = sub.add_parser("demo")
    d.add_argument("--fast", action="store_true", help="no pauses between steps")
    args = p.parse_args(argv)

    if args.cmd == "demo":
        from aoh.demo import main as demo
        return demo(fast=args.fast)

    cfg = config_mod.load(args.config)
    store = Store(cfg.db_path)

    if args.cmd == "run":
        stamp(f"harness: home={cfg.home} backend={cfg.backend}")
        try:
            asyncio.run(run_all(cfg, with_gateway=not args.no_gateway))
        except KeyboardInterrupt:
            stamp("harness: stopped")
    elif args.cmd == "chat":
        chat(cfg)
    elif args.cmd == "say":
        text = " ".join(args.text)
        print(ingest(store, text, source="cli"))
        if args.wait:
            last = store.x("SELECT max(id) FROM events").fetchone()[0]
            while True:
                row = store.x("SELECT status, reply FROM events WHERE id = ?", (last,)).fetchone()
                print_outbox(store)
                if row["status"] in ("done", "failed"):
                    break
                time.sleep(0.5)
    elif args.cmd == "watch":
        print("watching the outbox for the 'cli' channel (Ctrl-C to stop)")
        try:
            watch(store)
        except KeyboardInterrupt:
            pass
    elif args.cmd in ("approve", "deny"):
        print(resolve(store, args.id, args.cmd == "approve"))
    elif args.cmd == "status":
        snap = store.snapshot()
        mem = Memory(cfg.memory_dir)
        print(f"backend: {cfg.backend}   home: {cfg.home}")
        print(f"inbox pending: {sum(e['status'] == 'pending' for e in snap['inbox'])}   "
              f"timers: {len(snap['timers'])}   approvals pending: "
              f"{sum(a['status'] == 'pending' for a in snap['approvals'])}")
        print(f"memory topics: {len(mem.topics())}   spent today: ${snap['spent_today']:.4f} "
              f"of ${cfg.max_daily_usd:.2f}")
    elif args.cmd == "inbox":
        table(store.x("SELECT * FROM events ORDER BY id DESC LIMIT 20").fetchall(),
              [("id", 4), ("source", 9), ("status", 11), ("text", 60)])
    elif args.cmd == "outbox":
        table(store.x("SELECT * FROM outbox ORDER BY id DESC LIMIT 20").fetchall(),
              [("id", 4), ("channel", 9), ("kind", 9), ("status", 8), ("text", 60)])
    elif args.cmd == "timers":
        rows = store.x("SELECT * FROM timers WHERE status = 'pending' ORDER BY due_at").fetchall()
        rows = [dict(r, due=local_text(r["due_at"])) for r in rows]
        table(rows, [("id", 4), ("due", 17), ("cron", 12), ("created_by", 8), ("prompt", 50)])
    elif args.cmd == "approvals":
        table(store.x("SELECT * FROM approvals ORDER BY id DESC LIMIT 20").fetchall(),
              [("id", 4), ("status", 9), ("tool", 6), ("request", 60)])
    elif args.cmd == "runs":
        table(store.x("SELECT * FROM runs ORDER BY id DESC LIMIT 20").fetchall(),
              [("id", 4), ("event_ids", 9), ("backend", 9), ("status", 7), ("tool_calls", 4),
               ("cost_usd", 8), ("duration_s", 6)])
    elif args.cmd == "memory":
        mem = Memory(cfg.memory_dir)
        print((mem.root / "instructions.md").read_text())
        print(mem.recall(""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
