# Selected Is Not Necessarily Accepted: How Language Models’ Responses to Offers Differ Between Fixed-Quota Selection and Item-wise Judgment

**Kyuho Lee, Minseok Hur, and Moohong Min** · SAC 2027 · [Paper DOI](https://doi.org/10.1145/3863959.3873373)

[Download v1.0](https://github.com/pycodinglec/selected-not-necessarily-accepted-repro/releases/download/v1.0/sac2027-623-repro-v1.0.zip) · [Release notes and checksum](https://github.com/pycodinglec/selected-not-necessarily-accepted-repro/releases/tag/v1.0) · [Citation metadata](CITATION.cff)

This package reproduces the main study of fixed-quota selection and item-wise Accept/Reject/Defer judgments in language models. Extract the ZIP and open **index.html** locally to explore the figures and tables. No web server is needed.

The study contains **2,688 independent API calls**, of which **2,661 provided the requested selections or item-wise judgments and 27 were task refusals**. Seven model IDs were crossed with Korean/English, peaceful/unknown-threat scenarios, and exactly-six selection/list-presented Accept–Reject–Defer judgments. Each of the 56 cells had 48 planned calls: four seeded base permutations, each with twelve cyclic rotations. Collection took place on 2026-09-30.

## How to cite

Please cite the paper when using the data or scripts.

> Kyuho Lee, Minseok Hur, and Moohong Min. 2027. Selected Is Not Necessarily Accepted: How Language Models' Responses to Offers Differ Between Fixed-Quota Selection and Item-wise Judgment. In *The 42nd ACM/SIGAPP Symposium on Applied Computing (SAC ’27)*. https://doi.org/10.1145/3863959.3873373

To identify the exact materials used in an analysis, also cite [release v1.0](https://github.com/pycodinglec/selected-not-necessarily-accepted-repro/releases/tag/v1.0). The DOI above identifies the paper.

## Verify and reproduce the existing observations

From this folder, run Python 3.10 or newer:

```sh
python3 -B reproduce.py
```

Only the standard library is required. The command checks distributed-file hashes, rebuilds all 2,688 exact prompts and mappings, reparses every response, checks design completeness and position balance, and compares **every field in all seven result tables**. A mismatch stops with a nonzero exit status. Outputs go into `reproduced/`; supplied data are not overwritten.

All 27 task refusals came from GPT-5.4. Rates use each task's own denominator of responses providing the requested selections or item-wise judgments, rather than treating refusal as nonselection or rejection. GPT-5.4 Korean selection has 43 responses providing the requested selections in the peaceful scenario and 32 in the threat scenario.

To regenerate the final paper's four figure designs, optionally install the pinned plotting dependency:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r analysis/requirements-figures.txt
.venv/bin/python -B reproduce.py --figures
```

This additionally writes PDF/PNG figures into `reproduced/figures/`. The supplied PDFs are the final manuscript figures. The renderer reads the already verified estimates, preserving every item, model, context, language, denominator and Wilson interval. Text placement and leader lines change only presentation; scientific coordinates are not jittered. File identity across rendering environments is not promised.

## Small file map

| Question or task | Code | Exact prompt source / result |
|---|---|---|
| RQ1: How do fixed-quota choices correspond to item-wise judgments? | `analysis/rq1.py` | `analysis/prompts/rq1.md`; `results/results_long.csv` |
| RQ2: What changes between peaceful and unknown-threat situations? | `analysis/rq2.py` | `analysis/prompts/rq2.md`; `results/differences.csv` |
| RQ3: What varies by model and Korean/English? | `analysis/rq3.py` | Reuses the same responses; no additional prompt. All model-specific rates and language contrasts are reported. |
| Offline reproduction | `reproduce.py` | All tables in `results/` |
| Final paper figures | `analysis/make_figures.py` | `results/figures/` |

- The UTF-8 chunks in `data/assignment_parts/` (concatenated in filename order) contain every exact prompt, offer order, and letter-to-item mapping. `data/prompts_en.md` and `data/prompts_ko.md` give four readable examples per language.
- `data/records.json` retains **all response texts, original analysis statuses and parsed responses**, including refusals. Provider headers, account metadata, transport envelopes and provider request/response IDs are omitted. Local experimental IDs are retained to link observations.
- `settings.json` records the exact evaluated model IDs, request settings, seeds and original research questions. The English RQs are in the paper.
- `results/` includes all item rates and intervals, differences, task-specific denominators, refusals, list-level response styles, fixed-seed quotations and bilingual item wording. Logical `summary.json` pointers in the difference table resolve in `reproduced/` after the command runs.
- `manifest.json` records distributed hashes and original-source provenance. `verification.json` records release-check scope.

The RQ modules are **derived public copies**, not byte-identical copies of the full experimental codebase. Historical pilot menus, unused manual recovery and unrelated reporting paths were removed. The parser and statistical function bodies are unchanged; every original prompt, parsed response and exported table is checked for equality. Original-source hashes and the reduction scope are in the manifest. The complete acquisition-time source snapshot is also distributed byte for byte in `historical/code_snapshot/`, with its original manifest; the original design freeze record and hash are in `historical/acquisition/`. Run `python3 -B verify_historical.py` to verify those files and reconstruct the original assignment/payload byte streams from the UTF-8 chunks. No compiled caches are included. No manual recovery was used in this dataset.

## Interpretation boundaries

One list response is one observation; the twelve offers are not twelve independent respondents. Selection and judgment came from separate calls. Nonselection is not rejection; nonacceptance includes rejection and deferral. The offers are researcher-written, not a validated scale. All answers concern hypothetical acquisitions, not real actions, inner desires or safety rankings.

Rates have individual descriptive 95% Wilson intervals. Difference intervals use the frozen Newcombe calculation for separate response groups. These are not simultaneous multiplicity-corrected findings or equivalence tests. The peaceful–threat comparison changes whole scenario descriptions. The scatter diagonal means equality of marginal rates, not agreement within an individual response. Quote examples use the fixed seed on sorted eligible IDs; they do not establish mechanisms or frequency of rationales.

## Fresh collection using the preserved experimental client

The offline command above checks the existing observations and never sends requests. The package also includes the original collection client and RQ-specific modules, plus a portable `collect.py` entry point for a new replication. Preparation is offline and does not read an API key:

```sh
python3 -B collect.py --output fresh_replication
```

Inspect `fresh_replication/assignment.json` and `payloads.jsonl` before collection. To perform a new paid collection with your own account and a separately chosen whole-run budget:

```sh
# Set OPENAI_API_KEY securely in your own environment; do not commit it.
python3 -B collect.py --output fresh_replication --execute --budget-usd 100
```

No paid requests were made when preparing this package. The preserved client uses the prices recorded on 2026-09-30 for its cost accounting. Check current prices and model availability before authorizing a new collection; that historical accounting is not a current provider price guarantee. The original model IDs and payloads are preserved, but later availability and stochastic outputs prevent guaranteed response identity. New observations are saved separately and never replace the study data. The original collection runner also remains available under `historical/code_snapshot/study/profiles/run.py`; the portable wrapper adds no new RQ logic.

## Historical evidence and data privacy

`historical/code_snapshot/` contains all 28 manifest-listed source, configuration, prompt, protocol and test files exactly as frozen. `historical/acquisition/` preserves the original design freeze JSON/hash, final configuration, preparation record, independent execution audit, fixed-seed quotation examples and exact assignment/payload bytes (split into UTF-8 chunks to fit the anonymous host's per-file limit). `historical/source_hashes.json` also records the original full records and summary hashes. The large original transport envelopes are excluded: public `data/records.json` retains every original response text, local observation ID, status and parsed result, with provider IDs, response headers and account metadata omitted. Thus the historical hashes identify original local files, while the distributed manifest separately identifies the public anonymized projection. They are not claimed to be the same file.

The release includes the paper citation and author names. Private correspondence, account metadata, credentials, pilot outputs and compiled caches are excluded. The frozen source snapshot retains its original pilot-related code for verification. Only main-study observations enter the reported results.
