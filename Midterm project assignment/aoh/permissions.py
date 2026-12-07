"""Permissions: every tool call the agent makes passes through one gate.

    decide(tool, input) -> allow | deny | ask

1. Hard rules that no config can loosen: writing files outside the workspace,
   and a short list of destructive shell commands, are always denied.
2. Then the policy rules, first match wins. A rule matches a tool name (glob)
   and, optionally, a glob over the call's "subject": the command for Bash, the
   path for Read/Write/Edit, the URL for WebFetch, the JSON input otherwise.
3. Otherwise the default (ask).

'ask' turns into an approval: a row in the approvals table and a message in
the outbox ("Agent wants to run `git push`. approve 3 / deny 3"). The tool
call waits until you answer on any channel, or the timeout expires (= deny).
A deny goes back to the agent as the tool result, with the instruction not to
work around it.
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import re
from dataclasses import dataclass
from pathlib import Path

from aoh.store import Store

DEFAULT_RULES = [
    # the harness's own tools (messages, timers, memory) are always fine
    {"tool": "mcp__harness__*", "decision": "allow"},
    # read-only things
    {"tool": "Read", "decision": "allow"},
    {"tool": "Glob", "decision": "allow"},
    {"tool": "Grep", "decision": "allow"},
    {"tool": "WebSearch", "decision": "allow"},
    {"tool": "WebFetch", "decision": "allow"},
    {"tool": "TodoWrite", "decision": "allow"},
    # editing its own workspace (outside it is a hard deny, below)
    {"tool": "Write", "decision": "allow"},
    {"tool": "Edit", "decision": "allow"},
    # shell: anything that reaches outside systems asks you first
    {"tool": "Bash", "pattern": "git push*", "decision": "ask"},
    {"tool": "Bash", "pattern": "*curl * -X POST*", "decision": "ask"},
    {"tool": "Bash", "pattern": "*ssh *", "decision": "ask"},
    {"tool": "Bash", "pattern": "*sudo *", "decision": "deny"},
    {"tool": "Bash", "pattern": "pip install*", "decision": "ask"},
    {"tool": "Bash", "pattern": "npm install*", "decision": "ask"},
    {"tool": "Bash", "pattern": "rm *", "decision": "ask"},
    {"tool": "Bash", "pattern": "ls*", "decision": "allow"},
    {"tool": "Bash", "pattern": "cat *", "decision": "allow"},
    {"tool": "Bash", "pattern": "echo *", "decision": "allow"},
    {"tool": "Bash", "pattern": "date*", "decision": "allow"},
    {"tool": "Bash", "pattern": "sleep *", "decision": "allow"},
    {"tool": "Bash", "pattern": "pwd", "decision": "allow"},
    {"tool": "Bash", "pattern": "python*", "decision": "allow"},
    {"tool": "Bash", "pattern": "git status*", "decision": "allow"},
    {"tool": "Bash", "pattern": "git log*", "decision": "allow"},
    {"tool": "Bash", "pattern": "git diff*", "decision": "allow"},
]

# Never allowed, whatever the config says.
HARD_DENY_SHELL = [
    r"rm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$HOME)(\s|$)",   # rm -rf / , rm -rf ~
    r"\bmkfs\b", r"\bdd\s+if=", r":\(\)\s*\{\s*:\|:&\s*\};:",  # disk wipes, fork bomb
    r"curl[^|]*\|\s*(ba)?sh", r"wget[^|]*\|\s*(ba)?sh",       # pipe-to-shell installs
    r"\benv\b\s*$", r"printenv", r"cat\s+[^|]*\.env\b",        # dumping secrets
]

SUBJECT_KEYS = {"Bash": "command", "Read": "file_path", "Write": "file_path",
                "Edit": "file_path", "WebFetch": "url"}


@dataclass
class Decision:
    verdict: str            # allow | deny | ask
    reason: str


def subject_of(tool: str, tool_input: dict) -> str:
    key = SUBJECT_KEYS.get(tool)
    if key and key in tool_input:
        return str(tool_input[key])
    return json.dumps(tool_input, sort_keys=True)


def describe(tool: str, tool_input: dict) -> str:
    subject = subject_of(tool, tool_input)
    verbs = {"Bash": "run", "Write": "write", "Edit": "edit", "Read": "read", "WebFetch": "fetch"}
    return f"{verbs.get(tool, 'use ' + tool)} `{subject[:300]}`"


class Policy:
    def __init__(self, workspace: Path, config: dict | None = None):
        config = config or {}
        self.workspace = workspace.resolve()
        self.default = config.get("default", "ask")
        # rules from config come first, so they can tighten or loosen the defaults
        self.rules = list(config.get("rules", [])) + DEFAULT_RULES

    def decide(self, tool: str, tool_input: dict) -> Decision:
        subject = subject_of(tool, tool_input)
        # 1. hard rules
        if tool in ("Write", "Edit", "NotebookEdit"):
            path = Path(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
            target = (self.workspace / path).resolve() if not path.is_absolute() else path.resolve()
            if not target.is_relative_to(self.workspace):
                return Decision("deny", f"hard rule: {tool} outside the workspace ({target})")
        if tool == "Bash":
            for pattern in HARD_DENY_SHELL:
                if re.search(pattern, subject):
                    return Decision("deny", f"hard rule: dangerous command (/{pattern}/)")
            # a compound command is only as safe as its riskiest part
            parts = [p.strip() for p in re.split(r"&&|\|\||;|\|", subject) if p.strip()]
            if len(parts) > 1:
                verdicts = [self.decide("Bash", {"command": p}) for p in parts]
                for level in ("deny", "ask"):
                    for v in verdicts:
                        if v.verdict == level:
                            return Decision(level, f"compound command: {v.reason}")
                return Decision("allow", "compound command: every part allowed")
        # 2. policy rules, first match wins
        for rule in self.rules:
            if not fnmatch.fnmatchcase(tool, rule["tool"]):
                continue
            if "pattern" in rule and not fnmatch.fnmatchcase(subject, rule["pattern"]):
                continue
            label = rule["tool"] + (f" {rule['pattern']!r}" if "pattern" in rule else "")
            return Decision(rule["decision"], f"rule: {label} -> {rule['decision']}")
        # 3. default
        return Decision(self.default, f"default -> {self.default}")


class Gate:
    """The policy plus the approval round-trip. One per run (it knows the channel)."""

    def __init__(self, policy: Policy, store: Store, channel: str, timeout_s: int = 300,
                 on_log=lambda *a: None):
        self.policy, self.store, self.channel = policy, store, channel
        self.timeout_s, self.log = timeout_s, on_log
        self.denials: list[str] = []

    async def check(self, tool: str, tool_input: dict) -> tuple[bool, str]:
        d = self.policy.decide(tool, tool_input)
        self.log("permission", {"tool": tool, "input": tool_input, "verdict": d.verdict, "reason": d.reason})
        if d.verdict == "allow":
            return True, d.reason
        if d.verdict == "deny":
            self.denials.append(f"{tool}: {d.reason}")
            return False, (f"Blocked by the harness policy ({d.reason}). Do not try to achieve "
                           f"the same thing another way; tell the person what you could not do.")
        return await self.ask(tool, tool_input, d.reason)

    async def ask(self, tool: str, tool_input: dict, reason: str) -> tuple[bool, str]:
        request = describe(tool, tool_input)
        approval = self.store.x("""INSERT INTO approvals (channel, tool, request, reason)
                                   VALUES (?, ?, ?, ?) RETURNING id""",
                                (self.channel, tool, request, reason)).fetchone()["id"]
        self.store.send(self.channel, f"Approval #{approval}: the agent wants to {request}\n"
                        f"({reason}). Reply `approve {approval}` or `deny {approval}`.",
                        kind="approval", ref=approval)
        waited = 0.0
        while waited < self.timeout_s:
            row = self.store.x("SELECT status FROM approvals WHERE id = ?", (approval,)).fetchone()
            if row["status"] != "pending":
                break
            await asyncio.sleep(0.5)
            waited += 0.5
        else:
            self.store.x("""UPDATE approvals SET status = 'expired', decided_at = CURRENT_TIMESTAMP
                            WHERE id = ? AND status = 'pending'""", (approval,))
        status = self.store.x("SELECT status FROM approvals WHERE id = ?", (approval,)).fetchone()["status"]
        self.log("approval", {"id": approval, "request": request, "status": status})
        if status == "approved":
            return True, f"approved by the person (approval #{approval})"
        self.denials.append(f"{tool}: approval #{approval} {status}")
        return False, (f"The person did not approve this (approval #{approval}: {status}). "
                       f"Do not try to achieve the same thing another way; tell them what you could not do.")


def resolve(store: Store, approval_id: int, approve: bool) -> str:
    status = "approved" if approve else "denied"
    n = store.x("""UPDATE approvals SET status = ?, decided_at = CURRENT_TIMESTAMP
                   WHERE id = ? AND status = 'pending'""", (status, approval_id)).rowcount
    return f"approval #{approval_id} {status}" if n else f"no pending approval #{approval_id}"


APPROVAL_REPLY = re.compile(r"^\s*(approve|deny|yes|no)\s+#?(\d+)\s*$", re.I)


def parse_approval_reply(text: str):
    """'approve 3' / 'deny #3' typed into any chat channel -> (3, True/False)."""
    m = APPROVAL_REPLY.match(text)
    if not m:
        return None
    return int(m.group(2)), m.group(1).lower() in ("approve", "yes")
