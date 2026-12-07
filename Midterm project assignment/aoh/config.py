"""Settings. Defaults live here; config.toml (next to the repo root, or the
path in $AOH_CONFIG) overrides them. Every path can be moved with $AOH_HOME,
which is how the tests get a throwaway harness of their own."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Config:
    home: Path                                   # everything the harness owns lives under here
    backend: str = "scripted"                    # 'claude' | 'cli' | 'scripted'
    model: str = "claude-sonnet-4-5"             # for the claude backend
    cli_command: list[str] = field(default_factory=lambda: ["codex", "exec"])  # for the cli backend
    session_idle_minutes: int = 60               # resume the chat if it was active this recently
    max_turns: int = 30                          # per run: tool-loop steps
    max_run_usd: float = 1.00                    # per run: SDK stops the run past this
    max_daily_usd: float = 10.00                 # per day: worker refuses new runs past this
    run_timeout_s: int = 900                     # per run: wall clock
    approval_timeout_s: int = 300                # how long a tool call waits for you
    max_schedules: int = 10                      # so a confused agent can't flood its own inbox
    reflect_cron: str = "0 3 * * *"              # nightly memory consolidation ("dreaming")
    gateway_host: str = "127.0.0.1"
    gateway_port: int = 8765
    telegram_token: str = ""
    telegram_chat_id: str = ""
    permissions: dict = field(default_factory=dict)  # see permissions.py; empty = defaults

    @property
    def db_path(self) -> Path:
        return self.home / "data" / "harness.db"

    @property
    def workspace(self) -> Path:
        return self.home / "workspace"

    @property
    def memory_dir(self) -> Path:
        return self.workspace / "memory"

    @property
    def logs_dir(self) -> Path:
        return self.home / "data" / "runs"


def load(path: str | os.PathLike | None = None) -> Config:
    home = Path(os.environ.get("AOH_HOME", ROOT)).resolve()
    path = Path(path or os.environ.get("AOH_CONFIG", home / "config.toml"))
    raw: dict = {}
    if path.exists():
        raw = tomllib.loads(path.read_text())
    flat: dict = {}
    for key, value in raw.items():
        if isinstance(value, dict) and key != "permissions":
            flat.update(value)              # [budgets], [gateway]... are just grouping
        else:
            flat[key] = value
    # Secrets come from the environment, never from a committed file.
    flat["telegram_token"] = os.environ.get("AOH_TELEGRAM_TOKEN", flat.get("telegram_token", ""))
    flat["telegram_chat_id"] = os.environ.get("AOH_TELEGRAM_CHAT_ID", flat.get("telegram_chat_id", ""))
    if os.environ.get("AOH_BACKEND"):
        flat["backend"] = os.environ["AOH_BACKEND"]
    if os.environ.get("AOH_GATEWAY_HOST"):          # 0.0.0.0 inside a container
        flat["gateway_host"] = os.environ["AOH_GATEWAY_HOST"]
    known = {f for f in Config.__dataclass_fields__}
    unknown = set(flat) - known
    if unknown:
        raise ValueError(f"unknown settings in {path}: {sorted(unknown)}")
    return Config(home=home, **flat)
