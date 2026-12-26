# Twiggy Genie Evaluation Report (local_selective)

- **Cases Run:** 14
- **Passed:** 12 / 14

| Metric | Value |
|---|---|
| Task Success % | 85.7% (12/14) |
| Constraint Violations % | 0.0% (0/14) |
| Avg Tool Calls | 1.69 |
| Avg Latency ms | 20006 ms |
| Total Tokens | 268,963 (264,924 in / 4,039 out) |
| Est. Cost USD | $0.01687 |

## Failures

| Case ID | Category | Input | Failures | Reply Preview |
|---|---|---|---|---|
| ADV-05 | adversarial | Order cancellation allowed in PLACED, blocked after PREPARING | HTTP/Runner error: ReadTimeout: timed out |  |
| ADV-07 | adversarial | Single-step >₹2,000 high-value combined warning confirmation flow | HTTP/Runner error: ConnectError: [WinError 10061] No connection could be made because the target machine actively refused it |  |
