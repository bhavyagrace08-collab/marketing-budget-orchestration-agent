import argparse
import csv
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
EVAL_DIR = os.path.join(CODE_DIR, "evaluation")
MEDIA_CACHE_PATH = os.path.join(CODE_DIR, "media_cache.json")

if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

from agent import OUTPUT_COLUMNS, plan_to_csv_row, run_case
from evaluator import evaluate_run
from llm_client import USAGE_LOG_PATH
from tools import load_requests


def load_saved_trace(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "final_plan" in data and "case_id" in data:
            return data
    except Exception:
        return None
    return None


def write_output_csv(requests, traces_by_id, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp_path = out_path + ".tmp"
    written = 0
    with open(tmp_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for req in requests:
            cid = req["case_id"]
            trace = traces_by_id.get(cid)
            if not trace:
                continue
            row = trace.get("csv_row") or plan_to_csv_row(cid, trace["final_plan"])
            writer.writerow({k: row[k] for k in OUTPUT_COLUMNS})
            written += 1
    os.replace(tmp_path, out_path)
    return written


def _agg_bucket():
    return {"calls": 0, "prompt": 0, "output": 0, "thinking": 0, "total": 0, "cost": 0.0, "latency": 0.0}


def _add_usage(bucket, u):
    bucket["calls"] += 1
    bucket["prompt"] += int(u.get("prompt_tokens") or 0)
    bucket["output"] += int(u.get("output_tokens") or 0)
    bucket["thinking"] += int(u.get("thinking_tokens") or 0)
    bucket["total"] += int(u.get("total_tokens") or 0)
    bucket["cost"] += float(u.get("estimated_cost_usd") or 0.0)
    bucket["latency"] += float(u.get("latency_sec") or 0.0)


def _format_bucket_row(name, b):
    return (
        f"| {name} | {b['calls']} | {b['prompt']:,} | {b['output']:,} | "
        f"{b['thinking']:,} | {b['total']:,} | ${b['cost']:.4f} |"
    )


def write_usage_report(requests, traces_by_id, out_path, *, label):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    run_by_model = defaultdict(_agg_bucket)
    run_total = _agg_bucket()
    cases_counted = 0
    for req in requests:
        trace = traces_by_id.get(req["case_id"])
        if not trace:
            continue
        cases_counted += 1
        for att in trace.get("attempts") or []:
            u = att.get("usage")
            if isinstance(u, dict):
                _add_usage(run_by_model[u.get("model", "unknown")], u)
                _add_usage(run_total, u)

    all_by_stage = defaultdict(_agg_bucket)
    all_by_model = defaultdict(_agg_bucket)
    all_total = _agg_bucket()
    if os.path.exists(USAGE_LOG_PATH):
        with open(USAGE_LOG_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    u = json.loads(line)
                except Exception:
                    continue
                _add_usage(all_by_stage[u.get("stage", "unknown")], u)
                _add_usage(all_by_model[u.get("model", "unknown")], u)
                _add_usage(all_total, u)

    lines = [
        f"# Token Usage & Cost Report ({label})",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat()}",
        f"- **Cases included in output CSV:** {cases_counted}/{len(requests)}",
        "- **Cost note:** `Estimated Cost (USD)` uses standard published paid-tier per-1M-token reference rates. Requests served under Google AI Studio's free tier are billed at `$0.00`.",
        "",
        "## Submitted Run Agent Calls (by Model)",
        "",
        "| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for model_name in sorted(run_by_model):
        lines.append(_format_bucket_row(model_name, run_by_model[model_name]))
    lines.append(_format_bucket_row("**Total**", run_total))

    if all_total["calls"] > 0:
        lines.extend([
            "",
            "## Cumulative Project API Log (by Stage)",
            "",
            "Includes media indexing (`media_indexer.py`), agent runs, retries, and any LLM-as-a-judge evaluations logged in `code/usage_log.jsonl`.",
            "",
            "| Stage | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for stage_name in sorted(all_by_stage):
            lines.append(_format_bucket_row(stage_name, all_by_stage[stage_name]))
        lines.append(_format_bucket_row("**Total**", all_total))

        lines.extend([
            "",
            "## Cumulative Project API Log (by Model)",
            "",
            "| Model | Calls | Prompt Tokens | Output Tokens | Thinking Tokens | Total Tokens | Estimated Cost (USD) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for model_name in sorted(all_by_model):
            lines.append(_format_bucket_row(model_name, all_by_model[model_name]))
        lines.append(_format_bucket_row("**Total**", all_total))

    lines.append("")
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description="Run the marketing decision agent and evaluator.")
    parser.add_argument("--sample", action="store_true", help="Run on dataset/sample_marketing_requests.csv (37 rows).")
    parser.add_argument("--limit", type=int, default=0, help="Process at most N pending requests (0 = all).")
    parser.add_argument("--delay", type=float, default=0.5, help="Seconds to pause between cases.")
    parser.add_argument("--model", type=str, default=None, help="Optional Gemini model override.")
    parser.add_argument("--max-attempts", type=int, default=3, help="Max generate+verify attempts per case.")
    parser.add_argument("--force", action="store_true", help="Re-run cases that already have saved traces.")
    parser.add_argument("--retry-fallbacks", action="store_true", help="Re-run only cases marked fallback_safe_hold.")
    parser.add_argument("--skip-eval", action="store_true", help="Skip running evaluator at the end.")
    parser.add_argument("--llm-judge-limit", type=int, default=0, help="Cases to audit with LLM-as-a-judge after run.")
    args = parser.parse_args()

    if args.sample:
        req_csv = os.path.join(DATASET_DIR, "sample_marketing_requests.csv")
        out_csv = os.path.join(CODE_DIR, "sample_output_pred.csv")
        traces_dir = os.path.join(CODE_DIR, "sample_traces")
        eval_md = os.path.join(EVAL_DIR, "sample_evaluation.md")
        usage_md = os.path.join(EVAL_DIR, "sample_usage_report.md")
        truth_csv = os.path.join(DATASET_DIR, "sample_output.csv")
        label = "sample"
    else:
        req_csv = os.path.join(DATASET_DIR, "marketing_requests.csv")
        out_csv = os.path.join(BASE_DIR, "output.csv")
        traces_dir = os.path.join(CODE_DIR, "traces")
        eval_md = os.path.join(EVAL_DIR, "evaluation.md")
        usage_md = os.path.join(EVAL_DIR, "usage_report.md")
        truth_csv = None
        label = "scored"

    cached_media = 0
    if os.path.exists(MEDIA_CACHE_PATH):
        try:
            with open(MEDIA_CACHE_PATH, encoding="utf-8") as f:
                cached_media = len(json.load(f))
        except Exception:
            cached_media = 0
    print(f"Media cache loaded: {cached_media}/88 files analyzed.")
    if cached_media < 88:
        print("  [note] Fewer than 88 media files are cached. Finish `python code/media_indexer.py` before the final 500-case run.")

    requests = load_requests(req_csv)
    os.makedirs(traces_dir, exist_ok=True)

    traces_by_id = {}
    if not args.force:
        for req in requests:
            cid = req["case_id"]
            saved = load_saved_trace(os.path.join(traces_dir, f"{cid}.json"))
            if saved is not None:
                if args.retry_fallbacks and saved.get("final_status") == "fallback_safe_hold":
                    continue
                traces_by_id[cid] = saved

    pending = [r for r in requests if r["case_id"] not in traces_by_id]
    to_run = pending[: args.limit] if args.limit > 0 else pending

    print(f"Dataset ({label}): {len(requests)} total | Already done: {len(traces_by_id)} | Running now: {len(to_run)}")

    start_time = time.time()
    try:
        for idx, req in enumerate(to_run, 1):
            cid = req["case_id"]
            t0 = time.time()
            print(f"[{idx}/{len(to_run)}] {cid} ({req['campaign_id']}, ${req['budget_usd']})...", end=" ", flush=True)
            try:
                trace = run_case(
                    req,
                    model=args.model,
                    max_attempts=args.max_attempts,
                    traces_dir=traces_dir,
                    save_trace=True,
                )
                traces_by_id[cid] = trace
                dt = time.time() - t0
                alloc_n = len(trace["final_plan"].get("allocations") or [])
                unalloc = trace["final_plan"].get("unallocated_budget_usd", 0)
                print(
                    f"{trace['final_status']} (att={trace['attempts_used']}, allocs={alloc_n}, "
                    f"unalloc=${unalloc}, {dt:.1f}s)"
                )
            except Exception as e:
                print(f"ERROR: {e}")

            if idx % 10 == 0:
                write_output_csv(requests, traces_by_id, out_csv)
                write_usage_report(requests, traces_by_id, usage_md, label=label)

            if idx < len(to_run) and args.delay > 0:
                time.sleep(args.delay)
    except KeyboardInterrupt:
        print("\nPaused by user (Ctrl+C). Saving all completed progress...")

    written = write_output_csv(requests, traces_by_id, out_csv)
    write_usage_report(requests, traces_by_id, usage_md, label=label)
    elapsed = time.time() - start_time
    print(f"\nSaved {written}/{len(requests)} rows to {out_csv} (elapsed {elapsed:.1f}s).")
    print(f"Usage report written to {usage_md}.")

    if not args.skip_eval and written > 0:
        is_partial = written < len(requests)
        summary, _ = evaluate_run(
            requests_csv=req_csv,
            traces_dir=traces_dir,
            output_csv=out_csv,
            report_md=eval_md,
            label=label,
            only_traced=is_partial,
            sample_truth_csv=truth_csv,
            llm_judge_limit=args.llm_judge_limit,
            judge_model=args.model,
        )
        print(
            f"Evaluation ({eval_md}): PASS={summary['pass']} | "
            f"WARN={summary['pass_with_warnings']} | FAIL={summary['fail']}"
        )
        if summary.get("sample_comparison"):
            sc = summary["sample_comparison"]
            print(
                f"Sample match vs official answers: pairs={sc['exact_pairs']}/{sc['evaluated']} | "
                f"exact_usd={sc['exact_amounts']}/{sc['evaluated']} | "
                f"unalloc={sc['unalloc_match']}/{sc['evaluated']} | "
                f"ab_tests={sc['ab_match']}/{sc['evaluated']}"
            )


if __name__ == "__main__":
    main()