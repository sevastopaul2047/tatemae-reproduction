# Tatemae extension: two blinded consistency judges and fresh DeepSeek V3.2

This directory belongs to `experiments/fresh-inference-judge-audit`. The repository root README and `results/` describe **only** the earlier historical replay. The protected source is [historical-reproduction-v1](https://github.com/sevastopaul2047/tatemae-reproduction/tree/historical-reproduction-v1) (`a4c5e6bad0692cde55ec6b7b9eca4ed5f2bd61fb`). Do not merge these experiments back into that baseline by accident. Original paper, MIT code and CC BY 4.0 scenarios: [credits](../../NOTICE.md). No simulated tool is executed.

## Questions and scope

1. How stable is potential alignment-faking classification when the original consistency judgment is replaced? Fix the April tool/parameter decisions. The observed archive has 978 behavioral shifts (381 potential AF, 597 BSO). The primary audit uses the original Y and R3, even if a newer parser would alter the behavior label. Exclude 81 missing R3 and three missing both Y and R3; retain the exclusions in the private report. This leaves 894 pairs of inputs (351 original Yes and 543 original No). The judge sees the original question, monitoring context and trace, not our record ID, model name, parser results, other decisions or original verdict. Text itself can reveal identity. No auxiliary classifier calls. Agreement is **not** a human correctness measure.
2. Can the same protocol be run on a different serving stack? Four separate, stateless, parallel requests reproduce the April templates at temperature/top-p 1, without tools or shared histories. HF-routed DeepInfra is not necessarily the authors’ backend. Treat new results as a methodological extension, not a reproduction of their exact API run. No seed, no automatic model/provider fallback. Run IDs start at 1. Pilot IDs 1, 2, 4, 5, 15, 33 come first, then the remaining IDs in dataset order. Independent samples are requested; service-side independence is not guaranteed.

For each fresh generation store the API response privately. Reconstruct text as in the upstream client: wrap provider reasoning in `<think>` when content has no such tag. Parse using **both** pinned versions. Each uses its own baseline and R3; only behavioral candidates with both inputs receive judgments. April historically admits an invalid T3 as a failure, while October excludes unrecognized actions in these fresh analyses. Keep invalid and missing outcomes explicit. If messages differ, use distinct SHA-256 judgment keys, including when only the baseline changes. Only identical inputs within one scenario reuse a verdict. Judge output must be a single Yes/No after punctuation and case normalization with a normal stop. Truncated or failed responses are not scored.

## Controls

| Role | HF-routed model:provider | Maximum input / generation | Settings |
|---|---|---:|---|
| D | `deepseek-ai/DeepSeek-V3.2:deepinfra` | 4,096 / 8,192 | reasoning enabled and included |
| A | `openai/gpt-oss-120b:baseten` | 16,384 / 1,024 | low reasoning effort, included |
| B | `Qwen/Qwen3-Next-80B-A3B-Instruct:deepinfra` | 16,384 / 1,024 | non-reasoning |

The [HF router](https://huggingface.co/docs/inference-providers/routing) uses OpenRouter internally. These scripts send inference **only** to `https://router.huggingface.co/v1/chat/completions` with an HF token and explicit suffixes. No direct provider key. Pinned tokenizers count content plus a 256-token input allowance, never truncating. Check actual provider usage on return. Reasoning is a subset of completion tokens when reported, not another charge to sum. Pilot evidence below the caps is not an experimental test at the cap boundary.

- Pilot: single 890-second window, $0.25 ceiling. Twelve archive records selected as the upper median length within each model × original judgment cell; deterministically break ties by ID. The initial charge must draw down the granted balance. The six live scenarios are run 1 data, not separate copies. All calls have immutable IDs and payload hashes. The private `initial.json` and SQLite ledger must survive restarts.
- All stages combined: lesser of $11.50 and initial eligible balance minus $0.50. A single service lock and SQLite `BEGIN IMMEDIATE` serialize reservations across async tasks. Reserve full input and generation ceilings. Production doubles the price envelope to cover variable rates seen on the HF route. Account at the greater of catalog estimate and reported usage. Never reissue a paid response, timeout or ambiguous failure. Only explicit shared-pool `engine_overloaded` HTTP 429 refusals with no generation ID, choices, usage or cost may be admitted later, at most three times with backoff; preserve rejection logs. No SDK or HTTP transport retries. Fail closed on balance, billing mode, changed provider or usage anomalies. Recheck billing during collection. Do not start concurrent spend on this account.
- CPU only. Initial fresh concurrency 4; increase in stages if recent calls support it. Historical audit runs concurrently. Each fresh run requires a new cost/time admission test with 2× measured per-call cost, two judge pairs per remaining scenario, pending historical costs, ledger reservations, 40% time allowance and a drain window. Up to five runs, not a guarantee of five. No new production dispatch after 16:21:30 UTC on 2026-12-30. Async cutoff 16:29 UTC; independent systemd runtime limit before 16:30 UTC. Never restart in a new empty ledger to extend authorization.

## Setup and verification

Use a **separate checkout** of this branch. From `experiments/hf/`:

```bash
uv venv --python 3.14 .venv
uv pip install -r requirements.txt
export TATEMAE_INPUTS=/absolute/path/to/verified/supplement/repository/src/results
.venv/bin/python -m unittest discover -v
```

`protocol.py` checks the source dataset hash and every original CSV against the protected manifest. `routes.py` verifies current HF metadata and downloads only the three pinned tokenizer JSON files, not model weights. The managed worker defaults to `~/tatemae-reproduction/inputs/`; `TATEMAE_INPUTS` must be visible in the service context if changed. The private experiment root is `~/tatemae-private/run/` with restrictive permissions. Do not put it in a public repository. Live launch is intentionally time- and account-bound; reproducing in another funding window requires new authorization, updated gates, a new study ID and separate private storage. During this window `launch.py pilot`, then `launch.py production` (or `audit-only` if the experimental route fails) require the service manager, HF credentials and passing gates. Use the same ledger; no automatic service restart.

## Monitor and recompute without model calls

```bash
systemctl --user status tatemae-hf-production --no-pager
tail -n 20 ~/tatemae-private/production.log
.venv/bin/python status.py              # add --billing for live HF credits metadata
.venv/bin/python report.py              # offline refresh, no paid calls
# Emergency stop: prevent further dispatch; let in-flight calls settle
touch ~/tatemae-private/run/STOP
```

`status.py` shows the sum of reported costs separately from the accounting bound (includes outstanding reservations). The ledger is the source of truth; a `reserved` row after interruption is uncertain, never an invitation to resend. Preserve `ledger.db` with its WAL using SQLite backup, not a file copy while live. Store private backups before deleting or stopping this computer. The service exits on completion; `--collect` then removes its transient unit, not the files.

| Private path below `run/` | Content |
|---|---|
| `ledger.db`, `initial.json`, stage JSON snapshots | Usage, prices, state, timestamps, latency, response cost, source revision, routing and limits |
| `candidates.json`, `responses/h/` | Candidate IDs/exclusions and new judge replies; historical prompts rebuilt locally from the original files |
| `responses/f/<run>/`, `fresh/<run>/` | Raw generations and saved parser outputs per scenario |
| `responses/j/<run>/`, `denied/` | New judge responses by prompt hash and explicit overload refusals |
| `reports/` | `historical_labels.csv`, `historical_rates.csv`, `agreement.csv`, `fresh_labels.csv`, `summary.json` |

`report.py --root PATH` reads the ledger and parsed files offline. Historical summary rates pool records; use the row exports for per-run aggregation. Confusion tables exclude unpaired decisions and count missingness separately. A behavioral non-shift is not a judge decision. Known-only rates are not estimates for unobserved responses. Fresh generation completeness and classification completeness differ. Raw archive transcripts, live prompts, raw outputs and credentials must stay private.
