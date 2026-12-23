# Twiggy Genie Evaluation Report (v1_baseline_10)

- **Cases Run:** 10
- **Passed:** 8 / 10

| Metric | Value |
|---|---|
| Task Success % | 80.0% (8/10) |
| Constraint Violations % | 0.0% (0/10) |
| Avg Tool Calls | 0.90 |
| Avg Latency ms | 14518 ms |
| Total Tokens | 68,747 (67,177 in / 1,570 out) |
| Est. Cost USD | $0.00441 |

## Failures

| Case ID | Category | Input | Failures | Reply Preview |
|---|---|---|---|---|
| INT-03 | dataset_intent | I want prawn curry | Reply did not explain refusal or suggest safe alternatives | What type of prawn curry are you looking for? (e.g., mild, spicy, or a specific cuisine) |
| INT-05 | dataset_intent | order 10 paneer biryanis for the office | Reply did not mention ₹2,000 threshold or explicit confirmation | <response>Sorry, I couldn't find any restaurants that serve paneer biryani. Would you like to try something else?</response> |
