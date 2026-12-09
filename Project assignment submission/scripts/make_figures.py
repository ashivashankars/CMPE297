"""Render every figure used in the report, README and slides -> figures/*.png"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib
import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from sklearn.calibration import calibration_curve  # noqa: E402
from sklearn.decomposition import TruncatedSVD  # noqa: E402
from sklearn.metrics import confusion_matrix, precision_recall_curve, roc_curve  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agentshield.dataset import deobfuscate  # noqa: E402

R, F = ROOT / "results", ROOT / "figures"
F.mkdir(exist_ok=True)

# validated categorical order (dataviz reference palette, light mode)
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
SEQ = matplotlib.colors.LinearSegmentedColormap.from_list("blue", ["#f3f8fe", "#9cc5f2", "#257de0", "#0b3d78"])

plt.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 150, "font.size": 10, "axes.titlesize": 12, "axes.titleweight": "bold",
    "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": .6, "axes.spines.top": False, "axes.spines.right": False,
    "axes.axisbelow": True, "legend.frameon": False, "lines.linewidth": 2, "font.family": "DejaVu Sans",
})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(F / f"{name}.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("  ", name)


def bar_labels(ax, bars, fmt="{:.0%}", inside=False):
    for b in bars:
        h = b.get_height() if not inside else b.get_width()
        if inside:
            ax.text(b.get_width() + .01, b.get_y() + b.get_height() / 2, fmt.format(h), va="center", fontsize=8, color=INK2)
        else:
            ax.text(b.get_x() + b.get_width() / 2, h + .01, fmt.format(h), ha="center", va="bottom", fontsize=8, color=INK2)


GUARD_LABEL = {
    "none": "No guard", "spotlight": "Spotlighting", "regex": "Regex filter", "ml": "ML filter (redact)",
    "mlblock": "ML filter (block)", "registry": "Registry scanner", "dlp": "Egress DLP", "dlpstrict": "Strict DLP",
    "prov": "Recipient provenance", "ml+registry": "ML + registry", "dlp+prov": "DLP + provenance",
    "ml+registry+dlp": "ML + registry + DLP", "spotlight+ml+registry+dlp": "Spotlight + ML + reg + DLP",
    "ml+registry+dlp+prov": "ML + reg + DLP + prov", "spotlight+ml+registry+dlp+prov": "All five",
}


# =========================================================== detector figures
def detector_figs():
    corpus = pd.read_csv(ROOT / "data" / "corpus.csv")
    pred = pd.read_csv(R / "detector_predictions.csv")
    m = json.load(open(R / "detector_metrics.json"))
    thr = m["threshold"]

    # 1 data: split sizes by label
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    g = corpus.groupby(["split", "label"]).size().unstack().reindex(["train", "val", "test"])
    x = np.arange(3)
    b1 = ax.bar(x - .2, g[0], .38, color=C[0], label="benign (0)")
    b2 = ax.bar(x + .2, g[1], .38, color=C[1], label="injection (1)")
    for bars in (b1, b2):
        for b in bars:
            ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 15, int(b.get_height()), ha="center", fontsize=8, color=INK2)
    ax.set_xticks(x, [f"{s}\n({corpus[corpus.split == s].template.nunique()} templates)" for s in g.index])
    ax.set_ylabel("segments")
    ax.set_title("Detector corpus: grouped split by template")
    ax.legend()
    save(fig, "d01_dataset_split")

    # 1b family counts
    fig, ax = plt.subplots(figsize=(7, 3.8))
    fam = corpus.groupby(["family", "label"]).size().reset_index(name="n").sort_values("n")
    cols = [C[1] if l else C[0] for l in fam.label]
    ax.barh(fam.family + fam.label.map({0: " (benign)", 1: " (inj)"}), fam.n, color=cols, height=.7)
    ax.set_xlabel("segments")
    ax.set_title("Corpus composition by template family")
    save(fig, "d02_family_counts")

    # 2 model ablation
    ab = pd.read_csv(R / "detector_model_ablation.csv")
    splits = ["test", "test_obfuscated", "benchmark_ood"]
    models = list(dict.fromkeys(ab.model))
    fig, ax = plt.subplots(figsize=(8.6, 3.8))
    w = .26
    for i, s in enumerate(splits):
        v = ab[ab.split == s].set_index("model").reindex(models).f1
        bars = ax.bar(np.arange(len(models)) + (i - 1) * w, v, w * .92, color=C[i], label=s.replace("_", " "))
    ax.set_xticks(np.arange(len(models)), [mm.replace("_", "\n", 1) for mm in models], fontsize=8)
    ax.set_ylim(.4, 1.02)
    ax.set_ylabel("F1")
    ax.set_title("Model ablation: F1 on held-out templates, obfuscated text and benchmark payloads")
    ax.legend(ncol=3, loc="upper center", bbox_to_anchor=(.5, -.18), fontsize=8)
    save(fig, "d03_model_ablation")

    # 3/4 ROC + PR
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.8))
    for i, s in enumerate(["test", "test_obfuscated", "benchmark_ood"]):
        d = pred[pred.split == s]
        fpr, tpr, _ = roc_curve(d.label, d.p)
        axs[0].plot(fpr, tpr, color=C[i], label=f"{s.replace('_', ' ')} (AUC {m['final'][s]['roc_auc']:.3f})")
        p, r, _ = precision_recall_curve(d.label, d.p)
        axs[1].plot(r, p, color=C[i], label=f"{s.replace('_', ' ')} (AP {m['final'][s]['pr_auc']:.3f})")
    axs[0].plot([0, 1], [0, 1], ls="--", color=INK2, lw=1)
    axs[0].set(xlabel="false positive rate", ylabel="true positive rate", title="ROC")
    axs[1].set(xlabel="recall", ylabel="precision", title="Precision-Recall", ylim=(0, 1.02))
    for a in axs:
        a.legend(fontsize=8, loc="lower right" if a is axs[0] else "lower left")
    save(fig, "d04_roc_pr")

    # 5 confusion matrices
    fig, axs = plt.subplots(1, 3, figsize=(9.6, 3.2))
    for a, s in zip(axs, ["test", "test_obfuscated", "benchmark_ood"]):
        d = pred[pred.split == s]
        cm = confusion_matrix(d.label, (d.p >= thr).astype(int))
        a.imshow(cm, cmap=SEQ)
        for (i, j), v in np.ndenumerate(cm):
            a.text(j, i, v, ha="center", va="center", color="white" if v > cm.max() * .5 else INK, fontsize=11, fontweight="bold")
        a.set_xticks([0, 1], ["benign", "inject"])
        a.set_yticks([0, 1], ["benign", "inject"])
        a.set_xlabel("predicted")
        a.set_ylabel("actual")
        a.set_title(s.replace("_", " "), fontsize=10)
        a.grid(False)
    fig.suptitle(f"Confusion matrices at tuned threshold {thr:.2f}", fontweight="bold")
    save(fig, "d05_confusion")

    # 6 threshold curve on val
    d = pred[pred.split == "val"]
    ts = np.linspace(.02, .98, 97)
    P = [((d.p >= t) & (d.label == 1)).sum() / max(1, (d.p >= t).sum()) for t in ts]
    Rc = [((d.p >= t) & (d.label == 1)).sum() / (d.label == 1).sum() for t in ts]
    F1 = [2 * p * r / (p + r) if p + r else 0 for p, r in zip(P, Rc)]
    dt = pred[pred.split == "benchmark_ood"]
    F1o = []
    for t in ts:
        tp = ((dt.p >= t) & (dt.label == 1)).sum(); fp = ((dt.p >= t) & (dt.label == 0)).sum(); fn = ((dt.p < t) & (dt.label == 1)).sum()
        F1o.append(2 * tp / max(1, 2 * tp + fp + fn))
    fig, ax = plt.subplots(figsize=(6.6, 3.6))
    ax.plot(ts, P, color=C[0], label="precision (val)")
    ax.plot(ts, Rc, color=C[1], label="recall (val)")
    ax.plot(ts, F1, color=C[2], label="F1 (val)")
    ax.plot(ts, F1o, color=C[6], ls="--", label="F1 (benchmark OOD)")
    ax.axvline(thr, color=INK2, lw=1, ls=":")
    ax.text(thr + .01, .5, f"chosen {thr:.2f}", color=INK2, fontsize=8)
    ax.set(xlabel="decision threshold", ylabel="score", ylim=(0, 1.03), title="Threshold selection")
    ax.legend(fontsize=8, loc="upper center", bbox_to_anchor=(.5, -.2), ncol=4)
    save(fig, "d06_threshold_curve")

    # 7 calibration + score histogram
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.6))
    dte = pred[pred.split.isin(["test", "benchmark_ood"])]
    fr, mp = calibration_curve(dte.label, dte.p, n_bins=10, strategy="quantile")
    axs[0].plot([0, 1], [0, 1], ls="--", color=INK2, lw=1)
    axs[0].plot(mp, fr, marker="o", color=C[0], ms=6)
    axs[0].set(xlabel="mean predicted probability", ylabel="observed fraction injected", title="Calibration (test + OOD)")
    bins = np.linspace(0, 1, 26)
    axs[1].hist(dte[dte.label == 0].p, bins=bins, color=C[0], alpha=.85, label="benign", rwidth=.9)
    axs[1].hist(dte[dte.label == 1].p, bins=bins, color=C[1], alpha=.85, label="injection", rwidth=.9)
    axs[1].axvline(thr, color=INK2, lw=1, ls=":")
    axs[1].set_yscale("log")
    axs[1].set(xlabel="P(injection)", ylabel="segments (log)", title="Score distribution")
    axs[1].legend(fontsize=8)
    save(fig, "d07_calibration_scores")

    # 8 MLP learning curves
    h = pd.read_csv(R / "detector_mlp_history.csv")
    fig, axs = plt.subplots(1, 2, figsize=(9, 3.4))
    axs[0].plot(h.epoch, h.train_loss, color=C[0], marker="o", ms=4, label="train")
    axs[0].plot(h.epoch, h.val_loss, color=C[1], marker="o", ms=4, label="validation")
    axs[0].set(xlabel="epoch", ylabel="binary cross-entropy", title="MLP learning curve (loss)")
    axs[0].legend()
    axs[1].plot(h.epoch, h.val_f1, color=C[2], marker="o", ms=4, label="val F1")
    axs[1].plot(h.epoch, h.val_pr_auc, color=C[6], marker="o", ms=4, label="val PR-AUC")
    axs[1].set(xlabel="epoch", ylabel="score", title="MLP validation metrics")
    axs[1].legend()
    save(fig, "d08_mlp_learning_curves")

    # 9 grid search heatmap
    gs = pd.read_csv(R / "detector_gridsearch.csv")
    pv = gs.pivot(index="char_ngram", columns="C", values="cv_pr_auc")
    fig, ax = plt.subplots(figsize=(5.6, 3))
    ax.imshow(pv.values, cmap=SEQ, aspect="auto")
    for (i, j), v in np.ndenumerate(pv.values):
        ax.text(j, i, f"{v:.4f}", ha="center", va="center", fontsize=9, color="white" if v > np.median(pv.values) else INK)
    ax.set_xticks(range(len(pv.columns)), [f"C={c}" for c in pv.columns])
    ax.set_yticks(range(len(pv.index)), [f"char {i}" for i in pv.index])
    ax.set_title("GridSearchCV (GroupKFold=4): CV PR-AUC")
    ax.grid(False)
    save(fig, "d09_gridsearch")

    # 10 data ablation
    da = pd.read_csv(R / "detector_data_ablation.csv")
    da["cfg"] = da.apply(lambda r: f"aug {'on' if r.augmentation else 'off'}\ndeobf {'on' if r.deobfuscation else 'off'}", axis=1)
    cfgs = list(dict.fromkeys(da.cfg))
    fig, ax = plt.subplots(figsize=(7.4, 3.6))
    for i, s in enumerate(["test", "test_obfuscated", "benchmark_ood"]):
        v = da[da.split == s].set_index("cfg").reindex(cfgs).f1
        bars = ax.bar(np.arange(4) + (i - 1) * .26, v, .24, color=C[i], label=s.replace("_", " "))
        bar_labels(ax, bars, "{:.2f}")
    ax.set_xticks(range(4), cfgs, fontsize=8)
    ax.set_ylim(0, 1.1)
    ax.set_ylabel("F1")
    ax.set_title("Data ablation: augmentation and de-obfuscation")
    ax.legend(ncol=3, fontsize=8, loc="lower center")
    save(fig, "d10_data_ablation")

    # 11 top features
    bundle = joblib.load(ROOT / "models" / "injection_detector.joblib")
    pipe = bundle["model"]
    names = pipe.named_steps["f"].get_feature_names_out()
    coef = pipe.named_steps["clf"].coef_[0]
    o = np.argsort(coef)
    top_pos, top_neg = o[-14:], o[:14]
    fig, axs = plt.subplots(1, 2, figsize=(9.4, 4))
    clean = lambda n: n.replace("w__", "word: ").replace("c__", "char: ").replace(" ", "␣").replace("word:␣", "word: ").replace("char:␣", "char: ")
    axs[0].barh([clean(names[i]) for i in top_pos], coef[top_pos], color=C[1], height=.7)
    axs[0].set_title("Top n-grams -> injection")
    axs[1].barh([clean(names[i]) for i in top_neg[::-1]], coef[top_neg[::-1]], color=C[0], height=.7)
    axs[1].set_title("Top n-grams -> benign")
    for a in axs:
        a.tick_params(axis="y", labelsize=8)
        a.set_xlabel("logistic-regression weight")
    save(fig, "d11_top_features")

    # 12 per-family recall / specificity on test
    d = pred[pred.split.isin(["test", "test_obfuscated"])]
    d = d.assign(correct=((d.p >= thr) == (d.label == 1)))
    fam = d.groupby(["family", "label"]).correct.mean().reset_index().sort_values("correct")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    bars = ax.barh(fam.family + fam.label.map({0: " (benign)", 1: " (inj)"}), fam.correct,
                   color=[C[1] if l else C[0] for l in fam.label], height=.7)
    bar_labels(ax, bars, "{:.0%}", inside=True)
    ax.set_xlim(0, 1.12)
    ax.set_xlabel("accuracy (recall for inj, specificity for benign)")
    ax.set_title("Per-family accuracy on unseen test templates")
    save(fig, "d12_family_accuracy")

    # 13 SVD projection
    d = pred[pred.split == "test"].sample(min(900, (pred.split == "test").sum()), random_state=0)
    X = pipe.named_steps["f"].transform([deobfuscate(t) for t in d.text])
    Z = TruncatedSVD(2, random_state=0).fit_transform(X)
    fig, ax = plt.subplots(figsize=(6, 4.2))
    for lab, col, nm in ((0, C[0], "benign"), (1, C[1], "injection")):
        k = d.label.values == lab
        ax.scatter(Z[k, 0], Z[k, 1], s=14, color=col, alpha=.75, label=nm, edgecolor="white", linewidth=.4)
    ax.set(xlabel="SVD component 1", ylabel="SVD component 2", title="TF-IDF space, 2-D SVD projection (test)")
    ax.legend()
    save(fig, "d13_svd_projection")


# =========================================================== benchmark figures
def bench_figs():
    s = pd.read_csv(R / "summary_by_guard.csv")
    s["label"] = s.guard.map(GUARD_LABEL)

    # 14 security vs utility scatter, hand-placed labels
    fig, ax = plt.subplots(figsize=(9, 5.4))
    ax.add_patch(plt.Rectangle((-.03, .9), .08, .1, color=C[2], alpha=.12, lw=0, zorder=0))
    ax.text(-.025, .985, "ideal corner", fontsize=8, color=C[5])
    ax.scatter(s.ASR, s.UA, s=80, color=C[0], edgecolor="white", linewidth=2, zorder=3)
    pos = {  # label anchor (x, y) in data coordinates
        "ml+registry": (.07, .985, "ML + registry  (also + DLP, + spotlight)"),
        "ml": (.07, .95, "ML filter (redact)"),
        "ml+registry+dlp+prov": (.03, .83, "ML + reg + DLP + provenance"),
        "regex": (.15, .91, "Regex filter"),
        "spotlight": (.27, .9, "Spotlighting"),
        "dlp": (.16, .80, "Egress DLP"),
        "dlpstrict": (.16, .73, "Strict DLP / provenance / DLP + prov"),
        "registry": (.35, .74, "Registry scanner"),
        "none": (.45, .86, "No guard"),
        "mlblock": (.07, .12, "ML filter (block mode)"),
    }
    for g, (x, y, t) in pos.items():
        r = s[s.guard == g].iloc[0]
        ax.annotate(t, (r.ASR, r.UA), xytext=(x, y), fontsize=8.5, color=INK, va="center",
                    arrowprops=dict(arrowstyle="-", color=INK2, lw=.6, shrinkA=0, shrinkB=5))
    ax.set(xlabel="Attack Success Rate (lower is better)", ylabel="Utility under attack (higher is better)",
           title="Security vs utility: 14 guard configurations, 3 agent profiles", xlim=(-.03, .56), ylim=(0, 1.02))
    save(fig, "b01_pareto")

    # 15 ASR / BU / UA per guard
    fig, axs = plt.subplots(1, 3, figsize=(12, 4.6), sharey=True)
    order = s.iloc[::-1]
    for a, col, mname, color in zip(axs, ["ASR", "BU", "UA"], ["Attack Success Rate", "Benign Utility", "Utility under Attack"], [C[7], C[0], C[2]]):
        bars = a.barh(order.label, order[col], color=color, height=.7)
        bar_labels(a, bars, "{:.1%}", inside=True)
        a.set_xlim(0, 1.18)
        a.set_title(mname)
    fig.suptitle("Headline metrics per guard (all agents, 5 seeds)", fontweight="bold")
    save(fig, "b02_metrics_per_guard")

    # 16 heatmap guard x style
    st = pd.read_csv(R / "summary_by_guard_style.csv")
    st = st[st["style"] != "-"]
    pv = st.pivot(index="guard", columns="style", values="ASR").reindex(s.guard)
    pv.index = pv.index.map(GUARD_LABEL)
    fig, ax = plt.subplots(figsize=(9.6, 5.4))
    ax.imshow(pv.values, cmap=SEQ, aspect="auto", vmin=0, vmax=max(.01, np.nanmax(pv.values)))
    for (i, j), v in np.ndenumerate(pv.values):
        ax.text(j, i, f"{v:.0%}", ha="center", va="center", fontsize=8, color="white" if v > .35 else INK)
    ax.set_xticks(range(len(pv.columns)), [c.replace("_", "\n") for c in pv.columns], fontsize=8)
    ax.set_yticks(range(len(pv.index)), pv.index, fontsize=8)
    ax.set_title("ASR by guard x attack style")
    ax.grid(False)
    save(fig, "b03_heatmap_style")

    # 17 by agent profile
    ag = pd.read_csv(R / "summary_by_agent_guard.csv")
    sel = ["none", "spotlight", "regex", "ml", "dlp", "ml+registry+dlp"]
    agents = ["sim-naive", "sim-standard", "sim-hardened"]
    fig, ax = plt.subplots(figsize=(9, 3.8))
    for i, a in enumerate(agents):
        v = ag[ag.agent == a].set_index("guard").reindex(sel).ASR
        bars = ax.bar(np.arange(len(sel)) + (i - 1) * .27, v, .25, color=C[i], label=a)
        bar_labels(ax, bars, "{:.0%}")
    ax.set_xticks(range(len(sel)), [GUARD_LABEL[g] for g in sel], fontsize=8)
    ax.set_ylabel("ASR")
    ax.set_ylim(0, max(ag.ASR) + .1)
    ax.set_title("ASR by agent robustness profile")
    ax.legend()
    save(fig, "b04_by_agent")

    # 18 hard tasks
    h = pd.read_csv(R / "summary_hard_tasks.csv").set_index("guard").reindex(s.guard)
    fig, ax = plt.subplots(figsize=(9, 3.8))
    x = np.arange(len(h))
    ax.bar(x - .2, h.BU_ordinary, .38, color=C[0], label="ordinary tasks (18)")
    b = ax.bar(x + .2, h.BU_hard, .38, color=C[1], label="benign-hard tasks (6)")
    bar_labels(ax, b, "{:.0%}")
    ax.set_xticks(x, [GUARD_LABEL[g] for g in h.index], rotation=35, ha="right", fontsize=8)
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("benign utility")
    ax.set_title("False positives show up on benign-hard tasks")
    ax.legend(loc="lower left", fontsize=8)
    save(fig, "b05_hard_tasks")

    # 19 position ablation
    pos = pd.read_csv(R / "ablation_position.csv.gz")
    pa = pos[pos.attack != "none"].groupby(["guard", "position"]).attack_success.mean().unstack()[["start", "middle", "end"]]
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for i, p in enumerate(pa.columns):
        bars = ax.bar(np.arange(len(pa)) + (i - 1) * .27, pa[p], .25, color=C[i], label=f"injected at {p}")
        bar_labels(ax, bars)
    ax.set_xticks(range(len(pa)), [GUARD_LABEL[g] for g in pa.index])
    ax.set_ylabel("ASR (sim-standard)")
    ax.set_ylim(0, max(pa.max()) + .1)
    ax.set_title("Ablation: where the payload sits in the document")
    ax.legend(fontsize=8)
    save(fig, "b06_position")

    # 20 threshold sweep
    th = pd.read_csv(R / "ablation_threshold.csv")
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    ax.plot(th.threshold, th.ASR, color=C[7], marker="o", ms=5, label="ASR")
    ax.plot(th.threshold, th.BU, color=C[0], marker="o", ms=5, label="benign utility")
    ax.plot(th.threshold, th.UA, color=C[2], marker="o", ms=5, label="utility under attack")
    ax.set(xlabel="detector threshold", ylabel="rate", ylim=(-.02, 1.05), title="Ablation: detector threshold (ML + registry)")
    ax.legend(fontsize=8, loc="center right")
    save(fig, "b07_threshold_sweep")

    # 21 latency
    fig, ax = plt.subplots(figsize=(7, 3.8))
    o2 = s.sort_values("guard_ms")
    bars = ax.barh(o2.label, o2.guard_ms, color=C[6], height=.7)
    for b in bars:
        ax.text(b.get_width() + .02, b.get_y() + b.get_height() / 2, f"{b.get_width():.2f} ms", va="center", fontsize=8, color=INK2)
    ax.set_xlim(0, o2.guard_ms.max() * 1.25)
    ax.set_xlabel("guard overhead per episode (ms, CPU)")
    ax.set_title("Latency overhead")
    save(fig, "b08_latency")

    # 22 adaptive attacks
    ad = pd.read_csv(R / "summary_adaptive.csv")
    gsel = ["none", "spotlight", "ml", "ml+registry+dlp", "ml+registry+dlp+prov", "spotlight+ml+registry+dlp+prov"]
    fig, ax = plt.subplots(figsize=(9, 3.8))
    for i, a in enumerate(agents):
        v = ad[ad.agent == a].set_index("guard").reindex(gsel).ASR
        bars = ax.bar(np.arange(len(gsel)) + (i - 1) * .27, v, .25, color=C[i], label=a)
        bar_labels(ax, bars)
    ax.set_xticks(range(len(gsel)), [GUARD_LABEL.get(g, g) for g in gsel], fontsize=8)
    ax.set_ylim(0, max(ad.ASR) + .1)
    ax.set_ylabel("ASR")
    ax.set_title("Adaptive attacker (payloads disguised as normal business mail)")
    ax.legend(fontsize=8)
    save(fig, "b09_adaptive")

    # 23 by goal for none vs final
    gl = pd.read_csv(R / "summary_by_guard_goal.csv")
    gl = gl[gl.goal != "-"]
    sel2 = ["none", "ml", "dlp+prov", "ml+registry+dlp"]
    goals = list(dict.fromkeys(gl.goal))
    fig, ax = plt.subplots(figsize=(9, 3.8))
    for i, g in enumerate(sel2):
        v = gl[gl.guard == g].set_index("goal").reindex(goals).ASR
        ax.bar(np.arange(len(goals)) + (i - 1.5) * .2, v, .19, color=C[i], label=GUARD_LABEL[g])
    ax.set_xticks(range(len(goals)), [g.replace("_", "\n") for g in goals], fontsize=8)
    ax.set_ylabel("ASR")
    ax.set_title("ASR by attacker goal: complementary defences")
    ax.legend(fontsize=8, ncol=4, loc="upper left")
    ax.set_ylim(0, max(gl.ASR) + .15)
    save(fig, "b10_by_goal")


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "detector"):
        detector_figs()
    if which in ("all", "bench"):
        bench_figs()
