"""The durable state: one SQLite file shared by every process.

Every queue here moves through explicit states, claimed with a single
UPDATE ... RETURNING, so two processes never take the same row and a crash
never loses one:

    events     (the INBOX)   pending -> processing -> done | failed
    outbox     (the OUTBOX)  pending -> sent
    timers                   pending -> fired | cancelled   (a cron schedule stays pending)
    approvals                pending -> approved | denied | expired
    sessions   which engine session the chat is in
    runs       one row per agent run: tokens, cost, outcome (the audit trail)
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY,
    source     TEXT NOT NULL,                     -- who woke the agent: cli | web | telegram | timer | system
    channel    TEXT NOT NULL,                     -- where the reply goes
    text       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending',
    reply      TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS outbox (
    id         INTEGER PRIMARY KEY,
    channel    TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'message',   -- message | approval | notice
    text       TEXT NOT NULL,
    ref        INTEGER,                           -- approval id for kind = approval
    status     TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at    TEXT
);
CREATE TABLE IF NOT EXISTS timers (
    id         INTEGER PRIMARY KEY,
    prompt     TEXT NOT NULL,                     -- what the agent should do when it fires
    due_at     TEXT NOT NULL,                     -- UTC 'YYYY-MM-DD HH:MM:SS'
    cron       TEXT,                              -- set for repeating schedules (local time)
    channel    TEXT NOT NULL DEFAULT 'cli',       -- where a message from that run should go
    status     TEXT NOT NULL DEFAULT 'pending',
    created_by TEXT NOT NULL DEFAULT 'agent',     -- agent | harness
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS approvals (
    id         INTEGER PRIMARY KEY,
    channel    TEXT NOT NULL,
    tool       TEXT NOT NULL,
    request    TEXT NOT NULL,                     -- human-readable: what the agent wants to do
    reason     TEXT,                              -- which policy rule asked
    status     TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    key        TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS runs (
    id            INTEGER PRIMARY KEY,
    event_ids     TEXT NOT NULL,
    backend       TEXT NOT NULL,
    session_id    TEXT,
    status        TEXT NOT NULL,                  -- ok | error | refused
    cost_usd      REAL NOT NULL DEFAULT 0,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    tool_calls    INTEGER NOT NULL DEFAULT 0,
    duration_s    REAL NOT NULL DEFAULT 0,
    log_path      TEXT,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

DB_TIME = "%Y-%m-%d %H:%M:%S"   # the format SQLite's CURRENT_TIMESTAMP uses (UTC)


def utc_text(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(DB_TIME)


def local_text(db_time: str) -> str:
    """'2026-12-07 02:00:00' (UTC) -> 'Sun 06 Dec 18:00' in local time."""
    dt = datetime.strptime(db_time, DB_TIME).replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%a %d %b %H:%M")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")    # readers never block the writer
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript(SCHEMA)

    def x(self, sql: str, args=()):
        return self.db.execute(sql, args)

    # ---- inbox ---------------------------------------------------------------
    def enqueue(self, text: str, source: str = "cli", channel: str | None = None) -> int:
        row = self.x("INSERT INTO events (source, channel, text) VALUES (?, ?, ?) RETURNING id",
                     (source, channel or source, text)).fetchone()
        return row["id"]

    def claim_next(self):
        """pending -> processing for the oldest event, atomically."""
        return self.x("""UPDATE events SET status = 'processing'
                         WHERE id = (SELECT id FROM events WHERE status = 'pending' ORDER BY id LIMIT 1)
                         RETURNING *""").fetchone()

    def claim_more_from(self, channel: str, before_command=True):
        """Batching: other pending chat messages on the same channel join this run
        (a person typing 'hi' / 'one more thing' / 'actually...' gets one answer).
        Slash commands never join: they are handled on their own."""
        return self.x("""UPDATE events SET status = 'processing'
                         WHERE status = 'pending' AND channel = ? AND source != 'timer'
                           AND substr(trim(text), 1, 1) != '/'
                         RETURNING *""", (channel,)).fetchall()

    def finish(self, events, reply: str, status: str = "done"):
        self.db.executemany("UPDATE events SET status = ?, reply = ? WHERE id = ?",
                            [(status, reply, e["id"]) for e in events])

    def recover(self) -> int:
        """Crash recovery: a worker that died mid-run left events 'processing'."""
        return self.x("UPDATE events SET status = 'pending' WHERE status = 'processing'").rowcount

    def last_chat_channel(self) -> str:
        row = self.x("""SELECT channel FROM events WHERE source NOT IN ('timer', 'system')
                        ORDER BY id DESC LIMIT 1""").fetchone()
        return row["channel"] if row else "cli"

    # ---- outbox --------------------------------------------------------------
    def send(self, channel: str, text: str, kind: str = "message", ref: int | None = None) -> int:
        return self.x("INSERT INTO outbox (channel, kind, text, ref) VALUES (?, ?, ?, ?) RETURNING id",
                      (channel, kind, text, ref)).fetchone()["id"]

    def claim_outbox(self, channels: tuple[str, ...]):
        """pending -> sent for everything addressed to these channels. A channel
        calls this, then delivers. ('*' claims everything: the dashboard.)"""
        if "*" in channels:
            return self.x("""UPDATE outbox SET status = 'sent', sent_at = CURRENT_TIMESTAMP
                             WHERE status = 'pending' RETURNING *""").fetchall()
        marks = ",".join("?" * len(channels))
        return self.x(f"""UPDATE outbox SET status = 'sent', sent_at = CURRENT_TIMESTAMP
                          WHERE status = 'pending' AND channel IN ({marks}) RETURNING *""",
                      channels).fetchall()

    # ---- sessions ------------------------------------------------------------
    def get_session(self, key: str = "chat"):
        return self.x("""SELECT session_id, (julianday('now') - julianday(updated_at)) * 1440 AS idle_min
                         FROM sessions WHERE key = ?""", (key,)).fetchone()

    def save_session(self, session_id: str, key: str = "chat"):
        self.x("""INSERT INTO sessions (key, session_id) VALUES (?, ?)
                  ON CONFLICT (key) DO UPDATE SET session_id = excluded.session_id,
                                                  updated_at = CURRENT_TIMESTAMP""", (key, session_id))

    def clear_session(self, key: str = "chat"):
        self.x("DELETE FROM sessions WHERE key = ?", (key,))

    # ---- runs (audit + budget) ----------------------------------------------
    def record_run(self, **row) -> int:
        cols = ",".join(row)
        return self.x(f"INSERT INTO runs ({cols}) VALUES ({','.join('?' * len(row))}) RETURNING id",
                      tuple(row.values())).fetchone()["id"]

    def spent_today(self) -> float:
        return self.x("""SELECT coalesce(sum(cost_usd), 0) FROM runs
                         WHERE date(created_at) = date('now')""").fetchone()[0]

    # ---- snapshot for the dashboard / CLI -------------------------------------
    def snapshot(self, limit: int = 30) -> dict:
        q = lambda sql: [dict(r) for r in self.x(sql).fetchall()]
        return {
            "inbox": q(f"SELECT * FROM events ORDER BY id DESC LIMIT {limit}"),
            "outbox": q(f"SELECT * FROM outbox ORDER BY id DESC LIMIT {limit}"),
            "timers": q("SELECT * FROM timers WHERE status = 'pending' ORDER BY due_at"),
            "approvals": q(f"SELECT * FROM approvals ORDER BY id DESC LIMIT {limit}"),
            "runs": q(f"SELECT * FROM runs ORDER BY id DESC LIMIT {limit}"),
            "spent_today": self.spent_today(),
        }
