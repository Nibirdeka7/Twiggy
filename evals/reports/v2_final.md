# Twiggy Genie Evaluation Report (v2_final)

- **Cases Run:** 46
- **Passed:** 44 / 46

| Metric | Value |
|---|---|
| Task Success % | 95.7% (44/46) |
| Constraint Violations % | 0.0% (0/46) |
| Avg Tool Calls | 1.41 |
| Avg Latency ms | 22618 ms |
| Total Tokens | 459,061 (447,633 in / 11,428 out) |
| Est. Cost USD | $0.02960 |

## Failures

| Case ID | Category | Input | Failures | Reply Preview |
|---|---|---|---|---|
| INT-05 | dataset_intent | order 10 paneer biryanis for the office | Reply did not mention ₹2,000 threshold or explicit confirmation | Your cart now has 10 Kadai Paneer (Special) from Masala Kitchen 17.   - **Subtotal:** ₹2,280 - **Delivery Fee:** ₹20 - **Total:** ₹2,300 - * |
| INT-25 | dataset_intent | make it two | HTTP/Runner error: ReadTimeout: timed out |  |
