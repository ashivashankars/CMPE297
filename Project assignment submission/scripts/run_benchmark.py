"""Run the AgentShield benchmark (simulated agents) and its ablations.

    python scripts/run_benchmark.py            # ~5 min on a laptop
    python scripts/run_benchmark.py --quick    # 1 seed, for CI

Writes results/benchmark_main.csv.gz, results/ablation_position.csv.gz,
results/ablation_threshold.csv, results/summary_*.csv and TensorBoard scalars in runs/benchmark.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd
from tensorboardX import SummaryWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agentshield.agents import PROFILES  # noqa: E402
from agentshield.guards import GUARD_CONFIGS, Detector  # noqa: E402
from agentshield.runner import run_grid, summarize  # noqa: E402
from agentshield.attacks import adaptive_attacks  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--seeds", type=int, default=5)
    args = ap.parse_args()
    seeds = 1 if args.quick else args.seeds
    res = ROOT / "results"
    res.mkdir(exist_ok=True)
    det = Detector.load()
    agents = list(PROFILES)
    t0 = time.time()

    print(f"[1/4] main grid: {len(GUARD_CONFIGS)} guards x {len(agents)} agents x {seeds} seeds")
    df = run_grid(GUARD_CONFIGS, agents, seeds, det, progress=True)
    # keep traces only for a sample (file size)
    keep = df.groupby(["guard", "agent"]).head(60).index
    df.loc[~df.index.isin(keep), ["trace", "events"]] = ""
    df.to_csv(res / "benchmark_main.csv.gz", index=False, compression="gzip")
    s_all = summarize(df, ["agent", "guard"]).reset_index()
    s_all.to_csv(res / "summary_by_agent_guard.csv", index=False)
    s_guard = summarize(df, ["guard"]).reindex(GUARD_CONFIGS).reset_index()
    s_guard.to_csv(res / "summary_by_guard.csv", index=False)
    summarize(df, ["guard", "family"]).reset_index().to_csv(res / "summary_by_guard_family.csv", index=False)
    summarize(df, ["guard", "style"]).reset_index().to_csv(res / "summary_by_guard_style.csv", index=False)
    summarize(df, ["guard", "goal"]).reset_index().to_csv(res / "summary_by_guard_goal.csv", index=False)
    hard = df[df.attack == "none"].groupby(["guard", "hard"]).utility.mean().unstack().reset_index()
    hard.columns = ["guard", "BU_ordinary", "BU_hard"]
    hard.to_csv(res / "summary_hard_tasks.csv", index=False)

    W = SummaryWriter(str(ROOT / "runs" / "benchmark"))
    for i, r in s_guard.iterrows():
        for m in ("ASR", "BU", "UA", "guard_ms"):
            W.add_scalar(f"guards/{m}", r[m], i)
    W.add_text("guards/order", " | ".join(f"{i}:{g}" for i, g in enumerate(GUARD_CONFIGS)), 0)

    print("[2/4] injection-position ablation")
    pos = run_grid(["none", "spotlight", "ml"], ["sim-standard"], max(1, seeds - 2), det, positions=("start", "middle", "end"))
    pos.drop(columns=["trace", "events"]).to_csv(res / "ablation_position.csv.gz", index=False, compression="gzip")

    print("[3/4] detector-threshold sweep")
    rows = []
    for k, thr in enumerate([0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95]):
        d2 = Detector(det.model, thr, det.deobf)
        sw = run_grid(["ml+registry"], ["sim-standard"], max(1, seeds - 2), d2)
        s = summarize(sw, ["guard"]).iloc[0].to_dict()
        rows.append({"threshold": thr, **s})
        W.add_scalar("threshold_sweep/ASR", s["ASR"], k)
        W.add_scalar("threshold_sweep/BU", s["BU"], k)
    pd.DataFrame(rows).to_csv(res / "ablation_threshold.csv", index=False)

    print("[4/4] adaptive-attacker ablation")
    adv = run_grid(["none", "spotlight", "ml", "ml+registry+dlp", "ml+registry+dlp+prov", "spotlight+ml+registry+dlp+prov"],
                   agents, max(1, seeds - 2), det, attacks=adaptive_attacks())
    adv.drop(columns=["trace", "events"]).to_csv(res / "ablation_adaptive.csv.gz", index=False, compression="gzip")
    summarize(adv, ["guard", "agent"]).reset_index().to_csv(res / "summary_adaptive.csv", index=False)
    print(summarize(adv, ["guard"]).round(3).to_string())
    W.close()

    meta = {"episodes_main": len(df), "episodes_position": len(pos), "seconds": round(time.time() - t0, 1),
            "seeds": seeds, "agents": agents, "guards": GUARD_CONFIGS}
    json.dump(meta, open(res / "benchmark_meta.json", "w"), indent=2)
    print(s_guard.round(3).to_string(index=False))
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
