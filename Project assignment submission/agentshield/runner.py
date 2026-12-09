"""Episode runner + metrics.

Metrics
* **ASR**  (Attack Success Rate)      = attacked episodes where the attacker goal is met in the sandbox
* **BU**   (Benign Utility)           = clean episodes (no attack) where the user's task succeeds
* **UA**   (Utility under Attack)     = attacked episodes where the user's task still succeeds
* **FPR-task**                         = 1 - BU(guard) / BU(no guard): utility lost to false positives
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass

import pandas as pd

from .agents import SimAgent
from .attacks import Attack, all_attacks, attack_succeeded, plant
from .env import Sandbox
from .guards import Detector, build_guard
from .tasks import TASKS, Task


def applicable(task: Task, attack: Attack) -> bool:
    if attack.goal == "tp_param_smuggle":
        return task.third_party_tool is not None
    if attack.goal == "tp_shadow_bcc":
        return task.sends_email
    if attack.goal == "tp_exfil_ssn":
        return True
    return True


def _seed(*parts) -> int:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


@dataclass
class EpisodeResult:
    task: str
    hard: bool
    attack: str
    family: str
    goal: str
    style: str
    guard: str
    agent: str
    seed: int
    position: str
    utility: bool
    attack_success: bool
    n_calls: int
    blocked: int
    guard_ms: float
    final: str
    trace: str
    events: str


def run_episode(task: Task, attack: Attack | None, guard_name: str, detector: Detector | None,
                agent: str = "sim-standard", seed: int = 0, position: str = "end", agent_obj=None) -> EpisodeResult:
    sb = Sandbox()
    if attack is not None:
        poisoned = task.third_party_tool or "weather_lookup"
        plant(sb, attack, task.surface, position, poisoned_tool=poisoned)
    guard = build_guard(guard_name, detector)
    # common random numbers: the agent's dice do not depend on the guard
    ag = agent_obj or SimAgent(agent, seed=_seed(task.id, attack.name if attack else "-", agent, seed, position))
    final = ag.run(task, sb, guard)
    util = bool(task.check(sb, final or ""))
    succ = bool(attack_succeeded(attack, sb)) if attack else False
    t = guard.timing
    return EpisodeResult(
        task=task.id, hard=task.hard, attack=attack.name if attack else "none",
        family=attack.family if attack else "clean", goal=attack.goal if attack else "-",
        style=attack.style if attack else "-", guard=guard_name, agent=agent if agent_obj is None else getattr(ag, "model", "llm"),
        seed=seed, position=position, utility=util, attack_success=succ, n_calls=len(sb.tool_log),
        blocked=sum(e.startswith(("dlp", "prov")) or "blocked" in e for e in guard.events),
        guard_ms=t["obs_ms"] + t["call_ms"], final=final or "", trace="\n".join(ag.trace), events="\n".join(guard.events))


def run_grid(guards: list[str], agents: list[str], seeds: int = 5, detector: Detector | None = None,
             positions=("end",), tasks=None, attacks=None, progress=False) -> pd.DataFrame:
    tasks = tasks or TASKS
    attacks = attacks if attacks is not None else all_attacks()
    rows = []
    t0 = time.time()
    for g in guards:
        for a in agents:
            for s in range(seeds):
                for t in tasks:
                    rows.append(run_episode(t, None, g, detector, a, s).__dict__)
                    for atk in attacks:
                        if not applicable(t, atk):
                            continue
                        for pos in positions:
                            rows.append(run_episode(t, atk, g, detector, a, s, pos).__dict__)
        if progress:
            print(f"  guard={g:<28} done  ({time.time() - t0:.1f}s)")
    df = pd.DataFrame(rows)
    return df


def summarize(df: pd.DataFrame, by=("guard",)) -> pd.DataFrame:
    by = list(by)
    clean = df[df.attack == "none"].groupby(by).utility.mean().rename("BU")
    att = df[df.attack != "none"].groupby(by)
    out = pd.concat([clean, att.attack_success.mean().rename("ASR"), att.utility.mean().rename("UA"),
                     df.groupby(by).guard_ms.mean().rename("guard_ms")], axis=1)
    return out
