# GARDEN: One Reward for a Whole Task Family
### A Short Story Review
 
**Course:** CMPE 297 Emerging Technologies in AI/ML
**Author:** Archana Shivashankar
**Date:** November 2026
 
---
 
## 📄 Paper
 
**Title:** GARDEN: Generalist Autonomous Reward Design Through Evidence Navigation for Cooperative Multi-Agent Reinforcement Learning
**Author:** Dogan Urgun (Karabuk University)
**Status:** arXiv preprint, submitted 27 October 2026
**arXiv:** https://arxiv.org/abs/2610.37926
**Author's code:** https://github.com/DoganUrgun/GARDEN
 
---
 
## 🔗 Deliverables
 
| Deliverable | Link |
|---|---|
| 📰 Medium Article | [ADD MEDIUM LINK](https://medium.com/@archana.shivashankar/stop-rewriting-the-reward-how-garden-engineers-one-reward-for-a-whole-family-of-multi-agent-tasks-b4bee7beb70e) |
| 🎞️ Slide Deck | [GARDEN_slides.pptx]([slides/GARDEN_slides.pptx](https://docs.google.com/presentation/d/1bkMwe93_HuzOCOEVNiIJp3useXBfblYWeaqve9Ypssc/edit?usp=sharing)) |
| 🎬 Video | [ADD VIDEO LINK](https://drive.google.com/file/d/1YKmgAeZpiLU4NTn2849dAIGLblPteCoR/view?usp=sharing) |
 
---
 
## 📌 Paper Summary
 
Reward design is a recurring cost in cooperative multi-agent reinforcement learning, because hand-written shaping often has to be redone when the environment or team changes. GARDEN gives this work to an LLM reward engineer, which chooses what evidence to investigate and writes one reward program for a family of related scenarios. A fixed rule selects one of six candidates, and its source is frozen before new policies are trained from scratch on scenarios concealed during design. On those unseen scenarios, Overcooked returns rose 58.2% and 52.5% over the default rewards, and mean SMAX win rate rose from 51.0% to 89.9%. What transfers is the reward, not a trained policy.
 
---
 
## 📊 Key Results
 
Held-out performance, as mean ± standard error over 10 matched policy seeds:
 
| Scenario | Metric | Native shaping | GARDEN | Gain |
|---|---|---|---|---|
| Forced Coordination (Overcooked) | Task return, % of native | 100.0 ± 3.4 | 158.2 ± 6.8 | +58.2% |
| Counter Circuit (Overcooked) | Task return, % of native | 100.0 ± 4.3 | 152.5 ± 15.8 | +52.5% |
| 10m vs 11m (SMAX) | Win rate, % | 27.3 ± 0.96 | 96.1 ± 0.90 | +68.8 pp |
| SMACv2 10 units (SMAX) | Win rate, % | 74.6 ± 1.80 | 83.6 ± 0.86 | +9.0 pp |
 
Comparison of reward designers on SMAX:
 
| Method | 10m vs 11m (%) | SMACv2 10 units (%) | Mean (%) | Model calls | Input tokens (M) |
|---|---:|---:|---:|---:|---:|
| Native shaping | 27.3 | 74.6 | 51.0 | none | none |
| Eureka-inspired reflection | 87.6 | 70.8 | 79.2 | 18 | 3.3 |
| Fixed diagnostics | 91.2 | 77.1 | 84.2 | 18 | 3.5 |
| GARDEN | 96.1 | 83.6 | 89.9 | 155 | 15.0 |
 
---
 
## 📚 Key Concepts
 
| Concept | Description |
|---|---|
| Task family | Scenarios with shared task meaning and mechanics, but different layout, team size or unit composition |
| Reward program | Deterministic executable function that outputs per-agent shaping values and bounded episode memory |
| Evidence navigation | The LLM chooses which code and training evidence to inspect, and writes its own analyses |
| Learning probe | Private full training run that tests a draft reward, with at most two per candidate |
| Mechanical selection | Fixed score across development scenarios, computed on task reward, with no LLM vote |
| Reward transfer | Fresh policies train with the frozen reward on held-out scenarios; no trained weights move |
 
---
 
## 💭 My Take
 
GARDEN's evaluation discipline is its strongest feature, but one search per condition leaves repeatability open. Fixed diagnostics reached 33.2 of GARDEN's 38.9-point mean SMAX gain, about 85%, using 18 model calls rather than 155 (my calculation from Table V). The paper also compares evidence access, reward history and inference effort jointly, so the gap cannot be credited to a single factor.
 
---
 
## 📁 Repository Structure
 
```
.
├── README.md
├── slides/
│   └── GARDEN_slides.pptx
└── figures/
    ├── fig1_pipeline.png
    ├── fig2_scenarios.png
    ├── fig3_heldout_results.png
    ├── fig4_design_methods.png
    └── fig5_cost.png
```
 
Figures are my own, drawn from the paper's Tables II, IV and V.
 
---
 
## 📖 References
 
- Urgun, D. (2026). GARDEN: Generalist Autonomous Reward Design Through Evidence Navigation for Cooperative Multi-Agent Reinforcement Learning. arXiv:2610.37926.
- Urgun, D., & Gungor, G. (2026). Large Language Model Guided Incentive Aware Reward Design for Cooperative Multi-Agent Reinforcement Learning. arXiv:2603.24324.
- Abboud, E., & Gal, O. (2026). ARMS: Automatic Reward Shaping for Sparse-Reward Multi-Agent Reinforcement Learning. arXiv:2605.23562.
- Li, M., Tan, R., & Wang, R. (2026). Beyond scripted search: Sample-efficient reward discovery via agentic black-box optimization. arXiv:2609.32394.
- Wei, D., et al. (2026). An automated reinforcement learning reward design framework with large language model for cooperative platoon coordination. IEEE Trans. Intell. Transp. Syst., 27(7), 8252–8269.
- Ma, Y. J., et al. (2024). Eureka: Human-level reward design via coding large language models. ICLR.
- Rutherford, A., et al. (2024). JaxMARL: Multi-agent RL environments and algorithms in JAX. NeurIPS.
 
