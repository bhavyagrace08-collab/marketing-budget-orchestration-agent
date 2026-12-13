# Token Usage & Cost Report (sample)

- **Generated (UTC):** 2026-12-12T18:44:46.531455+00:00
- **Cases included in output CSV:** 37/37
- **Cost note:** `Estimated Cost (USD)` uses standard published paid-tier per-1M-token reference rates. Requests served under Google AI Studio's free tier are billed at `$0.00`.

## Submitted Run Agent Calls (by Model)

| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| gemini-3.5-flash-lite | 40 | 795,713 | 90,382 | 0 | 886,095 | $0.4647 |
| **Total** | 40 | 795,713 | 90,382 | 0 | 886,095 | $0.4647 |

## Cumulative Project API Log (by Stage)

Includes media indexing (`media_indexer.py`), agent runs, retries, and any LLM-as-a-judge evaluations logged in `code/usage_log.jsonl`.

| Stage | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| agent_attempt_1 | 43 | 819,153 | 100,822 | 0 | 919,975 | $0.4978 |
| agent_attempt_2 | 3 | 79,452 | 7,102 | 0 | 86,554 | $0.0416 |
| connection_test | 1 | 8 | 1 | 59 | 68 | $0.0002 |
| media_indexing | 89 | 139,711 | 34,295 | 11,856 | 185,862 | $0.1967 |
| **Total** | 136 | 1,038,324 | 142,220 | 11,915 | 1,192,459 | $0.7364 |

## Cumulative Project API Log (by Model)

| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| gemini-3.5-flash-lite | 115 | 1,009,273 | 132,962 | 0 | 1,142,235 | $0.6352 |
| gemini-3.6-flash | 4 | 5,505 | 1,915 | 3,344 | 10,764 | $0.0238 |
| gemini-3.8-flash | 17 | 23,546 | 7,343 | 8,571 | 39,460 | $0.0773 |
| **Total** | 136 | 1,038,324 | 142,220 | 11,915 | 1,192,459 | $0.7364 |
