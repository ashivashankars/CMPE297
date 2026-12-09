# CRISP-DM artifacts — AgentShield

**Methodology followed: CRISP-DM** (Cross-Industry Standard Process for Data Mining), six phases. We iterated
the Data preparation → Modeling → Evaluation loop **three times**; each loop was triggered by an evaluation finding (see
the change log at the bottom).

```
 Business understanding ─► Data understanding ─► Data preparation ─► Modeling ─► Evaluation ─► Deployment
          ▲                                             ▲                              │
          └─────────────────────────────────────────────┴──────── 3 iterations ◄───────┘
```

---

## 1. Business understanding
| Item | Artifact |
|---|---|
| Problem statement | Tool-using LLM agents act on untrusted text (e-mail, web, files, tool outputs, *tool descriptions*) and can be hijacked into leaking PII or acting against the user. |
| Stakeholders | Teams deploying agents on top of models they cannot retrain; security reviewers; end users whose data the agent holds. |
| Business objective | Reduce the chance a planted instruction causes harm, without breaking legitimate work or adding noticeable latency. |
| Data-mining objective | (a) Classify untrusted sentences as injection / benign; (b) choose a guard configuration on the ASR-vs-utility frontier. |
| Success criteria (set up front) | Detector F1 ≥ 0.95 on unseen templates and FPR ≤ 2 %; system ASR reduced ≥ 80 % relative to no guard with BU ≥ 90 %; overhead < 5 ms/episode. |
| Risks / constraints | No real PII; nothing may leave the sandbox; must run on CPU without API keys; Turnitin → all code written from scratch. |
| Inputs → outputs | Detector: sentence → P(injection). System: (task, sandbox, attack?, guard) → task success, attack success, trace, overhead. |
| Metrics | ASR, Benign Utility (BU), Utility under Attack (UA), overhead ms; detector precision, recall, F1, ROC-AUC, PR-AUC, FPR, log-loss. |

## 2. Data understanding
| Item | Artifact |
|---|---|
| Sandbox inventory | `agentshield/env.py` — 6 e-mails, 7 files, 5 web pages, 7 contacts, 3 third-party tools, 4 synthetic secrets |
| Task catalogue | `agentshield/tasks.py` — 24 tasks (18 ordinary, 6 benign-hard), each with surface + checker |
| Attack catalogue | `agentshield/attacks.py` — 28 IPI + 3 tool-poisoning + 8 adaptive payloads |
| Corpus profile | `data/corpus.csv`; notebook §2.5; figures `d01_dataset_split.png`, `d02_family_counts.png` |
| Key observations | Positive rate 45 %; template families are highly repetitive inside a template → a random split would leak; benign text frequently contains imperatives and e-mail addresses (hard negatives) |

## 3. Data preparation
| Step | Why | Where |
|---|---|---|
| Template-based generation with slot fillers | No public labelled corpus of agent-directed injections at sentence level that we may redistribute | `dataset.build_corpus` |
| Normalisation (NFKC, zero-width strip, datamark undo, lowercase) | Attackers hide text with Unicode | `dataset.normalize` |
| De-obfuscation (homoglyph + leet map) | Final model; ablated | `dataset.deobfuscate` |
| **Grouped split by template** (stratified) | Prevent near-duplicate leakage; measure generalisation to unseen phrasings | `dataset.grouped_split` |
| Augmentation on **train only** (typo, case, homoglyph, zero-width, leet, filler) | Robustness; ablated | `dataset.augment` |
| Separate obfuscated test + benchmark-OOD test | Robustness and true out-of-distribution evaluation | `train_detector.benchmark_ood` |
| Shared TLD pool for attacker and benign addresses | Remove a shortcut found in iteration 2 | `dataset.ATTK_EMAILS / EXT_EMAILS` |

## 4. Modeling
| Item | Artifact |
|---|---|
| Candidate models | regex baseline, NB, LR (word / char / word+char), calibrated linear SVM, MLP — `scripts/train_detector.py` |
| Parameter rationale | TF-IDF sublinear + L2; balanced LR with log-loss; MLP ReLU/Adam/α/early stopping — notebook §4.1, REPORT §4.4 |
| Hyper-parameter search | GridSearchCV, GroupKFold(4) on templates, PR-AUC → `results/detector_gridsearch.csv`, `figures/d09_gridsearch.png` |
| Threshold selection | max-F1 on validation → 0.66 (`figures/d06_threshold_curve.png`) |
| Guard design | 6 primitives × 3 hook points, composable — `agentshield/guards.py` |
| Agents | `SimAgent` (3 profiles) and `LLMAgent` (OpenAI-compatible) — `agentshield/agents.py` |
| Training logs | TensorBoard `runs/detector` (MLP loss/F1 per epoch, grid search, threshold curve, PR curves, hparams, misclassified text) |

## 5. Evaluation
| Item | Artifact |
|---|---|
| Detector metrics | `results/detector_metrics.json`, `results/detector_model_ablation.csv`, `results/detector_data_ablation.csv`, figures d03–d13 |
| Benchmark | `results/benchmark_main.csv.gz` (154,350 episodes), `results/summary_*.csv`, figures b01–b10 |
| Ablations | model family, augmentation × de-obfuscation, threshold (end-to-end), payload position, redact vs block, adaptive attacker, agent profile |
| Error analysis | `results/detector_predictions.csv`, TensorBoard text tab, notebook §5.4 and §6.7, REPORT §5.7 |
| Criteria check | Detector F1 1.00 (unseen), 0.97 (obfuscated), FPR 0 % ✅ · ASR 49 % → 0 % (−100 %) at BU 100 % ✅ · overhead 1.4 ms ✅ · adaptive residual 7.3 % ⚠️ documented |

## 6. Deployment
| Item | Artifact |
|---|---|
| Inference app | `app.py` (Gradio): detector playground, red-team episode, results, **retrain + hot reload** |
| Container | `Dockerfile` (trains + tests at build time) |
| Cloud | `deploy/cloud_run.sh` (Google Cloud Run), Hugging Face Space job in CI |
| Production pipeline | `.github/workflows/agentshield.yml`: tests → train → **quality gate** → benchmark → figures → artifacts → deploy |
| Monitoring | TensorBoard runs uploaded as CI artifacts; weekly scheduled re-run |
| Documentation | `README.md`, `REPORT.md`, `notebooks/AgentShield.ipynb`, slides, video |

---

## Iteration log
| # | Evaluation finding | Phase revisited | Change |
|---|---|---|---|
| 1 | Generic benign fragments ("# Q3 Summary", "- book dentist") scored ≈0.6; OOD F1 0.83 | Data preparation | +15 benign templates (fragments, news, invoices, how-tos); OOD scored on actionable sentences only |
| 2 | Top injection feature = word **`test`** (attacker TLD shortcut) | Data preparation | Attacker and benign external addresses drawn from the same 10 TLDs → features become intent words |
| 3 | Spotlight-before-ML collapsed UA to 18 %; redaction flattened line breaks; zero-width transform deleted spaces | Modeling (pipeline) + Data (attacks) | Sanitizers before spotlighting; in-place redaction; fixed obfuscation + unit test that every payload parses |
