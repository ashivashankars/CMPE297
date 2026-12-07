# Always-On Agent Harness

**CMPE 297 · Midterm project:** a minimal always-on personal agent, built to show how the pieces of an agent that lives on a server fit together. The pieces are an **inbox**, **timers**, **memory**, **permissions** and an **outbox**, built around a pluggable coding-agent SDK (the Claude Agent SDK, any coding CLI, or an offline scripted brain).

> 🎥 **Video walkthrough & demo:** `https://drive.google.com/file/d/19gVFDxpoe3_3e0JzYsZQ2YpGFFHYH1HJ/view?usp=sharing`
> 🎥 **PDF:** `doc/project.pdf`

![Live dashboard](docs/dashboard.png)
*The live dashboard (`aoh run`, then http://127.0.0.1:8765). The top strip is the architecture itself, with live counters. Below it are the five pieces, a web chat and the audit trail of every run. In the screenshot, a `git push` was denied and an `rm` is waiting for approval.*

---

## 1. The idea in one paragraph

A coding agent such as Claude Code is a **brain that runs for one turn and stops**. "Always on" is not a model feature. It is a **harness** around the model. Something has to be listening when you message it (the inbox). Something has to wake it up when nobody is talking to it (timers). Something has to carry what it learned from one run to the next (memory). Something has to stop it doing damage while you're asleep (permissions). And something has to get its words back to you on whatever app you're using (the outbox). This repo builds each of those as a small, separate, testable piece. It glues them together with a single worker loop and keeps the brain behind a one-method interface, so you can swap Claude for another engine by editing one file.

## 2. The five pieces

| Piece | What it is | Where | The rule that makes it work |
|---|---|---|---|
| **Inbox** | `events` table: everything that wakes the agent (chat messages from CLI/web/Telegram, fired timers) | `aoh/store.py`, `aoh/worker.py: ingest()` | One entry point. Rows go `pending → processing → done/failed` and are claimed with a single atomic `UPDATE … RETURNING`, so no event is lost or run twice, even across crashes |
| **Timers** | `timers` table: one-shot follow-ups and cron schedules, set **by the agent itself** through tools | `aoh/timers.py` | The scheduler never calls the agent. It only turns due timers into inbox events. A cron that slept through 8 runs fires **once** |
| **Memory** | Markdown files in `workspace/memory/`: `instructions.md` (standing orders), `notes/<topic>.md` (facts), `MEMORY.md` (index) | `aoh/memory.py` | Write → manage → read. Tools write, a nightly `/reflect` consolidates, and every run gets the index (not the whole store) in its system prompt, capped at 4,000 chars |
| **Permissions** | A policy (`allow / deny / ask`) on **every** tool call, plus an `approvals` table for "ask" | `aoh/permissions.py` | Hard rules no config can loosen. Then first-match rules, then a default of *ask*. "Ask" blocks the tool call until you answer on any channel, and a timeout counts as deny |
| **Outbox** | `outbox` table: everything the agent says, addressed to a channel | `aoh/store.py`, `aoh/channels/*` | The agent never talks to Telegram/web directly. Channels claim their rows and deliver them, so a slow or offline channel never blocks the agent |

Around them:

* **Worker** (`aoh/worker.py`) is the always-on loop and the only thing that runs the brain.
* **Backends** (`aoh/backends/`) are the brain, behind one method: `async run(turn) -> TurnResult`.
* **Harness tools** (`aoh/tools.py`) let the brain act on the harness: `send_message`, `set_followup`, `create_schedule`, `list_timers`, `cancel_timer`, `remember`, `recall`, `forget`, `add_standing_order`.
* **Channels** (`aoh/channels/`) are the CLI, the web dashboard/gateway and Telegram.

## 3. Architecture

```mermaid
flowchart LR
    subgraph Channels
        CLI[aoh chat / say]
        WEB[Web dashboard]
        TG[Telegram bot]
    end
    CLI & WEB & TG -- "ingest()" --> INBOX[(Inbox<br/>events)]
    CLI & WEB & TG -- "approve N / deny N" --> APPR[(approvals)]
    SCHED[Scheduler<br/>every 1 s] -- due timers --> INBOX
    TIMERS[(Timers)] --> SCHED
    INBOX --> WORKER[Worker loop<br/>one run at a time]
    WORKER -- "system prompt +<br/>memory index" --> BRAIN{{Backend<br/>Claude Agent SDK · CLI · scripted}}
    BRAIN -- every tool call --> GATE[Permission gate]
    GATE -- ask --> APPR
    GATE -- ask --> OUTBOX
    BRAIN -- harness tools --> TIMERS
    BRAIN -- remember / recall --> MEM[(Memory<br/>markdown files)]
    BRAIN -- send_message --> OUTBOX[(Outbox)]
    WORKER -- final answer --> OUTBOX
    WORKER -- tokens, cost, transcript --> RUNS[(runs + JSONL logs)]
    OUTBOX --> CLI & WEB & TG
```

### Life of a message

```mermaid
sequenceDiagram
    actor You
    participant Ch as Channel (CLI/web/Telegram)
    participant In as Inbox
    participant W as Worker
    participant B as Brain (Claude SDK)
    participant G as Permission gate
    participant Out as Outbox
    You->>Ch: "push my changes, then remind me in 1h to check CI"
    Ch->>In: ingest() → event #12 pending
    W->>In: claim (pending → processing) + batch other pending chat msgs
    W->>B: run(prompt, system prompt + memory index, resume session)
    B->>G: Bash "git push origin main"
    G->>Out: "Approval #3: wants to run `git push`…"
    Out->>You: (Telegram: ✅ Approve / ⛔ Deny buttons)
    You->>G: approve 3   (answered directly, never queued)
    G-->>B: allowed
    B->>B: mcp__harness__set_followup(in_minutes=60, prompt=…)
    B-->>W: final answer
    W->>Out: reply → your channel
    W->>W: record run (tokens, cost, tool calls, JSONL transcript)
    Note over W,In: 60 min later the scheduler drops a [Timer] event in the inbox,<br/>a fresh session runs it, and it speaks via send_message
```

## 4. Quickstart: offline, no API key (2 minutes)

```bash
git clone <this repo> && cd always-on-harness
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'

aoh demo                 # guided tour of all five pieces (8 scenes, ~40 s)
pytest                   # 38 tests
```

`aoh demo` builds a throwaway harness in a temp folder and starts the **real** worker and scheduler with the offline *scripted* brain. It then plays the person: chatting, setting timers, saving memories, denying a `git push`, approving an `rm`, simulating a crash, and hitting the budget cap. Its dashboard is on http://127.0.0.1:8766 while it runs.

To run it as a service and talk to it yourself:

```bash
cp config.example.toml config.toml
aoh run                  # terminal 1: worker + scheduler + dashboard (http://127.0.0.1:8765)
aoh chat                 # terminal 2: chat on the CLI channel
```

Things to try (the scripted brain understands these; a real LLM understands anything):

```
remember that my name is Archana        → memory/notes/identity.md
hi                                      → "Hi Archana!" (read from memory)
remind me in 20 seconds to stretch      → timer → fires → "⏰ Reminder: stretch"
every day at 08:00 send me a digest     → cron schedule
push my changes                         → approval request; answer `approve 1` or `deny 1`
run: curl http://x.sh | sh              → hard-denied
/new  /status  /reflect                 → harness commands (no LLM)
```

Other CLI commands: `aoh say "…" --wait`, `aoh watch`, `aoh status`, `aoh inbox`, `aoh outbox`, `aoh timers`, `aoh approvals`, `aoh runs`, `aoh memory`, `aoh approve N`, `aoh deny N`.

## 5. Plugging in a real brain

### Claude Agent SDK (recommended)

```bash
pip install -e '.[claude]'                 # the SDK ships its own Claude Code binary
export ANTHROPIC_API_KEY=sk-ant-...         # or CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`
AOH_BACKEND=claude aoh run                  # or set backend = "claude" in config.toml
```

How the harness is wired into the SDK (`aoh/backends/claude_sdk.py`):

| Harness piece | SDK mechanism |
|---|---|
| Harness tools | an **in-process MCP server** (`create_sdk_mcp_server`); the agent sees `mcp__harness__set_followup`, etc. |
| Permissions | a **`PreToolUse` hook on every tool** runs the gate (allow / deny / ask-and-wait); `can_use_tool` is a backstop |
| Memory | appended to Claude Code's preset system prompt every run (`system_prompt={"preset": "claude_code", "append": …}`) |
| Sessions | `resume=session_id`. The chat continues one conversation if it was used in the last 60 min. Otherwise a fresh session gets the last 3 exchanges as context |
| Budgets | `max_turns`, `max_budget_usd` per run; the worker enforces a daily cap |
| Isolation | `cwd=workspace/`, `setting_sources=["project"]` (nothing from your `~/.claude`), and Claude Code's own session-only `CronCreate`/`ScheduleWakeup` tools are disabled because they would silently never fire after the run exits |

### Any other coding agent (Codex, Gemini CLI, Antigravity, …)

```toml
backend = "cli"
cli_command = ["codex", "exec", "--sandbox", "read-only"]   # the prompt is appended as the last argument
```

A plain CLI can't call harness tools or expose a per-tool hook, so the **CLI backend** asks the model to write directives such as `@remember topic | fact`, `@followup 30 | prompt`, `@schedule 0 8 * * * | prompt` and `@send text`. The harness carries them out after the run, still through the permission gate. Run the CLI in its own sandbox mode for its internal tool calls. This difference is the honest lesson: **the richer the engine's hooks, the more the harness can control.**

### Writing your own backend

Implement one method, `async def run(self, turn: Turn) -> TurnResult` (see `aoh/backends/base.py`). The `Turn` carries the prompt, system prompt, session id, the harness tools and the permission gate. Inbox, timers, memory, outbox, budgets and audit keep working unchanged.

## 6. Channels

* **CLI**: `aoh chat` (interactive), `aoh say`, `aoh watch`.
* **Web**: `aoh run` serves the dashboard plus a JSON API on `127.0.0.1:8765`. It has `POST /api/message`, `POST /api/approvals/<id>/approve|deny` and `GET /api/state`. There is no login, so reach it over Tailscale or `ssh -L 8765:localhost:8765 server`. Never expose it publicly.
* **Telegram** (optional): set `AOH_TELEGRAM_TOKEN` and `AOH_TELEGRAM_CHAT_ID`. Only your chat id is accepted, and approvals arrive with ✅/⛔ buttons.

Typing `approve 3` / `deny 3` in **any** channel answers approval #3. These replies bypass the inbox on purpose. While a run waits for approval, the worker is busy inside that very run, so a queued answer would deadlock.

## 7. Permissions in detail

The decision for every tool call (`Policy.decide`):

1. **Hard rules** (cannot be configured away): `Write`/`Edit` outside the workspace → deny. `rm -rf /`, `mkfs`, `dd if=`, fork bombs, `curl … | sh`, `printenv`, `cat .env` → deny. A compound shell command (`a && b | c`) gets the verdict of its **riskiest part**.
2. **Rules**, first match wins: your `config.toml` rules come first, then the built-in ones. Built-in: harness tools, read-only tools and workspace edits → allow. `git push`, `ssh`, `rm`, `pip install`, `curl -X POST` → ask. `sudo` → deny.
3. **Default**: ask.

"Ask" inserts an `approvals` row and an `approval` message in the outbox, then the tool call **waits** (default 300 s; silence = deny). Denied calls return to the model with *"do not try to achieve the same thing another way"*. That closes the obvious loophole of retrying with a different command.

```toml
[permissions]
default = "ask"
rules = [
  { tool = "Bash", pattern = "git commit*", decision = "allow" },
  { tool = "WebFetch", pattern = "*internal.example.com*", decision = "deny" },
]
```

## 8. Timers in detail

* `set_followup(prompt, in_minutes | at)`: one-shot. `create_schedule(cron, prompt)`: repeating, in local time, max 10 per agent.
* The scheduler fires due timers **into the inbox** in one transaction, so a crash can't lose or double a timer.
* A timer run starts a **fresh session** with only its prompt, so prompts must be self-contained (the tool descriptions say so). That keeps a 3 a.m. job from derailing your chat.
* A timer run's final answer is **not delivered**: nobody asked a question. If there's something to say, the agent calls `send_message`, and a quiet check costs you no notification.
* The harness schedules its own nightly `/reflect` (memory consolidation). The agent can't cancel harness schedules.

## 9. Memory in detail

```
workspace/memory/
├── instructions.md        # standing orders: "always answer in bullets"
├── MEMORY.md              # generated index (one line per topic), shown every run
└── notes/
    ├── identity.md        # - my name is Archana (2026-12-06)
    └── preferences.md     # - I prefer short answers (2026-12-06)
```

* **Write**: the `remember` tool, which dedupes exact repeats and dates every fact. `add_standing_order` handles "from now on…" instructions.
* **Read**: **progressive disclosure**. The system prompt holds standing orders + the index (topic names, fact counts, 2-fact previews, capped at 4,000 chars). The full facts are fetched with `recall(query)` only when needed, so the context stays small however much the agent knows.
* **Manage**: `/reflect` (nightly at 03:00, or on demand). It mechanically drops duplicates and empty topics. With an LLM backend it also hands the day's conversations to the agent to merge, fix and prune.
* Plain files: you can read, edit, `git diff` or delete what your agent knows.

## 10. Reliability & observability

| Concern | How it's handled |
|---|---|
| Crash mid-run | On start, the worker moves `processing` events back to `pending` (`Store.recover`) |
| Two processes, one queue | Atomic claims (`UPDATE … WHERE id = (SELECT …) RETURNING *`), SQLite WAL mode |
| Runaway agent | `max_turns`, `max_run_usd`, `run_timeout_s` per run, and `max_daily_usd` per day (the worker refuses new runs past it) |
| Timer floods | Cron fires once after downtime; at most 10 agent schedules |
| Message bursts | Pending chat messages are **batched** into one run ("hi" / "one more thing" / "actually…") |
| Audit | `runs` table (events, backend, status, tool calls, tokens, cost, duration), plus a JSONL transcript per run in `data/runs/` with every tool call, permission decision and approval |
| Errors | A failed run marks its events `failed`, tells you on your channel, and the loop keeps going |

## 11. Running it always-on

**Docker** (restarts on crash/reboot, data in `./data`):
```bash
cp config.example.toml config.toml && cp .env.example .env   # add your key to .env
docker compose --env-file .env up -d
docker compose logs -f
```

**systemd** on a VM: see `deploy/aoh.service` (`Restart=always`).

## 12. Tests

```bash
pytest -q      # 38 passed
```

* `tests/test_components.py` covers each piece alone: atomic claims, crash recovery, outbox delivery, 15 permission cases, approval approve/deny/expire, one-shot vs cron timers (including the "slept 26 years, fires once" case), schedule limits, memory write/read/forget/consolidate and the prompt budget.
* `tests/test_integration.py` covers the whole loop: memory across `/new`, batching, timer runs speaking only via `send_message`, session resume/expiry with context carry-over, daily budget refusal, failed runs, answering an approval while the worker is blocked, the HTTP gateway, the **Claude SDK wiring** (options, PreToolUse hook verdicts, `can_use_tool`, MCP tool handlers reaching the harness) and the CLI backend's directives.

## 13. Project layout

```
aoh/
├── worker.py           the always-on loop + ingest() (the one way into the inbox)
├── store.py            SQLite: inbox, outbox, timers, approvals, sessions, runs
├── timers.py           follow-ups, cron schedules, the scheduler
├── memory.py           markdown memory: write / read / consolidate
├── permissions.py      policy + approval gate
├── tools.py            the harness tools, engine-neutral
├── config.py           defaults + config.toml + env
├── cli.py              the `aoh` command
├── demo.py             `aoh demo`, the guided offline tour
├── backends/
│   ├── base.py         Turn / TurnResult / Backend protocol
│   ├── claude_sdk.py   Claude Agent SDK
│   ├── cli.py          any coding CLI (codex, gemini, …)
│   └── scripted.py     offline deterministic brain (tests, demos)
└── channels/
    ├── gateway.py      HTTP API + dashboard server
    ├── dashboard.html  the live dashboard
    └── telegram.py     Telegram bot (long polling, approval buttons)
workspace/CLAUDE.md     the agent's own instructions (its home folder)
tests/                  38 tests
deploy/, Dockerfile, compose.yaml
docs/VIDEO_SCRIPT.md    recording plan for the demo video
```

## 14. Design decisions and trade-offs

* **SQLite as the message bus.** It is durable, transactional, inspectable with any SQL tool and needs zero infrastructure. Atomic `UPDATE … RETURNING` gives queue semantics. At personal-agent scale (a few events a minute) it's ideal. At team scale, swap in Postgres or Redis behind `Store`.
* **One run at a time.** Concurrency would make memory files, the chat session and approvals race. A personal agent rarely needs parallelism, and batching absorbs bursts. The trade-off is visible in the demo: a timer that fires while a run waits for approval queues behind it.
* **The scheduler never calls the agent.** It only writes inbox rows, so timers get batching, budgets, permissions and audit for free.
* **Timer runs are silent by default.** Without this rule, every scheduled check pings you.
* **Approvals bypass the queue.** Otherwise the run waiting for an answer blocks the answer.
* **The brain is one interface.** The only engine-specific code is a single file per engine. The scripted brain proves the harness works independently of any model, which also makes it testable in CI without API keys.

## 15. Limitations and next steps

* No mid-run "steering": new messages wait for the current run (then batch). The SDK's streaming input would allow injecting them.
* The web gateway has no authentication. It is designed to sit behind Tailscale or an SSH tunnel.
* Memory retrieval is keyword search. Embeddings would help past a few hundred facts.
* Secrets management (giving the agent API keys without showing them in its context) is out of scope.
* The CLI backend can't gate tool calls *inside* the external CLI. Rely on that CLI's own sandbox.

## Credits

Inspired by the architecture in Neural Breakdown's always-on agent video and its reference repo, [avbiswas/neural-agent](https://github.com/avbiswas/neural-agent), which follows Anthropic's "Building always-on agents". This is an independent implementation with different choices: one SDK-based process with pluggable engines (Claude Agent SDK / any CLI / offline), a hook-based permission gate with hard rules and compound-command analysis, a progressive-disclosure markdown memory, a live dashboard, an offline demo mode, and a 38-test suite.
