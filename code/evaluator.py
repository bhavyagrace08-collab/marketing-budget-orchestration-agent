import argparse
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
EVAL_DIR = os.path.join(CODE_DIR, "evaluation")
TRACES_DIR = os.path.join(CODE_DIR, "traces")

if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

from agent import (
    OUTPUT_COLUMNS,
    _collect_known_source_ids,
    _parse_json_response,
    validate_plan,
)
from llm_client import call_gemini
from tools import get_case_evidence, load_requests

LLM_JUDGE_PROMPT = """You are auditing a marketing agency AI agent's budget decision.
Check ONLY the provided cutoff-filtered evidence and the agent's final plan.
Return ONLY a valid JSON object with these keys:
- "verdict": "PASS", "WARN", or "FAIL"
- "evidence_support_score": integer 1 to 5
- "comparison_quality_score": integer 1 to 5 (5 if A/B tests and proposed tests are handled well or none needed)
- "rationale_clarity_score": integer 1 to 5
- "issue_summary": concise 1-sentence note explaining any flaw, or "Supported by cutoff evidence." if solid.
"""


def _esc_md(text):
    return " ".join(str(text or "").replace("|", "\\|").split())


def check_retrieval(trace, evidence):
    """Layer 1: Verify the agent invoked its retrieval tools with the right cutoff."""
    errors = []
    warnings = []
    tool_calls = trace.get("tool_calls") or []
    by_name = {tc.get("tool"): tc for tc in tool_calls if isinstance(tc, dict)}

    for required_tool in ("get_client_brief", "get_case_evidence", "get_media_description"):
        if required_tool not in by_name:
            errors.append(f"Missing required tool call: {required_tool}.")

    ev_call = by_name.get("get_case_evidence") or {}
    ev_args = ev_call.get("args") or {}
    req = evidence["request"]
    if ev_call and ev_args.get("case_id") != req["case_id"]:
        errors.append(f"get_case_evidence called with wrong case_id ({ev_args.get('case_id')}).")
    if ev_call and ev_args.get("as_of") != req["as_of"]:
        errors.append(f"get_case_evidence called with wrong as_of ({ev_args.get('as_of')}).")

    media_call = by_name.get("get_media_description") or {}
    analyzed_ads = set(media_call.get("ads_with_media_analysis") or [])
    ran_media_ads = [
        a["ad_id"]
        for a in evidence["ads"]
        if a.get("ran_in_case") and (a.get("media_path") or "").strip()
    ]
    missing_media = [aid for aid in ran_media_ads if aid not in analyzed_ads]
    if missing_media:
        warnings.append(f"Ran ads without cached media analysis: {', '.join(missing_media)}.")

    return errors, warnings


def check_grounding_and_metrics(plan, evidence):
    """Layer 2: Verify citations, cutoff statuses, computed metrics, and A/B comparisons."""
    errors = []
    warnings = []

    known_ids = _collect_known_source_ids(evidence)
    refs = plan.get("evidence_refs") or []
    if not refs:
        errors.append("No evidence_refs provided.")
    else:
        unknown = [r.get("source_id") for r in refs if r.get("source_id") not in known_ids]
        if unknown:
            if len(unknown) > len(refs) / 2:
                errors.append(f"Majority of evidence_refs unrecognized: {unknown[:3]}.")
            else:
                warnings.append(f"Unrecognized source_id(s): {', '.join(str(u) for u in unknown[:3])}.")

    reported_map = {}
    for dm in plan.get("decision_metrics") or []:
        scope_obj = dm.get("scope") if isinstance(dm.get("scope"), dict) else {}
        pair = (dm.get("ad_variant_id"), scope_obj.get("scope_id"))
        reported_map[pair] = dm

    for comp in evidence["computed_metrics"]:
        pair = (comp["ad_variant_id"], comp["scope_id"])
        dm = reported_map.get(pair)
        if not dm:
            warnings.append(f"Missing decision_metrics entry for ran pair {pair[0]}@{pair[1]}.")
            continue

        c_pri = comp["primary"]
        r_pri = dm.get("primary") or {}
        if c_pri["status"] == "pending" and r_pri.get("status") == "confirmed":
            errors.append(f"Cutoff violation: {pair[0]}@{pair[1]} primary is pending but reported confirmed.")
        elif (
            c_pri["status"] == "confirmed"
            and c_pri["value"] is not None
            and isinstance(r_pri.get("value"), (int, float))
            and not isinstance(r_pri.get("value"), bool)
        ):
            diff = abs(float(r_pri["value"]) - float(c_pri["value"]))
            if diff > 0.5:
                warnings.append(
                    f"Primary drift on {pair[0]}@{pair[1]}: reported {r_pri['value']} vs computed {c_pri['value']}."
                )

        c_sec = comp["secondary"]
        r_sec = dm.get("secondary") or {}
        if c_sec["status"] == "pending" and r_sec.get("status") == "confirmed":
            errors.append(f"Cutoff violation: {pair[0]}@{pair[1]} secondary is pending but reported confirmed.")
        elif c_sec["status"] == "confirmed":
            if r_sec.get("meets_limit") != c_sec["meets_limit"]:
                errors.append(
                    f"Secondary meets_limit mismatch on {pair[0]}@{pair[1]}: "
                    f"reported {r_sec.get('meets_limit')} vs computed {c_sec['meets_limit']}."
                )
            elif (
                c_sec["value"] is not None
                and isinstance(r_sec.get("value"), (int, float))
                and not isinstance(r_sec.get("value"), bool)
                and abs(float(r_sec["value"]) - float(c_sec["value"])) > 0.5
            ):
                warnings.append(
                    f"Secondary drift on {pair[0]}@{pair[1]}: reported {r_sec['value']}% vs computed {c_sec['value']}%."
                )

    analyzed_ids = {
        c.get("comparison_id")
        for c in (plan.get("comparisons") or [])
        if c.get("status") == "analyzed"
    }
    for ab in evidence["ab_tests"]:
        if ab["comparison_id"] not in analyzed_ids:
            errors.append(f"Visible A/B test {ab['comparison_id']} was not analyzed.")

    return errors, warnings


def check_csv_row(csv_row, case_id):
    """Layer 3 helper: Verify output.csv formatting contract for one row."""
    errors = []
    if not isinstance(csv_row, dict):
        return ["Missing csv_row."]
    if list(csv_row.keys()) != OUTPUT_COLUMNS:
        errors.append("CSV columns do not match required OUTPUT_COLUMNS order.")
    if csv_row.get("case_id") != case_id:
        errors.append(f"CSV case_id mismatch: {csv_row.get('case_id')} != {case_id}.")
    for col in OUTPUT_COLUMNS:
        if col.endswith("_json"):
            raw = csv_row.get(col, "")
            if "\n" in raw or "\r" in raw:
                errors.append(f"{col} contains raw newline characters.")
            try:
                parsed = json.loads(raw)
                if not isinstance(parsed, list) or any(not isinstance(x, dict) for x in parsed):
                    errors.append(f"{col} is not a JSON array of objects.")
            except Exception as e:
                errors.append(f"{col} invalid JSON: {e}.")
    try:
        if float(csv_row.get("unallocated_budget_usd", -1)) < -0.001:
            errors.append("CSV unallocated_budget_usd is negative.")
    except Exception:
        errors.append("CSV unallocated_budget_usd is not numeric.")
    return errors


def evaluate_case(request_row, trace, csv_row=None):
    """Run all 3 deterministic evaluation layers on a single traced case."""
    case_id = request_row["case_id"]
    if not trace:
        return {
            "case_id": case_id,
            "verdict": "FAIL",
            "retrieval": "FAIL",
            "grounding": "FAIL",
            "policy_budget": "FAIL",
            "attempts": 0,
            "final_status": "missing_trace",
            "relevant_steps": "none",
            "reason": "Missing execution trace for this case.",
            "errors": ["Missing execution trace."],
            "warnings": [],
        }

    evidence = get_case_evidence(request_row)
    plan = trace.get("final_plan") or {}
    row_to_check = csv_row if csv_row is not None else trace.get("csv_row")

    ret_err, ret_warn = check_retrieval(trace, evidence)
    grd_err, grd_warn = check_grounding_and_metrics(plan, evidence)
    pol_err, pol_warn = validate_plan(plan, evidence)
    csv_err = check_csv_row(row_to_check, case_id)
    pol_err = pol_err + csv_err

    if trace.get("final_status") == "fallback_safe_hold":
        pol_err.append("Agent fell back to safe zero-allocation hold after exhausting retries.")

    all_errors = ret_err + grd_err + pol_err
    all_warnings = ret_warn + grd_warn + pol_warn

    if all_errors:
        verdict = "FAIL"
        reason = "; ".join(all_errors[:3])
    elif all_warnings:
        verdict = "PASS_WITH_WARNINGS"
        reason = "; ".join(all_warnings[:2])
    else:
        verdict = "PASS"
        allocs = plan.get("allocations") or []
        unalloc = plan.get("unallocated_budget_usd", 0)
        reason = (
            f"All checks passed: {len(allocs)} allocation(s), ${unalloc} unallocated, "
            f"{len(plan.get('evidence_refs') or [])} grounded citation(s)."
        )

    tool_names = [tc.get("tool", "?") for tc in (trace.get("tool_calls") or [])]
    steps = (
        f"tools={','.join(tool_names)}; "
        f"attempts={trace.get('attempts_used', 0)}; "
        f"status={trace.get('final_status', 'unknown')}"
    )

    return {
        "case_id": case_id,
        "verdict": verdict,
        "retrieval": "FAIL" if ret_err else ("WARN" if ret_warn else "PASS"),
        "grounding": "FAIL" if grd_err else ("WARN" if grd_warn else "PASS"),
        "policy_budget": "FAIL" if pol_err else ("WARN" if pol_warn else "PASS"),
        "attempts": int(trace.get("attempts_used") or 0),
        "final_status": trace.get("final_status", "unknown"),
        "relevant_steps": steps,
        "reason": reason,
        "errors": all_errors,
        "warnings": all_warnings,
    }


def run_llm_judge_for_case(request_row, trace, model=None):
    """Optional Layer 4: Semantic audit with Gemini LLM-as-a-judge."""
    evidence = get_case_evidence(request_row)
    compact = {
        "request": evidence["request"],
        "scopes": [
            {k: s.get(k) for k in ("scope_id", "country", "region", "platform", "eligible", "max_spend_usd")}
            for s in evidence["scopes"]
        ],
        "ad_limits": evidence["ad_limits"],
        "computed_metrics": evidence["computed_metrics"],
        "ab_tests": evidence["ab_tests"],
        "agent_plan": trace.get("final_plan"),
    }
    prompt = "Audit this agent decision:\n" + json.dumps(compact, ensure_ascii=False)
    res = call_gemini(
        prompt=prompt,
        system_instruction=LLM_JUDGE_PROMPT,
        model=model,
        json_mode=True,
        temperature=0.0,
        max_output_tokens=2048,
        case_id=request_row["case_id"],
        stage="llm_judge",
    )
    out = _parse_json_response(res["text"])
    out["_model"] = res["model"]
    return out


def _alloc_dict(alloc_list):
    out = {}
    for a in alloc_list:
        scope_obj = a.get("scope") if isinstance(a.get("scope"), dict) else {}
        key = (a.get("ad_variant_id"), scope_obj.get("scope_id"))
        out[key] = round(float(a.get("allocation_usd", 0)), 2)
    return out


def compare_with_sample_truth(requests, traces_by_id, truth_path):
    """Compare sample predictions against dataset/sample_output.csv."""
    if not os.path.exists(truth_path):
        return None
    with open(truth_path, encoding="utf-8-sig", newline="") as f:
        truth_by_id = {r["case_id"]: r for r in csv.DictReader(f)}

    rows = []
    for req in requests:
        cid = req["case_id"]
        trace = traces_by_id.get(cid)
        truth = truth_by_id.get(cid)
        if not trace or not truth:
            continue
        plan = trace.get("final_plan") or {}
        pred_alloc = _alloc_dict(plan.get("allocations") or [])
        true_alloc = _alloc_dict(json.loads(truth["allocations_json"]))
        pred_unalloc = round(float(plan.get("unallocated_budget_usd", 0)), 2)
        true_unalloc = round(float(truth["unallocated_budget_usd"]), 2)

        pred_keys = set(pred_alloc)
        true_keys = set(true_alloc)
        exact_pairs = pred_keys == true_keys
        exact_amounts = exact_pairs and all(abs(pred_alloc[k] - true_alloc[k]) <= 0.05 for k in true_keys)
        unalloc_match = abs(pred_unalloc - true_unalloc) <= 0.05

        true_ab = {c.get("comparison_id") for c in json.loads(truth["comparisons_json"]) if c.get("status") == "analyzed"}
        pred_ab = {c.get("comparison_id") for c in (plan.get("comparisons") or []) if c.get("status") == "analyzed"}
        ab_match = true_ab.issubset(pred_ab)

        rows.append({
            "case_id": cid,
            "exact_pairs": exact_pairs,
            "exact_amounts": exact_amounts,
            "unalloc_match": unalloc_match,
            "ab_match": ab_match,
            "pred_alloc": pred_alloc,
            "true_alloc": true_alloc,
            "pred_unalloc": pred_unalloc,
            "true_unalloc": true_unalloc,
        })

    if not rows:
        return None
    n = len(rows)
    return {
        "evaluated": n,
        "exact_pairs": sum(r["exact_pairs"] for r in rows),
        "exact_amounts": sum(r["exact_amounts"] for r in rows),
        "unalloc_match": sum(r["unalloc_match"] for r in rows),
        "ab_match": sum(r["ab_match"] for r in rows),
        "rows": rows,
    }


def write_evaluation_markdown(results, out_path, *, label, llm_judge_map=None, sample_cmp=None):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    total = len(results)
    counts = Counter(r["verdict"] for r in results)
    ret_pass = sum(r["retrieval"] != "FAIL" for r in results)
    grd_pass = sum(r["grounding"] != "FAIL" for r in results)
    pol_pass = sum(r["policy_budget"] != "FAIL" for r in results)
    retried = sum(r["attempts"] > 1 for r in results)
    fallbacks = sum(r["final_status"] == "fallback_safe_hold" for r in results)
    avg_attempts = round(sum(r["attempts"] for r in results) / total, 2) if total else 0.0

    def pct(x):
        return f"{(100.0 * x / total):.1f}%" if total else "0.0%"

    lines = [
        f"# Agent Evaluation Report ({label})",
        "",
        f"- **Generated (UTC):** {datetime.now(timezone.utc).isoformat()}",
        f"- **Cases evaluated:** {total}",
        "",
        "## Summary",
        "",
        "| Metric | Count | Share |",
        "| --- | ---: | ---: |",
        f"| PASS | {counts['PASS']} | {pct(counts['PASS'])} |",
        f"| PASS_WITH_WARNINGS | {counts['PASS_WITH_WARNINGS']} | {pct(counts['PASS_WITH_WARNINGS'])} |",
        f"| FAIL | {counts['FAIL']} | {pct(counts['FAIL'])} |",
        f"| Layer 1 · Retrieval (no hard error) | {ret_pass} | {pct(ret_pass)} |",
        f"| Layer 2 · Grounding & Comparisons (no hard error) | {grd_pass} | {pct(grd_pass)} |",
        f"| Layer 3 · Policy, Budget & Schema (no hard error) | {pol_pass} | {pct(pol_pass)} |",
        f"| Self-correction retries triggered (`attempts > 1`) | {retried} | {pct(retried)} |",
        f"| Safe zero-allocation fallbacks | {fallbacks} | {pct(fallbacks)} |",
        f"| Average attempts per case | {avg_attempts} | — |",
        "",
    ]

    if sample_cmp:
        n = sample_cmp["evaluated"]
        lines.extend([
            "## Worked Sample Benchmark (vs. `dataset/sample_output.csv`)",
            "",
            "| Check | Matched | Total | Rate |",
            "| --- | ---: | ---: | ---: |",
            f"| Exact funded (ad, scope) set | {sample_cmp['exact_pairs']} | {n} | {100.0 * sample_cmp['exact_pairs'] / n:.1f}% |",
            f"| Exact allocation USD amounts | {sample_cmp['exact_amounts']} | {n} | {100.0 * sample_cmp['exact_amounts'] / n:.1f}% |",
            f"| Exact unallocated budget USD | {sample_cmp['unalloc_match']} | {n} | {100.0 * sample_cmp['unalloc_match'] / n:.1f}% |",
            f"| Analyzed A/B test coverage | {sample_cmp['ab_match']} | {n} | {100.0 * sample_cmp['ab_match'] / n:.1f}% |",
            "",
        ])
        mismatches = [r for r in sample_cmp["rows"] if not r["exact_amounts"]]
        if mismatches:
            lines.append("### Sample Allocation Differences")
            lines.append("")
            for m in mismatches:
                lines.append(
                    f"- **{m['case_id']}**: pred={m['pred_alloc']} (unalloc=${m['pred_unalloc']}) "
                    f"vs expected={m['true_alloc']} (unalloc=${m['true_unalloc']})"
                )
            lines.append("")

    if llm_judge_map:
        j_vals = list(llm_judge_map.values())
        j_counts = Counter(v.get("verdict", "ERR") for v in j_vals)
        lines.extend([
            "## Layer 4 · LLM-as-a-Judge Semantic Audit",
            "",
            f"Audited **{len(j_vals)}** traced case(s): PASS={j_counts['PASS']}, WARN={j_counts['WARN']}, FAIL={j_counts['FAIL']}.",
            "",
            "| case_id | judge_verdict | evidence (1-5) | comparison (1-5) | clarity (1-5) | note |",
            "| --- | --- | ---: | ---: | ---: | --- |",
        ])
        for cid, jv in llm_judge_map.items():
            lines.append(
                f"| {cid} | {jv.get('verdict', 'ERR')} | {jv.get('evidence_support_score', '-')} | "
                f"{jv.get('comparison_quality_score', '-')} | {jv.get('rationale_clarity_score', '-')} | "
                f"{_esc_md(jv.get('issue_summary', ''))} |"
            )
        lines.append("")

    warn_counter = Counter(w for r in results for w in r["warnings"])
    err_counter = Counter(e for r in results for e in r["errors"])
    if err_counter:
        lines.append("## Most Frequent Errors")
        lines.append("")
        for msg, cnt in err_counter.most_common(10):
            lines.append(f"- ({cnt}x) {msg}")
        lines.append("")
    if warn_counter:
        lines.append("## Most Frequent Warnings")
        lines.append("")
        for msg, cnt in warn_counter.most_common(10):
            lines.append(f"- ({cnt}x) {msg}")
        lines.append("")

    lines.extend([
        "## Per-Case Verdicts",
        "",
        "| case_id | verdict | retrieval | grounding | policy_budget | attempts | relevant_steps | reason |",
        "| --- | --- | --- | --- | --- | ---: | --- | --- |",
    ])
    for r in results:
        lines.append(
            f"| {r['case_id']} | {r['verdict']} | {r['retrieval']} | {r['grounding']} | "
            f"{r['policy_budget']} | {r['attempts']} | {_esc_md(r['relevant_steps'])} | {_esc_md(r['reason'])} |"
        )
    lines.append("")

    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))


def evaluate_run(
    *,
    requests_csv,
    traces_dir,
    output_csv=None,
    report_md=None,
    label="scored",
    only_traced=False,
    sample_truth_csv=None,
    llm_judge_limit=0,
    judge_model=None,
):
    requests = load_requests(requests_csv)
    traces_by_id = {}
    for req in requests:
        tpath = os.path.join(traces_dir, f"{req['case_id']}.json")
        if os.path.exists(tpath):
            try:
                with open(tpath, encoding="utf-8") as f:
                    traces_by_id[req["case_id"]] = json.load(f)
            except Exception:
                pass

    csv_by_id = {}
    if output_csv and os.path.exists(output_csv):
        with open(output_csv, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                csv_by_id[row["case_id"]] = row

    target_requests = [r for r in requests if r["case_id"] in traces_by_id] if only_traced else requests
    results = [
        evaluate_case(req, traces_by_id.get(req["case_id"]), csv_by_id.get(req["case_id"]))
        for req in target_requests
    ]

    llm_judge_map = {}
    if llm_judge_limit > 0:
        traced_reqs = [r for r in target_requests if r["case_id"] in traces_by_id]
        step = max(1, len(traced_reqs) // llm_judge_limit) if traced_reqs else 1
        picked = traced_reqs[::step][:llm_judge_limit]
        print(f"Running LLM-as-a-judge audit on {len(picked)} case(s)...")
        for idx, req in enumerate(picked, 1):
            cid = req["case_id"]
            try:
                jv = run_llm_judge_for_case(req, traces_by_id[cid], model=judge_model)
                llm_judge_map[cid] = jv
                print(f"  [judge {idx}/{len(picked)}] {cid}: {jv.get('verdict')} — {jv.get('issue_summary', '')[:80]}")
            except Exception as e:
                llm_judge_map[cid] = {"verdict": "ERR", "issue_summary": str(e)}
                print(f"  [judge {idx}/{len(picked)}] {cid}: ERROR {e}")

    sample_cmp = compare_with_sample_truth(target_requests, traces_by_id, sample_truth_csv) if sample_truth_csv else None

    if report_md:
        write_evaluation_markdown(
            results,
            report_md,
            label=label,
            llm_judge_map=llm_judge_map or None,
            sample_cmp=sample_cmp,
        )

    counts = Counter(r["verdict"] for r in results)
    summary = {
        "label": label,
        "total": len(results),
        "pass": counts["PASS"],
        "pass_with_warnings": counts["PASS_WITH_WARNINGS"],
        "fail": counts["FAIL"],
        "sample_comparison": {k: v for k, v in sample_cmp.items() if k != "rows"} if sample_cmp else None,
        "report_md": report_md,
    }
    return summary, results


def main():
    parser = argparse.ArgumentParser(description="Evaluate marketing decision agent traces.")
    parser.add_argument("--sample", action="store_true", help="Evaluate sample_traces against sample_output.csv.")
    parser.add_argument("--only-traced", action="store_true", help="Skip cases that do not have a trace yet.")
    parser.add_argument("--llm-judge-limit", type=int, default=0, help="Number of cases to audit with LLM-as-a-judge.")
    parser.add_argument("--model", default=None, help="Optional Gemini model override for LLM-as-a-judge.")
    args = parser.parse_args()

    if args.sample:
        req_csv = os.path.join(DATASET_DIR, "sample_marketing_requests.csv")
        tdir = os.path.join(CODE_DIR, "sample_traces")
        out_csv = os.path.join(CODE_DIR, "sample_output_pred.csv")
        rep_md = os.path.join(EVAL_DIR, "sample_evaluation.md")
        truth_csv = os.path.join(DATASET_DIR, "sample_output.csv")
        label = "sample"
    else:
        req_csv = os.path.join(DATASET_DIR, "marketing_requests.csv")
        tdir = TRACES_DIR
        out_csv = os.path.join(BASE_DIR, "output.csv")
        rep_md = os.path.join(EVAL_DIR, "evaluation.md")
        truth_csv = None
        label = "scored"

    summary, _ = evaluate_run(
        requests_csv=req_csv,
        traces_dir=tdir,
        output_csv=out_csv,
        report_md=rep_md,
        label=label,
        only_traced=args.only_traced,
        sample_truth_csv=truth_csv,
        llm_judge_limit=args.llm_judge_limit,
        judge_model=args.model,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()