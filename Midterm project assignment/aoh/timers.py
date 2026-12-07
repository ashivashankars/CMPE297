"""Timers: how an agent that only runs when woken up can still act on its own.

A timer is just a row with a due time. The scheduler checks once a second and
turns each due timer into an ordinary inbox event (source = 'timer'). It never
calls the agent itself: one entry point, one queue, one place to reason about.

  * one-shot follow-ups:  "remind me in 20 minutes", "check the build at 18:00"
  * cron schedules:       "every weekday at 8:00" (local time); they stay pending
                          and move to their next run, counted from *now*, so a
                          laptop that slept through 8 runs fires once, not 8 times
  * harness schedules:    the nightly /reflect (memory consolidation)

Firing and enqueueing happen in one transaction, so a crash can't lose or
double a timer.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from croniter import croniter

from aoh.store import Store, local_text, utc_text


def next_cron(cron: str) -> str:
    now = datetime.now().astimezone()
    return utc_text(croniter(cron, now).get_next(datetime))


def set_followup(store: Store, prompt: str, in_minutes: float | None = None, at: str | None = None,
                 channel: str = "cli") -> str:
    if at:
        due = datetime.fromisoformat(at)
        due = due.astimezone() if due.tzinfo is None else due   # naive = local time
    elif in_minutes is not None:
        due = datetime.now(timezone.utc) + timedelta(minutes=float(in_minutes))
    else:
        return "error: give in_minutes or at"
    if due < datetime.now(timezone.utc) - timedelta(seconds=1):
        return "error: that time has already passed"
    row = store.x("INSERT INTO timers (prompt, due_at, channel) VALUES (?, ?, ?) RETURNING *",
                  (prompt, utc_text(due), channel)).fetchone()
    return f"timer #{row['id']} set for {local_text(row['due_at'])}"


def create_schedule(store: Store, cron: str, prompt: str, channel: str = "cli",
                    max_schedules: int = 10, created_by: str = "agent") -> str:
    if not croniter.is_valid(cron):
        return f"error: {cron!r} is not a valid cron expression"
    count = store.x("""SELECT count(*) FROM timers WHERE cron IS NOT NULL AND status = 'pending'
                       AND created_by = 'agent'""").fetchone()[0]
    if created_by == "agent" and count >= max_schedules:
        return f"error: already {count} schedules; cancel one first (list_timers)"
    row = store.x("""INSERT INTO timers (prompt, due_at, cron, channel, created_by)
                     VALUES (?, ?, ?, ?, ?) RETURNING *""",
                  (prompt, next_cron(cron), cron, channel, created_by)).fetchone()
    return f"schedule #{row['id']} set ({cron}), first run {local_text(row['due_at'])}"


def list_timers(store: Store) -> str:
    rows = store.x("SELECT * FROM timers WHERE status = 'pending' ORDER BY due_at").fetchall()
    return "\n".join(f"#{t['id']} next {local_text(t['due_at'])}"
                     + (f" (repeats {t['cron']})" if t["cron"] else "")
                     + f" [{t['created_by']}]: {t['prompt']}" for t in rows) or "no timers"


def cancel_timer(store: Store, timer_id: int) -> str:
    n = store.x("""UPDATE timers SET status = 'cancelled' WHERE id = ? AND status = 'pending'
                   AND created_by = 'agent'""", (int(timer_id),)).rowcount
    return f"timer #{timer_id} cancelled" if n else f"no pending timer #{timer_id} you can cancel"


def ensure_harness_schedules(store: Store, reflect_cron: str):
    if reflect_cron and not store.x("""SELECT 1 FROM timers WHERE prompt = '/reflect'
                                       AND status = 'pending'""").fetchone():
        create_schedule(store, reflect_cron, "/reflect", channel="system", created_by="harness")


def tick(store: Store) -> list[int]:
    """Fire every due timer into the inbox. Returns the new event ids."""
    fired = []
    store.x("BEGIN IMMEDIATE")
    try:
        due = store.x("""SELECT * FROM timers WHERE status = 'pending'
                         AND due_at <= strftime('%Y-%m-%d %H:%M:%S', 'now')""").fetchall()
        for t in due:
            if t["cron"]:
                store.x("UPDATE timers SET due_at = ? WHERE id = ?", (next_cron(t["cron"]), t["id"]))
                what = f"[Timer] Your schedule #{t['id']} ({t['cron']}) fired"
            else:
                store.x("UPDATE timers SET status = 'fired' WHERE id = ?", (t["id"],))
                what = f"[Timer] Your follow-up #{t['id']} fired"
            # harness commands (/reflect) go in as-is; the worker handles them
            text = t["prompt"] if t["prompt"].startswith("/") else f"{what}: {t['prompt']}"
            fired.append(store.enqueue(text, source="timer", channel=t["channel"]))
        store.x("COMMIT")
    except Exception:
        store.x("ROLLBACK")
        raise
    return fired


async def run_scheduler(store: Store, reflect_cron: str, log=print, interval: float = 1.0):
    ensure_harness_schedules(store, reflect_cron)
    log("scheduler: running")
    while True:
        for event_id in tick(store):
            log(f"scheduler: timer fired -> inbox event #{event_id}")
        await asyncio.sleep(interval)
