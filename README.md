# Marketing Budget Orchestration Agent

## Overview
Hybrid Python + LLM agent (gemini-3.5-flash-lite) for processing marketing budget allocation requests with strict policy compliance, temporal cutoff enforcement, and evidence-grounded rationales.

## Project Structure
- code/media_indexer.py: Analyzes and caches all 88 media files once upfront into code/media_cache.json.
- code/tools.py: Loads requests and enforces the as_of cutoff date.
- code/agent.py: Combines a deterministic Python baseline (_compute_baseline_allocation) for filtering, ROI ranking (net_value / total_spend_usd), and spend-cap math with Gemini for reasoning and final output.
- code/evaluator.py: Validates schema, grounding, citations, and policy/budget constraints.
- code/llm_client.py: Handles Gemini API calls and retry backoff for transient errors.
- code/main.py: Batch runner with per-case auto-save and resume support.
- code/evaluation/: Generated evaluation.md and usage_report.md.
- code/traces/: Saved execution traces.

## Approach & Key Fixes
- Hybrid Architecture: Moved strict filtering and greedy cap allocation into deterministic Python to prevent LLM overthinking while letting Gemini handle unstructured brief nuances and explanations.
- ROI-Based Sorting: Ranked net_value by profit per dollar spent (net_value / total_spend_usd) to achieve a 37/37 exact match on the official sample set.
- Grounding & Reliability: Added automatic retry/backoff for 503 errors, resume-from-checkpoint support, and re-ran 6 cases with generic evidence_refs to eliminate all failures.

## How to Run
1. Set your Gemini API key in a .env file in the project root.
2. Run the agent:
   python code/main.py --model gemini-3.5-flash-lite --delay 2

## Results
- Sample dataset: 37/37 exact match (0 mismatches)
- Scored dataset: 500/500 rows saved to output.csv (PASS=417 | WARN=83 | FAIL=0)
