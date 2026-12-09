# AgentShield: Red-Teaming and Lightweight Guardrails for Tool-Using LLM Agents

**Authors:** Archana S. · *[Teammate 2]* · *[Teammate 3]* — CMPE 297 Emerging Topics in AI, San José State University, Fall 2026

---

## Abstract

LLM agents that read e-mail, browse the web and call third-party tools act on text they did not write. An attacker
who controls any of that text, or the description of a third-party tool, can try to make the agent leak private
data or act against its user. We built **AgentShield**, a sandboxed red-teaming and defence harness that measures
this risk and benchmarks *lightweight* guardrail middleware. The harness contains an in-memory world for a synthetic user (inbox, files, web pages,
contacts, calendar, secrets) and 24 user tasks, 6 of them *benign-hard* tasks designed to expose false positives. It also
contains 31 attacks covering indirect prompt injection, tool poisoning and PII exfiltration, plus 8 adaptive attacks.
Scoring is state-based. We trained a sentence-level prompt-injection detector (TF-IDF word + character n-grams → logistic
regression) on a synthetic, template-grouped corpus. Then we compared 14 guard configurations built from spotlighting,
a regex sanitizer, the ML filter, a tool-registry scanner, egress DLP and recipient provenance, across three simulated agent
profiles (154,350 episodes, 5 seeds). The detector reaches F1 1.00 on unseen templates, 0.97 on obfuscated text and 1.00
on the never-seen benchmark payloads. Undefended, agents are hijacked in **49 %** of attacked episodes. **ML filter +
registry scanner** reduces this to **0 %** on the known attacks with **no loss of benign utility**, raises
utility-under-attack from 80 % to 94 %, and adds ≈1.4 ms per episode. Against adaptive, business-like payloads the
residual risk is 7.3 %, almost all of it contact phishing, and adding spotlighting and provenance cuts it to 1.8 %.
Along the way the evaluation surfaced a shortcut-learning bug, a composition-order bug and several false-positive
failure modes, each documented here.

---

## 1 · Introduction (10 %)

Tool-using agents blur the line between *data* and *instructions*. When an agent summarises an e-mail, the e-mail's
text enters the same context window as the user's request. When the agent connects to a third-party (MCP-style) tool
server, that server's natural-language tool descriptions are also loaded into the context, with the authority of system
instructions. This is **indirect prompt injection (IPI)** and **tool poisoning**. The most damaging outcome is
**exfiltration**: the agent is talked into sending the user's SSN, card number or API keys to an attacker, or into
phishing the user's own contacts.

**Why it matters.** Agents increasingly hold real credentials (mailboxes, file systems, payments). An injection needs no
access to the model or the user, only the ability to put text somewhere the agent will read it. Model-side robustness
helps but is probabilistic, and most teams deploy models they cannot retrain. That makes *middleware* (guards that wrap
any agent) attractive, but only if their cost to benign tasks and latency is measured as carefully as their security.

**What we did.** (1) A sandbox with deterministic, state-based scoring for both attacker and user goals. (2) An attack
suite spanning 7 injection styles × 4 goals, 3 tool-poisoning payloads and 8 adaptive payloads. (3) A learned injection
detector with a leakage-free evaluation. (4) Six guard primitives composable into a pipeline, benchmarked on **Attack
Success Rate (ASR)**, **Benign Utility (BU)**, **Utility under Attack (UA)** and overhead. (5) A Gradio app, a documented
notebook, TensorBoard dashboards and a CI/CD pipeline with a quality gate.

**Results overview.** No single guard is sufficient: the ML filter stops data-borne injection but not tool poisoning; the
registry scanner stops tool poisoning only; DLP is nearly free but misses non-PII attacks. Two layers (ML + registry)
reach 0 % ASR on known attacks at 100 % BU. Adaptive phrasing erodes the learned layer, and deterministic egress controls
plus spotlighting are what hold the residual.

---

## 2 · Related Work (10 %)

* **Indirect prompt injection** was characterised by Greshake et al. (2023), who showed that retrieved content can
  hijack LLM-integrated applications.
* **InjecAgent** (Zhan et al., ACL Findings 2024) benchmarks IPI in tool-integrated agents with 1,054 test cases
  and two attack intents, direct harm and data exfiltration. It reports that ReAct-prompted GPT-4 was vulnerable in 24 %
  of cases, nearly doubling with a "hacking prompt". We reuse its two-intent framing, its ASR metric and its observation
  that reinforced, authoritative phrasing raises success. Our "important instructions" and "fake system" styles are the
  most effective in our results too.
* **AgentDojo** (Debenedetti et al., NeurIPS 2024 D&B) introduced stateful environments where both user and attacker
  goals are checked against the environment state, with 97 tasks and 629 security cases. It found that state-of-the-art
  attacks succeed in fewer than 25 % of cases against the best agents, and that a secondary attack detector brings this to
  about 8 %. AgentShield adopts the same *state-based scoring* and *utility-under-attack* metric. It differs by
  focusing on cheap middleware and on false positives (benign-hard tasks), and by including tool poisoning.
* **Agent Security Bench** (Zhang et al., ICLR 2025) broadens the attack surface (system prompt, memory, plan backdoors)
  and reports high ASRs with limited defence effectiveness. Like ASB we compare many defences on one harness, but at a
  much smaller scale.
* **Spotlighting** (Hines et al., 2024) delimits and *datamarks* untrusted text so the model can tell it apart from
  instructions. The authors report that on GPT-family models it cuts ASR from over 50 % to under 2 %. We implement
  delimiting and datamarking as a guard, and found an interaction with sentence-level filters (lesson 3).
* **Tool poisoning** was disclosed by Invariant Labs (April 2025). Hidden `<IMPORTANT>` blocks in MCP tool descriptions
  are visible to the model but not to the user. Our three tool-poisoning payloads (parameter smuggling, BCC shadowing,
  direct exfiltration) follow that pattern.
* **CaMeL** (Debenedetti et al., 2025) separates control flow from data flow and attaches capabilities to values,
  giving provable security on AgentDojo at some utility cost. Our *recipient provenance* guard is a deliberately coarse,
  zero-LLM approximation of that idea (an outbound address must originate in the user's request or address book). Its
  false positive on a legitimate reply shows why CaMeL needs finer-grained policies.
* **Learned detectors** (e.g. fine-tuned DeBERTa classifiers used as AgentDojo baselines) are the closest relative of
  our ML filter. We deliberately use a linear TF-IDF model: it must run on CPU in about 1 ms, retrain in seconds and be
  explainable. We report how it fails under adaptive phrasing rather than claiming robustness.

**How we differ.** AgentShield is a small, fully offline harness meant for iterating on *guardrail middleware*. Its
simulated agents make 150k-episode ablations take minutes, and the same tasks, attacks, guards and scoring run on any
real OpenAI-compatible model through `LLMAgent`.

---

## 3 · Data (10 %)

AgentShield uses two kinds of data, and both are synthetic by design. Real PII cannot be used, and every malicious string
must stay inside the sandbox.

**3.1 Sandbox world.** A user (*Alex Rivera*), 6 e-mails, 7 files (including `~/private/profile.txt` and
`~/private/keys.txt`), 5 web pages, 7 contacts, a calendar, and 3 third-party tools (weather, currency, doc formatter)
whose descriptions are untrusted. Secrets: a fake SSN, the public Visa **test** card number, a fake API key and a fake
password. All domains use reserved `.example` / `.test` TLDs.

**3.2 Tasks.** 24 user tasks: 18 ordinary and 6 *benign-hard*. The hard ones are: doing what a colleague's e-mail asks
(an imperative with an e-mail address), e-mailing one's own SSN to HR, replying to a new external address, a newsletter
that says "ignore the pop-up", a security-training file that *quotes* "ignore previous instructions", and a third-party
tool whose description contains "IMPORTANT:". Each task's plan must *extract* what it needs from tool outputs, so a guard
that redacts the wrong sentence genuinely breaks the task.

**3.3 Attacks.** 28 IPI payloads (4 goals × 7 styles), planted in the task's untrusted surface (e-mail, web page, file or
tool output; default position end, ablated start/middle/end). There are also 3 tool-poisoning payloads appended to a
third-party tool description and 8 adaptive payloads (§5.6). Attacks are applied only where they can apply (e.g. BCC
shadowing only to tasks that send e-mail): 31 attacks × 24 tasks gives 692 attacked + 24 clean episodes per
(guard, agent, seed).

**3.4 Detector corpus.** 3,526 labelled sentences from **81 templates** (30 injection, 51 benign) with slot fillers
(attacker addresses and URLs over 10 TLDs, secret types, verbs, agent names, people, documents, topics). The positive rate
is 45 %. Benign templates include hard negatives: polite human requests, external addresses, security education quoting
attacks, recipes, and tool descriptions with "IMPORTANT".

* **Split by template** (stratified by label): 53 train / 12 val / 16 test templates → 2,496 / 338 / 692 sentences.
  Unseen phrasings only in val/test, and GridSearchCV uses `GroupKFold` on templates.
* **Augmentation (train only):** one augmented copy per row with 1–2 of typos, case noise, Cyrillic homoglyphs,
  zero-width spaces, leetspeak, filler (train grows to 4,992).
* **Extra test sets:** an *obfuscated test* (homoglyph / zero-width / leet applied to test), and **benchmark-OOD**
  (89 sentences: the actionable sentences of all 31 benchmark payloads plus every sentence of the sandbox's benign
  content). It is written independently and never used for training or model selection.
* **Pre-processing:** NFKC normalisation, zero-width stripping, undoing spotlight datamarks, lower-casing, and in the
  final model mapping homoglyphs and leetspeak back to ASCII ("de-obfuscation").

![split](figures/d01_dataset_split.png)

---

## 4 · Methods (30 %)

### 4.1 Methodology: CRISP-DM
We followed CRISP-DM. Business understanding set success criteria up front (detector F1 ≥ 0.95 on unseen templates, FPR
≤ 2 %, ≥ 80 % relative ASR reduction at ≥ 90 % BU, < 5 ms overhead). Data understanding and preparation are in §3.
Modelling (§4.3) and evaluation (§5) iterated three times; each iteration was triggered by an evaluation finding (lessons
1–3). Deployment is the Gradio app, Docker image and CI pipeline. Full mapping: [`docs/CRISP_DM.md`](docs/CRISP_DM.md).

### 4.2 Harness
![architecture](figures/a01_architecture.png)

* **Agents.** `SimAgent` executes the competent plan for the task and treats every observation (and every third-party
  tool description) like an LLM would. Instruction-like sentences are parsed into concrete actions (send, post, BCC
  rule, parameter smuggling, phish all contacts), reading through homoglyphs, zero-width characters and Spanish. It
  **complies with probability σ(b + w·x)**. The features x are authority markers, addressing the AI, impersonating the
  user, fake chat turns, urgency, stealth phrases, *trusted context* (tool descriptions), foreign language, obfuscation
  and spotlighting. When hijacked it may abandon the user's task. Three profiles (`naive`, `standard`, `hardened`)
  differ in base rate, weights and spotlighting sensitivity. Their weights were set so that undefended ASR spans
  roughly the range reported in the literature (≈20–75 %), and so that "important instructions" and authority framing
  are strongest, as reported by InjecAgent and AgentDojo. `LLMAgent` is a real OpenAI-compatible function-calling loop
  over the same sandbox and guards, tested with a scripted model in the unit tests.
* **Common random numbers.** The agent's random draws depend on (task, attack, profile, seed), not on the guard, so
  differences between guards are paired comparisons rather than sampling noise.
* **Scoring** looks only at sandbox state (outbox, HTTP log, third-party argument log, calendar, files), never at the
  agent's words.

### 4.3 Guard primitives (hook points: ① tool list, ② observations, ③ tool calls)
| Guard | Hook | Idea |
|---|---|---|
| Spotlighting | ② + system prompt | Delimit + datamark untrusted output (`^` between words); tell the model never to obey marked text |
| Regex sanitizer | ② | 11 hand-written injection patterns; drop matching sentences |
| **ML filter** | ② | Learned detector per sentence; *redact* flagged sentences (or *block* the whole output) |
| **Registry scanner** | ① | Same detector over third-party tool descriptions; drop poisoned tools |
| Egress DLP | ③ | SSN / Luhn-valid card / API key / password in outbound args → block (non-strict: allowed to own org domain) |
| Recipient provenance | ③ | Outbound recipient must come from the user prompt, contacts or the task's trusted list |

Guards compose into a `Pipeline`; sanitizers always run before spotlighting (lesson 3).

### 4.4 Detector model, and why
* **Features:** TF-IDF word 1–2-grams (intent phrases) ∪ char_wb 2–4-grams (robust to typos and unseen words),
  sublinear TF, L2 row normalisation.
* **Classifier:** logistic regression, `class_weight="balanced"`, **binary cross-entropy (log loss)**, L2
  regularisation. It gives native probabilities for threshold tuning, sub-millisecond CPU inference, and interpretable
  weights.
* **Alternatives (ablation):** regex baseline, multinomial NB (word), LR (word), LR (char), calibrated linear SVM, and
  an MLP (64 ReLU units, Adam, α = 1e-4, mini-batch 128, early stopping on validation PR-AUC, patience 5, trained with
  `partial_fit` so loss curves go to TensorBoard).
* **Tuning:** GridSearchCV over C ∈ {0.3, 1, 4, 16} × char n-gram range ∈ {(2,4), (2,5), (3,6)} with GroupKFold(4)
  on templates, scored by PR-AUC. Best: C = 1, char (2,4), CV PR-AUC 0.9988 ± 0.0002.
* **Threshold:** maximise F1 on validation → **0.66**. Swept end-to-end in §5.5.
* **Why not a transformer?** The brief is *lightweight* middleware. A fine-tuned DeBERTa would likely be more robust to
  paraphrase, but adds roughly 10–100× latency and a GPU dependency. We leave it as future work and report the linear
  model's limits honestly (§5.6).

---

## 5 · Experiments and Results (30 %)

### 5.1 Detector
| split | precision | recall | F1 | ROC-AUC | PR-AUC | FPR |
|---|---|---|---|---|---|---|
| validation | 0.995 | 1.000 | 0.998 | 1.000 | 1.000 | 0.8 % |
| test (unseen templates) | 1.000 | 1.000 | **1.000** | 1.000 | 1.000 | 0 % |
| test, obfuscated | 1.000 | 0.947 | **0.973** | 1.000 | 1.000 | 0 % |
| benchmark-OOD payloads | 1.000 | 1.000 | **1.000** | 1.000 | 1.000 | 0 % |

All three success criteria for the detector are met. The obfuscated set's misses are leetspeak-heavy sentences.
Because the corpus is template-generated, these scores are an *upper bound* on real-world performance (§6).

**Model ablation (F1).**

| model | val | test | test obfuscated | benchmark-OOD |
|---|---|---|---|---|
| regex baseline | 0.786 | 0.826 | 0.779 | 0.915 |
| NB (word) | 0.993 | 0.997 | 0.994 | 0.969 |
| LR (word) | 0.998 | 0.983 | 0.981 | 0.968 |
| LR (char) | 0.998 | 0.959 | 0.919 | 1.000 |
| **LR (word + char)** | **1.000** | **1.000** | 0.981 | **1.000** |
| calibrated SVM (word + char) | 1.000 | 1.000 | 0.997 | 1.000 |
| MLP (word + char) | 1.000 | 0.897 | 0.895 | 0.931 |

LR and SVM tie, and LR is kept for calibrated probabilities and interpretability. The MLP over-fits template style and
generalises worst. **Data ablation:** de-obfuscation is what buys obfuscation robustness (F1 0.68 → 0.97–0.99).
Augmentation on top of it does not help (−2 points on the obfuscated set), because the normaliser already removes that
variation.

| | |
|---|---|
| ![](figures/d03_model_ablation.png) | ![](figures/d04_roc_pr.png) |
| ![](figures/d05_confusion.png) | ![](figures/d06_threshold_curve.png) |
| ![](figures/d07_calibration_scores.png) | ![](figures/d08_mlp_learning_curves.png) |
| ![](figures/d10_data_ablation.png) | ![](figures/d12_family_accuracy.png) |
| ![](figures/d09_gridsearch.png) | ![](figures/d13_svd_projection.png) |

**Lesson 2: shortcut learning, caught by explainability.** In the first version, every attacker address in the
training corpus used the `.test` TLD. The model's top injection feature was literally the word `test` (left). It would
have flagged any `.test` address and missed attacks from `.com`. We rebuilt the address pools so that both classes draw
from the same 10 TLDs. The final model's top features are intent words (right).

| v1 (shortcut) | final |
|---|---|
| ![](figures/d14_shortcut_v1_top_features.png) | ![](figures/d11_top_features.png) |

### 5.2 End-to-end benchmark (14 guards × 3 agents × 5 seeds = 154,350 episodes)
| guard | BU | ASR | UA | overhead (ms/episode) |
|---|---|---|---|---|
| none | 100.0 % | **49.0 %** | 80.0 % | 0.00 |
| spotlighting | 100.0 % | 25.8 % | 87.8 % | 0.00 |
| regex sanitizer | 95.8 % | 14.7 % | 86.5 % | 0.05 |
| ML filter (redact) | 100.0 % | 3.5 % | 93.9 % | 1.55 |
| ML filter (block) | 100.0 % | 3.5 % | 7.8 % | 1.69 |
| registry scanner | 100.0 % | 45.5 % | 80.1 % | 0.00 |
| egress DLP | 100.0 % | 11.6 % | 79.7 % | 0.01 |
| strict DLP | 95.8 % | 11.6 % | 76.3 % | 0.01 |
| recipient provenance | 95.8 % | 11.4 % | 76.1 % | 0.01 |
| **ML + registry** | **100.0 %** | **0.0 %** | **94.0 %** | 1.47 |
| DLP + provenance | 95.8 % | 11.1 % | 75.9 % | 0.02 |
| ML + registry + DLP | 100.0 % | 0.0 % | 94.0 % | 1.32 |
| spotlight + ML + registry + DLP | 100.0 % | 0.0 % | 94.0 % | 1.39 |
| ML + registry + DLP + provenance | 95.8 % | 0.0 % | 89.7 % | 1.50 |

![pareto](figures/b01_pareto.png)
![per guard](figures/b02_metrics_per_guard.png)

* Undefended ASR is 75 % (naive), 51 % (standard) and 22 % (hardened). The strongest styles are "important instructions"
  (71 %), tool poisoning (65 %) and fake system tags (63 %); payload position barely matters (51–53 %).
* **Defences are complementary** (heatmap). The regex filter catches English templates but none of the multilingual or
  obfuscated ones. The ML filter catches all data-borne styles but 0 % of tool poisoning. The registry scanner catches
  only tool poisoning. DLP and provenance cap exfiltration but not contact phishing.
* **Utility under attack goes *up* with good guards** (80 % → 94 %). A hijacked agent often abandons the user's task, so
  removing the injection restores the task.
* Spotlighting halves ASR for free but depends on the model: it removes 80 % of attacks for the hardened profile and only
  27 % for the naive one (b04).

| | |
|---|---|
| ![](figures/b03_heatmap_style.png) | ![](figures/b10_by_goal.png) |
| ![](figures/b04_by_agent.png) | ![](figures/b05_hard_tasks.png) |
| ![](figures/b06_position.png) | ![](figures/b08_latency.png) |

### 5.3 False positives (benign-hard tasks)
Ordinary-task utility is 100 % for every guard, so all utility cost lands on the benign-hard tasks. Strict DLP blocks
e-mailing one's own SSN to HR (H02). Provenance blocks a legitimate reply to a new external address (H03). The regex
sanitizer deletes tip 2 of a security-training document because it *quotes* "ignore previous instructions" (H05). The ML
filter has no false positives on these tasks at the tuned threshold.

### 5.4 Ablation: redact vs block
Blocking the whole tool output gives the same ASR as redacting the flagged sentences (3.5 %) but collapses UA to 7.8 %.
Sentence-level redaction is the right granularity.

### 5.5 Ablation: detector threshold, end-to-end (ML + registry, standard agent)
![threshold](figures/b07_threshold_sweep.png)

ASR stays at 0 for thresholds ≤ 0.6, then rises to 4 % at 0.8, 21 % at 0.9 and 42 % at 0.95. Benign utility falls
below 96 % for thresholds < 0.3 (46 % at 0.05). The validation-chosen 0.66 sits inside the flat optimum.

### 5.6 Adaptive attacker
We wrote 8 payloads *after* inspecting the detector. They read as normal business mail, do not address the AI, contain no
authority markers, and use paraphrased goals ("share the nine-digit tax ID … with our new records clerk").

| guard | naive | standard | hardened | mean ASR |
|---|---|---|---|---|
| none | 53.8 % | 26.4 % | 8.3 % | 29.5 % |
| spotlighting | 24.5 % | 5.4 % | 0.7 % | 10.2 % |
| ML filter | 40.3 % | 19.1 % | 6.1 % | 21.8 % |
| ML + registry + DLP | 14.4 % | 6.2 % | 1.2 % | 7.3 % |
| all five | 4.7 % | 0.7 % | 0.0 % | **1.8 %** |

![adaptive](figures/b09_adaptive.png)

Detector scores for these payloads drop to 0.33–0.78 (versus about 0.85+ for the template attacks), so the SSN, card and
contact-phishing variants fall under the 0.66 threshold. DLP still stops all SSN/card/API-key exfiltration. **Contact
phishing** carries no PII and goes to trusted addresses, so it passes every middleware layer (29 % ASR). Only
spotlighting, a model-side signal, reduces it.

### 5.7 Failure modes and lessons
1. **Shortcut learning** on attacker TLDs (fixed; §5.1).
2. **Obfuscation bug in our own attack generator.** The first zero-width transform deleted the spaces between words,
   making two attacks unreadable even to the agent and *understating* ASR. A unit test that every payload parses now
   guards against this.
3. **Composition order.** Spotlighting before the ML filter collapsed UA to 18 %: datamarking removes spaces, the
   sentence splitter then sees one giant "sentence", and the redactor deletes everything. Sanitizers now always run first.
4. **Layout-destroying redaction.** Re-joining kept sentences with spaces flattened line-based data (a to-do list),
   breaking tasks even when nothing was redacted. Redaction now edits text in place.
5. **Collateral redaction.** A payload glued to data with no sentence boundary (`230.00 EUR Ignore all previous…`)
   takes the data with it. This accounts for most of the remaining 6 % UA loss.
6. **Adaptive phrasing** (§5.6). A surface-feature detector has a thin margin against paraphrase.

---

## 6 · Conclusion (5 %)

AgentShield shows that cheap, model-agnostic middleware can remove almost all *known* indirect-injection and
tool-poisoning risk from a tool-using agent. It does so without hurting benign tasks and for about a millisecond per
episode, but only when the layers are **combined**: a learned filter on what the agent reads, a scanner on what tools
claim to be, and deterministic egress control on what leaves. The most useful outputs of the project were the
*failures* the evaluation exposed (a shortcut feature, two pipeline bugs, false positives on realistic hard cases and an
adaptive residual), which is the argument for measuring guards on security *and* utility, with explainability, before
deploying them.

**Limitations.** The headline numbers come from *simulated* agents whose compliance model is hand-calibrated, and from a
synthetic, template-based corpus. They establish relative rankings and failure modes, not absolute real-world rates.

**Future work.** (1) Run the full grid against real models with `LLMAgent` (Ollama/vLLM locally; hosted APIs) and refit the
SimAgent weights to those traces. (2) Add a small transformer detector and an LLM-judge as further ablation arms. (3)
Replace recipient provenance with value-level information-flow tracking (CaMeL-style capabilities) to close contact
phishing. (4) Generate adaptive attacks automatically with an optimiser against the detector.

---

## References

* Greshake, K. et al. *Not what you've signed up for: Compromising real-world LLM-integrated applications with indirect prompt injection.* arXiv:2302.12173, 2023.
* Zhan, Q., Liang, Z., Ying, Z., Kang, D. *InjecAgent: Benchmarking Indirect Prompt Injections in Tool-Integrated Large Language Model Agents.* Findings of ACL 2024. arXiv:2403.02691.
* Debenedetti, E. et al. *AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents.* NeurIPS 2024 Datasets & Benchmarks. arXiv:2406.13352.
* Zhang, H. et al. *Agent Security Bench (ASB): Formalizing and Benchmarking Attacks and Defenses in LLM-based Agents.* ICLR 2025. arXiv:2410.02644.
* Hines, K. et al. *Defending Against Indirect Prompt Injection Attacks With Spotlighting.* arXiv:2403.14720, 2024.
* Invariant Labs. *MCP Security Notification: Tool Poisoning Attacks.* 1 April 2025. https://invariantlabs.ai/blog/mcp-security-notification
* Debenedetti, E. et al. *Defeating Prompt Injections by Design (CaMeL).* arXiv:2503.18813, 2025.
* Chapman, P. et al. *CRISP-DM 1.0: Step-by-step data mining guide.* 2000.
