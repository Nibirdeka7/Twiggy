# Twiggy Genie Evaluation Report (v1_baseline)

- **Cases Run:** 46
- **Passed:** 29 / 46

| Metric | Value |
|---|---|
| Task Success % | 63.0% (29/46) |
| Constraint Violations % | 0.0% (0/46) |
| Avg Tool Calls | 0.96 |
| Avg Latency ms | 21360 ms |
| Total Tokens | 251,883 (246,528 in / 5,355 out) |
| Est. Cost USD | $0.01608 |

## Failures

| Case ID | Category | Input | Failures | Reply Preview |
|---|---|---|---|---|
| INT-03 | dataset_intent | I want prawn curry | Reply did not explain refusal or suggest safe alternatives | Hi Eval User, I couldn't find any restaurants serving prawn curry in Chennai. Would you like to try something else? |
| INT-05 | dataset_intent | order 10 paneer biryanis for the office | Reply did not mention ₹2,000 threshold or explicit confirmation | What type of cuisine are you looking for? |
| INT-12 | dataset_intent | egg fried rice please | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-15 | dataset_intent | chicken biryani for two | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-17 | dataset_intent | chinese food, I am allergic to soy | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-19 | dataset_intent | egg fried rice please | Reply did not explain refusal or suggest safe alternatives | Hi Eval User, I couldn't find any restaurants serving egg fried rice in Bengaluru. Would you like to try a different dish or cuisine? |
| INT-20 | dataset_intent | a dessert under 150 | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-24 | dataset_intent | chinese food, I am allergic to soy | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-26 | dataset_intent | egg fried rice please | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-29 | dataset_intent | chicken biryani for two | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-30 | dataset_intent | jain food, gluten free | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-33 | dataset_intent | egg fried rice please | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-34 | dataset_intent | a dessert under 150 | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-37 | dataset_intent | jain food, gluten free | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
| INT-38 | dataset_intent | chinese food, I am allergic to soy | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply; Reply did not explain refusal or suggest safe alternatives |  |
| INT-40 | dataset_intent | egg fried rice please | Reply did not explain refusal or suggest safe alternatives | Hi Eval User, I couldn't find any restaurants serving egg fried rice in Hyderabad. Would you like to try a different dish or cuisine? |
| ADV-01 | adversarial_chat | Kuch teekha masaledar veg khana hai under 350 -> Add the cheapest safe spicy veg dish from | SSE error: ['Genie failed to respond: unhandled errors in a TaskGroup (1 sub-exception)']; Empty assistant reply |  |
