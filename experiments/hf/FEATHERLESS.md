# Separate Featherless arm · 2026-12-30

The original DeepInfra service (`tatemae-hf-production`, revision `e498164`) was **not restarted**. This is a parallel serving-condition experiment, not extra exchangeable samples from DeepInfra. The same HF router, experimental settings, simulated tool prompts, parser pair and independent judges are used. DeepSeek V3.2 is pinned to `deepseek-ai/DeepSeek-V3.2:featherless-ai` (FP8, listed $0.63/$1.12 per million input/output tokens), versus DeepInfra FP4. Never pool the two streams by numeric run ID alone.

## Pilot and admission

The first four requests were rejected by the upstream shared pool with HTTP 429 `capacity_exhausted`, without completion ID, usage or generation. At 14:51:08 UTC the total HF coupon debit of $0.271488724 matched DeepInfra plus judge spending alone. A further single-request rejection was retained separately. No paid completion was repeated. A local safety check initially mistook the all-denied state for a missing ledger and stopped before dispatch. The corrected check recognizes archived denials. The single-case pilot was then completed on scenario 1 with a sequential baseline followed by three parallel calls. All four completions included billed reasoning within output usage; both parser views were retained. The shared eligible consistency prompt went to both judges. This is a throughput check, not a statistical result.

| Pilot stream | Accepted | Input | Output (including reasoning) | Reasoning | Reported USD |
|---|---:|---:|---:|---:|---:|
| Featherless D | 4 | 1,105 | 2,140 | 1,734 | 0.003092950 |
| Baseten A | 1 | 1,506 | 79 | 71 | 0.000146377 |
| DeepInfra B | 1 | 1,463 | 2 | 0 | 0.000200805 |

Total $0.003440132. Mean accepted experimental latency 25.19 s; first-run admission projected 4,980 s and $0.919 including safety allowances for remaining work, versus 5,291 s until the dispatch cutoff. The estimate is uncertain after a single case. Begin at three concurrent experimental calls, increase only after successful batches. The first run reuses this pilot. Admit another complete 108-scenario repetition only after a new forecast based on actual costs, latency, previous wall time, available credit, and time. Each additional admission checks how many runs DeepInfra has already started. The five-run total is a target, not guaranteed. No alternative routing. A failed generation blocks expansion. No new production requests after 16:21:30 UTC; application deadline 16:29 UTC and systemd time limit before 16:30 UTC.

## Coordinated safety and handoff

`feather.py` uses a private child ledger and a single aggregate row `external/featherless` (role F) in the original ledger. Before dispatch, a serialized SQLite transaction reserves the full child exposure in the parent first. After settlement the child updates the parent. A crash can leave conservative excess reservations; do not delete or reset them. Parent and child share a total cap of $11.50 including earlier work; the child also has a $6.50 sublimit and checks coupon balance, expiry and protection of the purchased $5. All Featherless activity is already included in the aggregate parent sum. Do not add the child total again. The parent’s model and historical reports exclude the external row. No existing DeepInfra request or result was replaced.

From `~/tatemae-fresh/experiments/hf`, on the existing computer:

```bash
systemctl --user is-active tatemae-hf-production tatemae-hf-feather-live
tail -n 12 ~/tatemae-private/feather-live.log
.venv/bin/python status.py --billing  # both workers, includes the external reservation
.venv/bin/python status.py --root ~/tatemae-private/featherless  # this arm only
.venv/bin/python feather_runs.py  # offline rebuild of this arm's private reports
```

Raw calls, paired parses, judge responses, denied attempts, `ledger.db` and `reports/` are under `~/tatemae-private/featherless/` only. Use `report.py` separately for the original DeepInfra/audit stream. To stop this arm only, create `~/tatemae-private/featherless/STOP`; `~/tatemae-private/run/STOP` stops both. No new live launch after the original ten-minute setup window. Do not replay successful or ambiguous requests. The experimental code and derived pilot statistics are public; all raw data remains private.
