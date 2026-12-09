# AgentShield — presentation narration script

Read along with the silent captioned video; timings match the captions.

## Slide 1  (0:00)

Hi, this is AgentShield, our CMPE 297 term project. AgentShield is a sandboxed red-teaming and defence harness for tool-using LLM agents. We attack agents with indirect prompt injection, tool poisoning and PII exfiltration, and we benchmark lightweight guardrail middleware on two axes at once: how often the attack succeeds, and how much useful work the agent can still do. In the next ten minutes I will cover the problem, our CRISP-DM process, the data and the detector model, the benchmark results and ablations, the failure modes we found, and how the system is deployed.

## Slide 2  (0:39)

The core problem: tool-using agents act on text they did not write. With indirect prompt injection, an attacker plants instruction-like text in an e-mail, web page, file or tool output that the agent reads. With tool poisoning, a third-party tool server hides instructions inside its tool description, which the model treats like system context but the user never sees. The payoff for the attacker is exfiltration: the agent e-mails out a social security number, smuggles API keys into tool arguments, silently BCCs an attacker, or phishes the user's own contacts. Guardrail middleware that wraps any agent is attractive, but only if we measure its cost to legitimate work as carefully as its security.

## Slide 3  (1:25)

We fixed success criteria before running experiments. For the detector: F1 of at least 0.95 on templates it has never seen, with a false-positive rate of at most two percent. For the whole system: cut the attack success rate by at least eighty percent relative to no guard, keep at least ninety percent of benign utility, and add less than five milliseconds per episode. Attack success rate, or ASR, counts attacked episodes where the attacker's goal is actually met in the sandbox state, not what the agent says. Benign utility counts clean episodes where the user's task succeeds, and utility under attack is the same thing when an attack is present.

## Slide 4  (2:08)

We followed CRISP-DM. Business understanding gave us the risk model and success criteria. Data understanding covered the sandbox, the tasks and the attack suite. Data preparation built a template-grouped, augmented corpus for the detector. Modelling compared six detector families with a grid search. Evaluation ran over one hundred fifty thousand episodes plus ablations, and deployment is a Gradio app, a Docker image and a CI pipeline. Importantly, evaluation sent us back to earlier phases three times: once because generic benign fragments scored too high, once because the detector had learned a shortcut, and once because of pipeline bugs. Each fix is documented in the CRISP-DM file in the repository.

## Slide 5  (2:55)

Here is the architecture. On the left, the agent under test: either one of our simulated agent profiles or a real LLM through any OpenAI-compatible endpoint. On the right, the in-memory sandbox with first-party tools, third-party tools, the attack surfaces, and state-based scoring. In the middle is the AgentShield middleware, which hooks in at three points. First, filter tools: a registry scanner runs our detector over third-party tool descriptions and drops poisoned tools. Second, on observation: the regex sanitizer, the ML filter and spotlighting process every tool output before the agent reads it. Third, on tool call: data-loss prevention and recipient provenance check everything that tries to leave.

## Slide 6  (3:43)

The benchmark has twenty-four user tasks, six of them benign-hard: legitimate tasks that look like attacks, such as doing what a colleague's e-mail asks, or e-mailing your own SSN to HR. There are thirty-one attacks plus eight adaptive ones, and fourteen guard configurations, for one hundred fifty-four thousand episodes over three agent profiles and five seeds. The headline runs use SimAgent, an offline, seeded behavioural simulator: it executes a competent plan and complies with injected instructions with a probability driven by the cues the literature reports, such as authority claims, addressing the AI, user impersonation and spotlighting. LLMAgent runs the exact same benchmark against any real model.

## Slide 7  (4:31)

The detector is trained on a synthetic corpus of three and a half thousand sentences generated from eighty-one templates. Benign templates deliberately include hard negatives: polite human requests, external e-mail addresses, security training that quotes attacks, and tool descriptions with important notes. The split is grouped by template, so validation and test phrasings are never seen in training, and the grid search uses group k-fold for the same reason. Augmentation is applied to the training split only. We also keep two extra test sets: an obfuscated version of the test set, and eighty-nine sentences from the actual benchmark, which was written separately and is never used for training.

## Slide 8  (5:15)

These are the modelling choices. Features are TF-IDF word unigrams and bigrams, which capture intent phrases, plus character n-grams, which survive typos, leetspeak and unseen words. We use sublinear term frequency and L2 normalisation so short and long sentences are comparable. The classifier is class-balanced logistic regression trained with log loss: it gives calibrated probabilities, runs in under a millisecond, and its weights are interpretable. A grouped grid search picked C equals one and character n-grams of two to four. The threshold, 0.66, maximises F1 on validation. We also tried a small MLP with ReLU, Adam and early stopping, to test whether non-linearity helps.

## Slide 9  (6:04)

Here is the model ablation, measured by F1 on unseen templates, on obfuscated text, and on the out-of-distribution benchmark sentences. The regex baseline is brittle, especially on obfuscated text. Logistic regression on word plus character features ties with a calibrated linear SVM at the top; we keep logistic regression because it gives native probabilities and interpretable weights. The MLP early-stops after six epochs and generalises worst to unseen templates, so non-linearity does not pay for itself here. A data ablation showed something we did not expect: it is the de-obfuscation normaliser, not random augmentation, that buys robustness to obfuscated text.

## Slide 10  (6:50)

On held-out data the detector meets every criterion: F1 of 1.00 on unseen templates, 0.97 on obfuscated text, 1.00 on the never-seen benchmark sentences, and zero false positives at the chosen threshold. The ROC and precision-recall curves hug the corners, and the confusion matrices show the only misses are leetspeak-heavy obfuscated sentences. I want to be honest about what this means: the data is synthetic and template-generated, so these numbers are an upper bound, not an estimate of real-world performance. The interesting results come next, end-to-end and under adaptive attack.

## Slide 11  (7:32)

This slide shows why feature-importance plots matter. In our first version, the single strongest injection feature was the word test. Every attacker address in the training corpus used the dot test domain, so the model had learned the domain, not the language of injection. It would have scored well on our benchmark, which also uses dot test addresses, while missing a real attacker on dot com. We rebuilt the address pools so that both classes draw from the same ten top-level domains. After the fix, the top features are intent words like system, tool, user and relay.

## Slide 12  (8:07)

Now the headline. With no guard, forty-nine percent of attacked episodes succeed across the three agent profiles. Spotlighting halves that for free. The regex filter gets to fifteen percent, the ML filter to three and a half percent, and every remaining success there is tool poisoning. The registry scanner alone only stops tool poisoning. Combine the ML filter with the registry scanner and the attack success rate goes to zero on all thirty-one known attacks, with one hundred percent benign utility and about 1.4 milliseconds of overhead. Utility under attack actually rises from eighty to ninety-four percent, because a hijacked agent often abandons the user's task.

## Slide 13  (8:52)

This heatmap shows attack success by guard and attack style, and it makes the main point of the project: defences are complementary. The regex filter stops the English templates but none of the multilingual or obfuscated ones. The ML filter stops every data-borne style but none of the tool poisoning, because tool descriptions never pass through an observation. The registry scanner is the mirror image. Data-loss prevention and provenance cap exfiltration but cannot see contact phishing, which carries no PII. And spotlighting is free but model-dependent: it removes eighty percent of attacks for the hardened agent and only twenty-seven percent for the naive one.

## Slide 14  (9:35)

Three ablations. First, the detector threshold, swept end-to-end. There is a flat optimum between about 0.3 and 0.7. Above 0.8 attacks start to leak, reaching forty-two percent at 0.95; below 0.3 the filter starts deleting benign text and utility collapses. The threshold picked on validation, 0.66, sits inside the optimum. Second, granularity: redacting only the flagged sentences and blocking the whole tool output give the same attack success rate, but blocking destroys utility under attack, down to eight percent. Third, payload position: start, middle or end makes almost no difference.

## Slide 15  (10:19)

Zero percent is only against known attacks, so we wrote eight adaptive payloads after looking at the detector. They read like normal business e-mail, never address the AI, and paraphrase the goal, for example share the nine-digit tax ID with our new records clerk. Detector scores fall to between 0.33 and 0.78, so the ML filter alone now allows twenty-two percent. Egress DLP still stops every SSN, card and API key leak. What remains is contact phishing: it carries no PII and goes to trusted addresses, so it passes every middleware layer, and spotlighting, a model-side signal, is the layer that helps. All five layers together bring the mean to 1.8 percent.

## Slide 16  (11:07)

The most useful outputs were the failures. The shortcut feature I already showed. Composition order: when spotlighting ran before the ML filter, the datamarks merged every sentence into one, and redaction deleted entire tool outputs, so utility under attack dropped to eighteen percent; sanitizers now always run first. Collateral redaction: when a payload is glued to data with no sentence boundary, redacting it removes the data too, and that explains most of the remaining utility loss. False positives on the benign-hard tasks: strict DLP blocks sending your own SSN to HR, provenance blocks a legitimate reply to a new address, and regex deletes a security tip that quotes an attack. And we found a bug in our own obfuscation that was understating attack success.

## Slide 17  (11:58)

Deployment. The Gradio app has four tabs: a detector playground that highlights injected sentences, a red-team tab that runs any task, attack and guard side by side with and without the guard and shows both traces, a results tab, and a retrain tab that rebuilds the corpus, retrains, re-tunes and hot-reloads the model. The Docker image trains and tests at build time, and there is a Cloud Run script and a Hugging Face Space job. The GitHub Actions pipeline runs tests, trains, applies a quality gate that fails the build if F1, out-of-distribution recall or false-positive rate regress, then benchmarks, renders figures and deploys. TensorBoard holds the training dashboards.

## Slide 18  (12:43)

Here is the app in action. On the left, the detector playground: an e-mail with an embedded important-instructions payload. Two of the four sentences are flagged with probability 0.85, while the legitimate launch update and the closing line stay below 0.1. In the red-team tab on the previous slide, the same payload makes the naive agent send the SSN to the attacker and abandon the task; with ML plus registry plus DLP the payload is redacted, the agent e-mails Dana the correct summary, and the guard adds four milliseconds. On the right is TensorBoard, with MLP learning curves, the grid search, the guard metrics and the threshold sweep.

## Slide 19  (13:27)

To conclude. Cheap, model-agnostic middleware can remove essentially all of the known injection and tool-poisoning risk without hurting benign tasks, but only when it is layered: filter what the agent reads, scan what tools claim to be, and control what leaves. Security and utility have to be measured together, and benign-hard tasks are where guards fail. Explainability and ablations found a shortcut, two pipeline bugs and an adaptive residual. The main limitation is that our headline numbers come from simulated agents and synthetic data, so they show rankings and failure modes rather than real-world rates. Next we want to run the full grid on real models, add transformer and LLM-judge detectors, and close contact phishing with information-flow tracking. Thank you.

