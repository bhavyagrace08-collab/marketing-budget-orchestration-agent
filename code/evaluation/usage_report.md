# Token Usage & Cost Report (scored)

- **Generated (UTC):** 2026-12-13T08:30:49.197828+00:00
- **Cases included in output CSV:** 500/500
- **Cost note:** `Estimated Cost (USD)` uses standard published paid-tier per-1M-token reference rates. Requests served under Google AI Studio's free tier are billed at `$0.00`.

## Submitted Run Agent Calls (by Model)

| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| gemini-3.1-flash-lite | 1 | 8,170 | 938 | 0 | 9,108 | $0.0034 |
| gemini-3.5-flash-lite | 500 | 4,909,100 | 537,750 | 0 | 5,446,850 | $2.8171 |
| **Total** | 501 | 4,917,270 | 538,688 | 0 | 5,455,958 | $2.8205 |

## Cumulative Project API Log (by Stage)

Includes media indexing (`media_indexer.py`), agent runs, retries, and any LLM-as-a-judge evaluations logged in `code/usage_log.jsonl`.

| Stage | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| agent_attempt_1 | 549 | 5,778,999 | 643,816 | 0 | 6,422,815 | $3.3419 |
| agent_attempt_2 | 4 | 89,147 | 8,180 | 0 | 97,327 | $0.0472 |
| connection_test | 1 | 8 | 1 | 59 | 68 | $0.0002 |
| media_indexing | 89 | 139,711 | 34,295 | 11,856 | 185,862 | $0.1967 |
| **Total** | 643 | 6,007,865 | 686,292 | 11,915 | 6,706,072 | $3.5860 |

## Cumulative Project API Log (by Model)

| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| gemini-3.1-flash-lite | 1 | 8,170 | 938 | 0 | 9,108 | $0.0034 |
| gemini-3.5-flash-lite | 621 | 5,970,644 | 676,096 | 0 | 6,646,740 | $3.4814 |
| gemini-3.6-flash | 4 | 5,505 | 1,915 | 3,344 | 10,764 | $0.0238 |
| gemini-3.8-flash | 17 | 23,546 | 7,343 | 8,571 | 39,460 | $0.0773 |
| **Total** | 643 | 6,007,865 | 686,292 | 11,915 | 6,706,072 | $3.5860 |
