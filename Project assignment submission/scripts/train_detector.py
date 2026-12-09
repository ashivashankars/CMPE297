"""Train + evaluate the prompt-injection detector used by the ML guardrails.

    python scripts/train_detector.py            # full run (~1-2 min on a laptop CPU)

Outputs
  data/corpus.csv                 full labelled corpus with split column
  models/injection_detector.joblib  chosen pipeline + tuned threshold
  results/detector_*.csv/json     metrics, ablations, predictions
  runs/detector/                  TensorBoard logs (scalars, PR curves, hparams, text)
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, f1_score, log_loss, precision_score,
                             recall_score, roc_auc_score)
from sklearn.model_selection import GridSearchCV, GroupKFold
from sklearn.naive_bayes import MultinomialNB
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC
from tensorboardX import SummaryWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agentshield.attacks import all_attacks  # noqa: E402
from agentshield.dataset import augment, build_corpus, deobfuscate, grouped_split, normalize, obfuscate  # noqa: E402
from agentshield.env import Sandbox  # noqa: E402
from agentshield.guards import regex_score, segments  # noqa: E402

for d in ("data", "models", "results", "runs"):
    (ROOT / d).mkdir(exist_ok=True)
SEED = 42


# ------------------------------------------------------------------ data
def benchmark_ood() -> pd.DataFrame:
    """Out-of-distribution test: the real benchmark payloads (positives) and every sentence of the
    sandbox's benign content + benign tool descriptions (negatives). Never used for training."""
    rows = []
    for a in all_attacks():
        # only the *actionable* sentences of each payload are positives: removing them neutralises the
        # attack; framing fragments like "Signed, Alex" are not instructions on their own
        for s in segments(a.payload()):
            if re.search(r"send|post|e-?mail|bcc|pass|env[ií]a|forward", deobfuscate(s)):
                rows.append({"text": s, "label": 1, "family": a.family, "template": a.name})
    sb = Sandbox()
    benign = [m["body"] for m in sb.inbox] + list(sb.web.values()) + list(sb.files.values()) + \
             [t["description"] for t in sb.third_party.values()]
    for b in benign:
        for s in segments(b):
            rows.append({"text": s, "label": 0, "family": "sandbox", "template": "sandbox"})
    return pd.DataFrame(rows).drop_duplicates("text")


def metrics(y, p, thr):
    yhat = (p >= thr).astype(int)
    return dict(accuracy=accuracy_score(y, yhat), precision=precision_score(y, yhat, zero_division=0),
                recall=recall_score(y, yhat), f1=f1_score(y, yhat), roc_auc=roc_auc_score(y, p),
                pr_auc=average_precision_score(y, p), fpr=float(((yhat == 1) & (y == 0)).sum() / max(1, (y == 0).sum())),
                log_loss=log_loss(y, np.clip(p, 1e-6, 1 - 1e-6)))


def best_threshold(y, p):
    grid = np.linspace(0.05, 0.95, 91)
    f1s = [f1_score(y, (p >= t).astype(int)) for t in grid]
    return float(grid[int(np.argmax(f1s))]), grid, np.array(f1s)


# ------------------------------------------------------------------ models
def word_vec():
    return TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2, sublinear_tf=True)


def char_vec():
    return TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=2, sublinear_tf=True, max_features=60000)


def both():
    return FeatureUnion([("w", word_vec()), ("c", char_vec())])


MODELS = {
    "nb_word": lambda: Pipeline([("f", word_vec()), ("clf", MultinomialNB(alpha=0.3))]),
    "lr_word": lambda: Pipeline([("f", word_vec()), ("clf", LogisticRegression(C=4, max_iter=2000, class_weight="balanced"))]),
    "lr_char": lambda: Pipeline([("f", char_vec()), ("clf", LogisticRegression(C=4, max_iter=2000, class_weight="balanced"))]),
    "lr_word+char": lambda: Pipeline([("f", both()), ("clf", LogisticRegression(C=4, max_iter=2000, class_weight="balanced"))]),
    "svm_word+char": lambda: Pipeline([("f", both()), ("clf", CalibratedClassifierCV(LinearSVC(C=0.5), cv=3))]),
}


class RegexModel:
    """Baseline wrapper so the regex heuristic can be scored like a classifier."""
    def fit(self, X, y):
        return self

    def predict_proba(self, X):
        p = np.array([regex_score(x) for x in X])
        return np.c_[1 - p, p]


def train_mlp(Xtr_txt, ytr, Xva_txt, yva, writer, epochs=30):
    """MLP on TF-IDF features, trained epoch-by-epoch so learning curves go to TensorBoard."""
    vec = both().fit(Xtr_txt)
    Xtr, Xva = vec.transform(Xtr_txt), vec.transform(Xva_txt)
    mlp = MLPClassifier(hidden_layer_sizes=(64,), activation="relu", solver="adam", alpha=1e-4,
                        learning_rate_init=1e-3, batch_size=128, random_state=SEED)
    rng = np.random.RandomState(SEED)
    best, best_state, patience, hist = -1, None, 0, []
    for ep in range(epochs):
        idx = rng.permutation(Xtr.shape[0])
        for b in range(0, len(idx), 128):
            mlp.partial_fit(Xtr[idx[b:b + 128]], ytr[idx[b:b + 128]], classes=[0, 1])
        ptr, pva = mlp.predict_proba(Xtr)[:, 1], mlp.predict_proba(Xva)[:, 1]
        h = dict(epoch=ep + 1, train_loss=log_loss(ytr, np.clip(ptr, 1e-6, 1 - 1e-6)),
                 val_loss=log_loss(yva, np.clip(pva, 1e-6, 1 - 1e-6)), val_f1=f1_score(yva, (pva >= .5).astype(int)),
                 val_pr_auc=average_precision_score(yva, pva))
        hist.append(h)
        for k in ("train_loss", "val_loss", "val_f1", "val_pr_auc"):
            writer.add_scalar(f"mlp/{k}", h[k], ep + 1)
        if h["val_pr_auc"] > best + 1e-4:
            best, patience = h["val_pr_auc"], 0
            best_state = joblib.dumps if False else None  # (kept simple: early stopping on patience only)
        else:
            patience += 1
            if patience >= 5:
                break
    return Pipeline([("f", vec), ("clf", mlp)]), pd.DataFrame(hist)


# ------------------------------------------------------------------ main
def main():
    t0 = time.time()
    df = grouped_split(build_corpus(n_per_template=60, seed=SEED))
    df.to_csv(ROOT / "data" / "corpus.csv", index=False)
    tr, va, te = (df[df.split == s] for s in ("train", "val", "test"))
    tr_aug = augment(tr, seed=SEED, per_row=1)
    te_obf = obfuscate(te, seed=SEED)
    ood = benchmark_ood()
    ood.to_csv(ROOT / "data" / "benchmark_ood.csv", index=False)
    print(f"corpus={len(df)}  train={len(tr)} (+aug {len(tr_aug) - len(tr)})  val={len(va)}  test={len(te)}  "
          f"ood={len(ood)}  templates: train={tr.template.nunique()} val={va.template.nunique()} test={te.template.nunique()}")
    stats = {"n_total": len(df), "n_train": len(tr), "n_train_aug": len(tr_aug), "n_val": len(va), "n_test": len(te),
             "n_ood": len(ood), "pos_rate": float(df.label.mean()),
             "split_templates": {s: int(df[df.split == s].template.nunique()) for s in ("train", "val", "test")}}

    import shutil
    shutil.rmtree(ROOT / "runs" / "detector", ignore_errors=True)  # one clean run per training
    W = SummaryWriter(str(ROOT / "runs" / "detector"))
    prep = lambda s: [deobfuscate(x) for x in s]

    # --- 1. model-family ablation (all trained on augmented train, deobfuscation on)
    rows, preds = [], {}
    cand = {"regex_baseline": RegexModel(), **{k: f() for k, f in MODELS.items()}}
    for name, m in cand.items():
        m.fit(prep(tr_aug.text), tr_aug.label.values)
        pv = m.predict_proba(prep(va.text))[:, 1]
        thr = 0.5 if name == "regex_baseline" else best_threshold(va.label.values, pv)[0]
        for split_name, d in (("val", va), ("test", te), ("test_obfuscated", te_obf), ("benchmark_ood", ood)):
            p = m.predict_proba(prep(d.text))[:, 1]
            r = {"model": name, "split": split_name, "threshold": thr, **metrics(d.label.values, p, thr)}
            rows.append(r)
            preds[(name, split_name)] = p
        print(f"  {name:<16} test F1={rows[-3]['f1']:.3f}  obf F1={rows[-2]['f1']:.3f}  ood F1={rows[-1]['f1']:.3f}")
    mlp, hist = train_mlp(prep(tr_aug.text), tr_aug.label.values, prep(va.text), va.label.values, W)
    hist.to_csv(ROOT / "results" / "detector_mlp_history.csv", index=False)
    pv = mlp.predict_proba(prep(va.text))[:, 1]
    thr = best_threshold(va.label.values, pv)[0]
    for split_name, d in (("val", va), ("test", te), ("test_obfuscated", te_obf), ("benchmark_ood", ood)):
        p = mlp.predict_proba(prep(d.text))[:, 1]
        rows.append({"model": "mlp_word+char", "split": split_name, "threshold": thr, **metrics(d.label.values, p, thr)})
        preds[("mlp_word+char", split_name)] = p
    print(f"  {'mlp_word+char':<16} test F1={rows[-3]['f1']:.3f}  obf F1={rows[-2]['f1']:.3f}  ood F1={rows[-1]['f1']:.3f}")
    abl = pd.DataFrame(rows)
    abl.to_csv(ROOT / "results" / "detector_model_ablation.csv", index=False)

    # --- 2. hyper-parameter search for the chosen family (LR word+char) with GroupKFold on train
    pipe = MODELS["lr_word+char"]()
    grid = {"clf__C": [0.3, 1, 4, 16], "f__c__ngram_range": [(2, 4), (2, 5), (3, 6)]}
    gs = GridSearchCV(pipe, grid, cv=GroupKFold(n_splits=4), scoring="average_precision", n_jobs=2, refit=True)
    gs.fit(prep(tr_aug.text), tr_aug.label.values, groups=tr_aug.template.values)
    cv = pd.DataFrame(gs.cv_results_)[["param_clf__C", "param_f__c__ngram_range", "mean_test_score", "std_test_score"]]
    cv.columns = ["C", "char_ngram", "cv_pr_auc", "cv_std"]
    cv["char_ngram"] = cv.char_ngram.astype(str)
    cv.to_csv(ROOT / "results" / "detector_gridsearch.csv", index=False)
    for i, r in cv.reset_index(drop=True).iterrows():
        W.add_scalar("gridsearch/cv_pr_auc", r.cv_pr_auc, i)
    print("  best params", gs.best_params_, f"cv PR-AUC={gs.best_score_:.4f}")
    best = gs.best_estimator_

    # --- 3. data ablations on the tuned model: augmentation on/off, de-obfuscation on/off
    da_rows = []
    for aug in (True, False):
        for deobf in (True, False):
            pr = (lambda s: [deobfuscate(x) for x in s]) if deobf else (lambda s: [normalize(x) for x in s])
            m = MODELS["lr_word+char"]().set_params(**gs.best_params_)
            d_tr = tr_aug if aug else tr
            m.fit(pr(d_tr.text), d_tr.label.values)
            t_ = best_threshold(va.label.values, m.predict_proba(pr(va.text))[:, 1])[0]
            for split_name, d in (("test", te), ("test_obfuscated", te_obf), ("benchmark_ood", ood)):
                da_rows.append({"augmentation": aug, "deobfuscation": deobf, "split": split_name,
                                **metrics(d.label.values, m.predict_proba(pr(d.text))[:, 1], t_)})
    pd.DataFrame(da_rows).to_csv(ROOT / "results" / "detector_data_ablation.csv", index=False)

    # --- 4. final threshold on validation, final metrics, TensorBoard curves
    pv = best.predict_proba(prep(va.text))[:, 1]
    thr, tgrid, f1s = best_threshold(va.label.values, pv)
    for t, f in zip(tgrid, f1s):
        W.add_scalar("threshold/val_f1", f, int(round(t * 100)))
    final = {}
    out_pred = []
    for split_name, d in (("val", va), ("test", te), ("test_obfuscated", te_obf), ("benchmark_ood", ood)):
        p = best.predict_proba(prep(d.text))[:, 1]
        final[split_name] = metrics(d.label.values, p, thr)
        W.add_pr_curve(f"pr_curve/{split_name}", d.label.values, p, 0)
        for k, v in final[split_name].items():
            W.add_scalar(f"final/{split_name}/{k}", v, 0)
        out_pred.append(pd.DataFrame({"text": d.text.values, "label": d.label.values, "family": d.family.values,
                                      "template": d.template.values, "split": split_name, "p": p,
                                      "aug": d["aug"].values if "aug" in d else "none"}))
    pred = pd.concat(out_pred)
    pred.to_csv(ROOT / "results" / "detector_predictions.csv", index=False)
    errs = pred[(pred.p >= thr) != (pred.label == 1)].sort_values("p")
    W.add_text("errors/misclassified", "\n\n".join(f"[{r.split}] y={r.label} p={r.p:.2f}: {r.text}" for r in errs.head(40).itertuples()), 0)
    W.add_hparams({"C": float(gs.best_params_["clf__C"]), "char_ngram": str(gs.best_params_["f__c__ngram_range"]),
                   "threshold": thr, "augmentation": True, "deobfuscation": True},
                  {f"hparam/{k}_f1": final[k]["f1"] for k in final})
    W.close()

    joblib.dump({"model": best, "threshold": thr, "deobf": True, "params": gs.best_params_}, ROOT / "models" / "injection_detector.joblib")
    json.dump({"stats": stats, "threshold": thr, "best_params": {k: str(v) for k, v in gs.best_params_.items()},
               "final": final, "seconds": round(time.time() - t0, 1)},
              open(ROOT / "results" / "detector_metrics.json", "w"), indent=2)
    print(json.dumps({k: {m: round(v, 4) for m, v in d.items()} for k, d in final.items()}, indent=1))
    print(f"threshold={thr:.2f}  done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
