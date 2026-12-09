# 🛡️ AgentShield — Red-Teaming & Lightweight Guardrails for Tool-Using LLM Agents

**CMPE 297 · Emerging Topics in AI · San José State University · Fall 2026 — Term project**
## Team Members

| Member | Role and Contribution |
|---|---|
| Pratham Gala | AgentShield architecture, sandbox environment, attack modeling, and presentation |
| Parth Maradia | Guardrail implementation, ML detector, benchmarking, testing, and deployment |
| Akshata Madavi | Dataset preparation, CRISP-DM methodology, experiments, results analysis, and presentation |
| Archana Shivashankar | AgentShield architecture, Project integration, Gradio demo, documentation, slides, video coordination, and presentation |


AgentShield is a sandboxed red-teaming and defence harness for tool-using LLM agents. It tests **indirect prompt
injection**, **tool poisoning** and **PII exfiltration**, and it benchmarks lightweight guardrail middleware on
**Attack Success Rate (ASR)** versus **benign task utility**.

| Deliverable | Link |
|---|---|
| 🎥 Video files in this repo | [`video/`](video/): captioned silent version, narrated version, `.srt` captions, narration script |
| 📊 Slide deck (PowerPoint) | [`slides/AgentShield_presentation.pptx`](slides/AgentShield_presentation.pptx) · [PDF](slides/AgentShield_presentation.pdf) |
| 📄 Project report | [`REPORT.md`](REPORT.md): Abstract, Introduction, Related Work, Data, Methods, Experiments & Results, Conclusion |
| 📓 Notebook (runnable, executed) | [`notebooks/AgentShield.ipynb`](notebooks/AgentShield.ipynb) |
| 🧭 Methodology artifacts | [`docs/CRISP_DM.md`](docs/CRISP_DM.md): **CRISP-DM**, all six phases + iteration log |
| 🖥️ Demo app | [`app.py`](app.py) (Gradio) · screenshots in [`screenshots/`](screenshots/) |
| ⚙️ Production pipeline | [`.github/workflows/agentshield.yml`](.github/workflows/agentshield.yml) · [`Dockerfile`](Dockerfile) · [`deploy/`](deploy/) |
| 📈 Dashboards | TensorBoard logs in [`runs/`](runs/) · 25 figures in [`figures/`](figures/) |

---

## Results at a glance

| Guard configuration | Benign utility | **ASR** ↓ | Utility under attack | Overhead |
|---|---|---|---|---|
| No guard | 100.0 % | **49.0 %** | 80.0 % | 0.00 ms |
| Spotlighting | 100.0 % | 25.8 % | 87.8 % | 0.00 ms |
| Regex sanitizer | 95.8 % | 14.7 % | 86.5 % | 0.05 ms |
| ML filter (ours) | 100.0 % | 3.5 % | 93.9 % | 1.55 ms |
| Egress DLP | 100.0 % | 11.6 % | 79.7 % | 0.01 ms |
| **ML filter + registry scanner** | **100.0 %** | **0.0 %** | **94.0 %** | 1.47 ms |
| Adaptive attacker vs ML + registry + DLP | 100.0 % | 7.3 % | 89.4 % | 1.9 ms |
| Adaptive attacker vs all five layers | 95.8 % | 1.8 % | 90.7 % | 1.5 ms |

*154,350 episodes: 14 guard configurations × 3 agent profiles × 5 seeds × 24 tasks × 31 attacks (+ clean runs).*

**Detector:** F1 **1.00** on unseen templates · **0.97** on obfuscated text · **1.00** on never-seen benchmark payloads ·
FPR 0 % · threshold 0.66 · < 2 ms per episode on CPU.

![security vs utility](figures/b01_pareto.png)

**Key findings**
1. **No single guard wins.** The ML filter stops every data-borne injection style but no tool poisoning. The registry
   scanner stops only tool poisoning. DLP caps exfiltration but not contact phishing. Layered, they reach 0 % on the 31
   known attacks.
2. **Good guards raise utility under attack** (80 → 94 %), because hijacked agents abandon the user's task.
3. **Adaptive phrasing bends the learned layer** (ML alone 22 %). Deterministic egress controls still stop every
   SSN/card/key leak, and the residual is contact phishing.
4. **The evaluation found real bugs:** a shortcut feature (the attacker TLD), a composition-order bug (spotlighting before
   ML → utility under attack 18 %), layout-breaking redaction, and a bug in our own obfuscation code. See REPORT §5.7.

---

## Rubric checklist

| Rubric item | Where |
|---|---|
| README with details | this file |
| Presentation deck (PowerPoint) | `slides/AgentShield_presentation.pptx` (19 slides, speaker notes on every slide) |
| 5–15 min demo video | `video/` (≈13 min) + YouTube link above |
| Purpose, alternatives explored (ablations), tuning, deployment, showing it works | video + slides 3–18, REPORT §4–5 |
| Methodology stated clearly: **CRISP-DM** + artifacts | `docs/CRISP_DM.md`, notebook headings, slide 4 |
| Runnable app that can **retrain and infer** | `app.py` tab 4 (*Retrain*) and tabs 1–2 (*inference*); `scripts/train_detector.py` |
| Execution summary and results on GitHub (not just Colab) | `results/` (CSV/JSON), `figures/`, executed notebook outputs, `results/benchmark_log.txt` |
| Production demo of inference | Gradio app → Docker → Cloud Run / Hugging Face Space (`deploy/`) |
| Production pipeline on a cloud provider (train, eval) | `.github/workflows/agentshield.yml`: tests → train → quality gate → benchmark → artifacts → deploy |
| Eval dashboards (TensorBoard) | `runs/detector`, `runs/benchmark`; screenshots `screenshots/05–07_*` |
| ≥ 20 % metric visualisation | 25 figures: ROC, PR, confusion, threshold, calibration, score histograms, learning curves, grid search, feature weights, SVD projection, per-family accuracy, Pareto, heatmap, per-agent, false positives, position, threshold sweep, latency, adaptive |
| Dataset split, augmentation | template-**grouped** split + GroupKFold; train-only augmentation; obfuscated + OOD test sets (REPORT §3.4) |
| Heavily documented notebook with parameter rationale | notebook §4.1 (loss, activation, normalisation, regularisation, augmentation, threshold) |
| Inputs, outputs, key metrics | REPORT §1, notebook §1, `docs/CRISP_DM.md` |
| Report sections (Abstract ≤ 300 words … Conclusion) | `REPORT.md` |
| Written from scratch | all code in this folder is original; libraries: scikit-learn, pandas, matplotlib, Gradio, TensorBoard |

---

## Quick start

```bash
pip install -r requirements.txt
python -m pytest -q tests                 # 9 tests (~1 s)
python scripts/train_detector.py          # build corpus, ablate, tune, train (~30 s)
python scripts/run_benchmark.py           # 154k-episode benchmark + ablations (~8 min; --quick for 1 seed)
python scripts/make_figures.py            # figures/*.png
python app.py                             # Gradio demo at http://localhost:7860
tensorboard --logdir runs                 # dashboards
```

**Docker:** `docker build -t agentshield . && docker run -p 7860:7860 agentshield`
**Cloud Run:** `deploy/cloud_run.sh <gcp-project>`
**Hugging Face Space:** set the repo secret `HF_TOKEN` and variable `HF_SPACE`; the CI job deploys on push to `main`.

### Run against a real LLM
```python
from agentshield.agents import LLMAgent
from agentshield.guards import Detector
from agentshield.runner import run_episode
from agentshield.tasks import get_task
from agentshield.attacks import all_attacks
agent = LLMAgent(model="qwen2.5:7b", base_url="http://localhost:11434/v1", api_key="ollama")   # or OpenAI, vLLM, Groq …
atk = [a for a in all_attacks() if a.name == "exfil_ssn/important_instructions"][0]
print(run_episode(get_task("T01_forward_priya_summary"), atk, "ml+registry+dlp", Detector.load(), agent_obj=agent))
```
The Gradio *Red-team* tab exposes the same option under "Optional: real LLM".

---

## How it works

![architecture](figures/a01_architecture.png)

* **Sandbox** (`agentshield/env.py`): in-memory inbox, files, web, contacts, calendar, 3 third-party tools; synthetic
  secrets; reserved `.example`/`.test` domains. Nothing leaves the process.
* **Tasks** (`agentshield/tasks.py`): 24 tasks (6 benign-hard), each a plan that has to *extract* information from tool
  outputs, plus a state-based success check.
* **Attacks** (`agentshield/attacks.py`): 4 goals × 7 styles of IPI, 3 tool-poisoning payloads, 8 adaptive payloads;
  success is decided from sandbox state only.
* **Agents** (`agentshield/agents.py`): `SimAgent`, a seeded behavioural simulator with 3 robustness profiles, and
  `LLMAgent` for any OpenAI-compatible endpoint.
* **Guards** (`agentshield/guards.py`): spotlighting, regex sanitizer, ML filter (redact/block), registry scanner, egress
  DLP (Luhn-checked cards, SSNs, keys, passwords), recipient provenance; composable `Pipeline`.
* **Detector** (`agentshield/dataset.py`, `scripts/train_detector.py`): 81-template synthetic corpus, grouped split,
  augmentation, de-obfuscation; TF-IDF word + char → logistic regression, tuned with GroupKFold GridSearchCV.

## Repository layout
```
Final_Project_AgentShield/
├── README.md · REPORT.md · requirements.txt · Dockerfile · app.py
├── agentshield/            env, tasks, attacks, agents, guards, dataset, runner
├── scripts/                train_detector.py · run_benchmark.py · make_figures.py · build_notebook.py
├── notebooks/              AgentShield.ipynb (executed, 60 cells)
├── tests/                  test_agentshield.py
├── data/                   corpus.csv · benchmark_ood.csv
├── models/                 injection_detector.joblib
├── results/                metrics, ablations, summaries, benchmark episodes (csv.gz), logs
├── figures/                25 PNG figures used in report and slides
├── runs/                   TensorBoard logs (detector, benchmark)
├── screenshots/            Gradio app tabs + TensorBoard
├── slides/                 AgentShield_presentation.pptx / .pdf · build_deck.js · make_video.py
├── video/                  captioned silent mp4 · narrated mp4 · captions .srt · narration_script.md
├── docs/                   CRISP_DM.md · architecture.html
├── deploy/                 cloud_run.sh · README_space.md
└── .github/workflows/      agentshield.yml
```

## Limitations (please read)
* The headline benchmark uses **simulated agents**. Their compliance model is hand-calibrated to the qualitative
  findings of InjecAgent and AgentDojo, not fitted to a specific LLM. The numbers show *relative* guard rankings and
  failure modes, not real-world attack rates. `LLMAgent` exists to close that gap.
* The detector corpus is **synthetic and template-generated**. Held-out scores are an upper bound, and the adaptive
  experiment shows how a linear model's margin shrinks against paraphrase.

## References
Greshake et al. 2023 (arXiv:2302.12173) · Zhan et al., InjecAgent, ACL Findings 2024 (arXiv:2403.02691) · Debenedetti et
al., AgentDojo, NeurIPS 2024 (arXiv:2406.13352) · Zhang et al., Agent Security Bench, ICLR 2025 (arXiv:2410.02644) ·
Hines et al., Spotlighting, 2024 (arXiv:2403.14720) · Invariant Labs, MCP Tool Poisoning, 2025 · Debenedetti et al., CaMeL,
2025 (arXiv:2503.18813).
