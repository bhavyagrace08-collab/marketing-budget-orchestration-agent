import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
TRACES_DIR = os.path.join(CODE_DIR, "traces")
PROMPTS_DIR = os.path.join(CODE_DIR, "prompts")
SYSTEM_PROMPT_PATH = os.path.join(PROMPTS_DIR, "system_prompt.txt")

if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

from llm_client import call_gemini
from tools import get_case_evidence, load_requests

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

VALID_STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}

DEFAULT_SYSTEM_PROMPT = """You are a senior marketing agency decision agent for budget reviews.
You receive one client request and the complete cutoff-filtered evidence bundle (as_of date already applied).

Your job is to return ONLY a single valid JSON object (no markdown fences, no extra commentary) with these exact 7 keys:
1. "allocations": array of objects for funded placements ONLY (omit $0 ads):
   [{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}]
2. "unallocated_budget_usd": number >= 0 representing leftover budget not supported by confirmed evidence or blocked by caps.
3. "decision_metrics": array of objects covering every (ad_variant_id, scope_id) that ran in the case or affects the decision:
   [{
     "ad_variant_id": "ad_12",
     "scope": {"scope_id": "scope_110"},
     "primary": {"name": "<objective>", "value": <number or null>, "unit": "USD|count", "status": "confirmed|pending|unavailable|partial_window|projected"},
     "secondary": {"name": "<secondary_metric>", "value": <number or null>, "unit": "percent", "status": "confirmed|pending|unavailable|partial_window|projected", "operator": "<=|>=", "limit": <number>, "meets_limit": true|false|null}
   }]
4. "creative_recommendations": array of objects ([] if none warranted):
   [{"ad_variant_id": "ad_13 or null for new idea", "element": "...", "reference": "timestamp like 00:03–00:04, image detail, or copy line", "proposed_change": "...", "reason": "...", "source_id": "matching record id if applicable"}]
5. "comparisons": array of objects ([] if none completed or requested):
   - For EVERY completed A/B test in ab_tests:
     {"status": "analyzed", "comparison_id": "ab-test_XX", "arms": ["arm_01", "arm_02"], "varied": ["..."], "held_fixed": ["..."], "finding": "Explain primary and secondary results per arm with exact spend, outcomes, and rate counts, which arms met the secondary limit, and any pending results."}
   - For a proposed future test (when asked or when evidence is pending/inconclusive or testing a creative edit):
     {"status": "proposed", "comparison_id": null, "arms": ["short arm A", "short arm B"], "varied": ["..."], "held_fixed": ["..."], "decision_rule": "Clear metric + secondary limit rule to switch after both arms settle."}
     If the request mentions test prices, include "estimated_cost_usd", "available_for_test_usd", and "fits_budget" (boolean).
     Include "fits_deadline" (boolean) ONLY when the request gives a deadline for the test result.
6. "evidence_refs": array of objects citing exact record IDs used (case_id, delivery_id, outcome report_id, secondary report_id, limit_id, scope_id, comparison_id, segment_report_id, ad_id, brief filename):
   [{"source_id": "secondary-report_02", "detail": "Concise factual claim supported by this record."}]
7. "rationale": concise, concrete plain-text paragraph explaining the allocation, why blocked/pending/failing variants were excluded (compare settles_on against as_of and decision_deadline when relevant), why any budget remains unallocated, and what new evidence would change the plan.

STRICT DECISION RULES:
- Cutoff discipline: Use ONLY evidence visible by as_of. Treat results with settles_on > as_of or null counts as "pending" (value: null). Use numeric 0 ONLY for a measured zero.
- Eligibility: NEVER allocate budget to a scope where eligible is false/0. NEVER allocate budget to a competitor ad (ad_source = "competitor").
- Guardrail protection: NEVER allocate rollout budget to an (ad, scope) whose confirmed secondary metric fails the client limit (meets_limit = false).
- Pending or unavailable data: Do NOT fund an (ad, scope) with pending or unavailable primary/secondary metrics unless the request explicitly tells you to spend part of the budget running a test on it. Leave unsupported money in unallocated_budget_usd.
- Exact budget reconciliation: sum(allocation_usd) + unallocated_budget_usd MUST equal request.budget_usd exactly. No duplicate (ad_variant_id, scope_id) rows.
- Caps & capacity: Respect every scope.max_spend_usd and every active ad_limit (max_spend_usd and remaining_capacity).
- Objective ranking (among eligible, confirmed, limit-passing options):
  * cost_per_outcome -> prefer LOWER USD per qualifying outcome.
  * max_confirmed_outcomes -> prefer HIGHER confirmed qualifying outcomes (or lower cost per outcome to get the most outcomes per remaining dollar; explain your math).
  * net_value -> prefer HIGHER net value. If needs_question_unit_value is true, read the exact signed per-unit value/contribution from the question or brief (only terms effective on or before as_of) and calculate: confirmed_outcomes * (unit_value - incentive_cost) - total_spend_usd.
- Check creative & visual details: Read ad_copy, cta, media_analysis (on-screen text, locations, prices, disclaimers, video timestamps), and video_segment_metrics. If an image/video contradicts the brief, targets the wrong city/product, shows misleading/expired terms, or hides a strong CTA late in the video, flag it in creative_recommendations and cite the ad_id / segment_report_id.
- Use lists of strings for "arms", "varied", and "held_fixed". Use [] for empty arrays.
"""


def ensure_prompt_file():
    """Save the system prompt under code/prompts/ so it is documented and inspectable."""
    os.makedirs(PROMPTS_DIR, exist_ok=True)
    if not os.path.exists(SYSTEM_PROMPT_PATH):
        with open(SYSTEM_PROMPT_PATH, "w", encoding="utf-8", newline="\n") as f:
            f.write(DEFAULT_SYSTEM_PROMPT.strip() + "\n")
    with open(SYSTEM_PROMPT_PATH, encoding="utf-8") as f:
        return f.read().strip()


def _is_scope_eligible(scope):
    val = scope.get("eligible")
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if val is None:
        return True
    return str(val).strip().lower() not in ("0", "false", "no", "ineligible")


def _clean_num(val):
    if val is None or isinstance(val, bool):
        return val
    num = round(float(val), 2)
    return int(num) if num.is_integer() else num


def _parse_json_response(text):
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise



def _compute_baseline_allocation(evidence):
    """Deterministic greedy baseline over eligible, non-competitor, confirmed, limit-passing pairs."""
    req = evidence["request"]
    budget = float(req["budget_usd"])
    objective = str(req.get("objective") or "cost_per_outcome").strip().lower()
    scopes_by_id = {s["scope_id"]: s for s in evidence["scopes"]}
    ads_by_id = {a["ad_id"]: a for a in evidence["ads"]}

    latest_limits = {}
    for lim in sorted(
        evidence["ad_limits"],
        key=lambda l: (str(l.get("effective_on") or ""), str(l.get("reported_on") or ""), str(l.get("limit_id") or "")),
    ):
        if lim.get("effective_by_cutoff"):
            latest_limits[(lim["ad_id"], lim["scope_id"])] = lim

    qualified = []
    for m in evidence["computed_metrics"]:
        ad_id = m["ad_variant_id"]
        scope_id = m["scope_id"]
        scope = scopes_by_id.get(scope_id)
        if not scope or not _is_scope_eligible(scope):
            continue
        ad_row = ads_by_id.get(ad_id) or {}
        src = str(ad_row.get("ad_source") or "campaign").lower()
        if "competitor" in src or "peer" in src:
            continue
        pri = m["primary"]
        sec = m["secondary"]
        if pri.get("status") != "confirmed" or pri.get("value") is None:
            continue
        if sec.get("status") != "confirmed" or sec.get("meets_limit") is not True:
            continue

        val = float(pri["value"])
        if objective == "net_value" and val <= 0:
            continue

        scope_cap = float(scope["max_spend_usd"]) if scope.get("max_spend_usd") is not None else budget
        lim = latest_limits.get((ad_id, scope_id))
        if lim and lim.get("remaining_capacity") is not None and float(lim["remaining_capacity"]) <= 0:
            continue
        ad_cap = float(lim["max_spend_usd"]) if (lim and lim.get("max_spend_usd") is not None) else scope_cap
        if scope_cap <= 0 or ad_cap <= 0:
            continue

        spend = float(m.get("total_spend_usd") or 0)
        if objective == "cost_per_outcome":
            sort_key = (val, ad_id, scope_id)
        elif objective == "net_value" and spend > 0:
            sort_key = (-(val / spend), -val, ad_id, scope_id)
        else:
            sort_key = (-val, ad_id, scope_id)
        qualified.append({
            "sort_key": sort_key,
            "ad_variant_id": ad_id,
            "scope_id": scope_id,
            "objective_value": val,
            "ad_cap_usd": _clean_num(ad_cap),
            "scope_cap_usd": _clean_num(scope_cap),
        })

    qualified.sort(key=lambda x: x["sort_key"])
    rem_budget = budget
    scope_rem = {
        sid: (float(s["max_spend_usd"]) if s.get("max_spend_usd") is not None else budget)
        for sid, s in scopes_by_id.items()
    }
    suggested = []
    for q in qualified:
        if rem_budget <= 0:
            break
        amt = round(min(rem_budget, float(q["ad_cap_usd"]), scope_rem[q["scope_id"]]), 2)
        if amt > 0:
            suggested.append({
                "ad_variant_id": q["ad_variant_id"],
                "scope": {"scope_id": q["scope_id"]},
                "allocation_usd": _clean_num(amt),
            })
            rem_budget = round(rem_budget - amt, 2)
            scope_rem[q["scope_id"]] = round(scope_rem[q["scope_id"]] - amt, 2)

    return {
        "instruction": "Use these exact suggested_allocations and suggested_unallocated_budget_usd by default. Only deviate if the client request text explicitly asks to spend budget on a test, specifies a unit-value formula that makes net_value negative or changes ranking, or states an extra rule not captured in the tables.",
        "suggested_allocations": suggested,
        "suggested_unallocated_budget_usd": _clean_num(max(0.0, rem_budget)),
        "qualified_pairs_ranked": [{k: v for k, v in q.items() if k != "sort_key"} for q in qualified],
    }


def _compact_evidence_for_llm(evidence):
    """Trim redundant metadata while preserving all facts, IDs, dates, metrics, and media notes."""
    clean_ads = []
    for a in evidence["ads"]:
        item = {k: v for k, v in a.items() if k != "media_analysis"}
        ma = a.get("media_analysis")
        if isinstance(ma, dict):
            item["media_analysis"] = {k: v for k, v in ma.items() if not k.startswith("_")}
        else:
            item["media_analysis"] = None
        clean_ads.append(item)

    return {
        "deterministic_budget_baseline": _compute_baseline_allocation(evidence),
        "request": evidence["request"],
        "campaign_brief": evidence["brief"],
        "scopes": evidence["scopes"],
        "ad_limits": evidence["ad_limits"],
        "computed_metrics_by_ad_scope": evidence["computed_metrics"],
        "ab_tests": evidence["ab_tests"],
        "video_segment_metrics": evidence["video_segment_metrics"],
        "deliveries": evidence["deliveries"],
        "outcome_reports": evidence["outcome_reports"],
        "secondary_reports": evidence["secondary_reports"],
        "ads": clean_ads,
    }


def _collect_known_source_ids(evidence):
    ids = {
        evidence["request"]["case_id"],
        evidence["request"]["campaign_id"],
    }
    if evidence["brief"].get("source_file"):
        ids.add(evidence["brief"]["source_file"])
        ids.add(os.path.splitext(evidence["brief"]["source_file"])[0])
    for s in evidence["scopes"]:
        ids.add(s["scope_id"])
    for l in evidence["ad_limits"]:
        ids.add(l["limit_id"])
    for d in evidence["deliveries"]:
        ids.add(d["delivery_id"])
    for o in evidence["outcome_reports"]:
        ids.add(o["report_id"])
    for sec in evidence["secondary_reports"]:
        ids.add(sec["report_id"])
    for ab in evidence["ab_tests"]:
        ids.add(ab["comparison_id"])
    for vs in evidence["video_segment_metrics"]:
        ids.add(vs["segment_report_id"])
    for a in evidence["ads"]:
        ids.add(a["ad_id"])
        if a.get("media_path"):
            ids.add(a["media_path"])
            ids.add(os.path.basename(a["media_path"]))
    return ids


def validate_plan(plan, evidence):
    """Deterministic verifier returning (hard_errors, soft_warnings)."""
    errors = []
    warnings = []

    if not isinstance(plan, dict):
        return ["Top-level response must be a JSON object."], warnings

    required_keys = [
        "allocations",
        "unallocated_budget_usd",
        "decision_metrics",
        "creative_recommendations",
        "comparisons",
        "evidence_refs",
        "rationale",
    ]
    for k in required_keys:
        if k not in plan:
            errors.append(f"Missing required key: '{k}'.")
    if errors:
        return errors, warnings

    list_keys = [
        "allocations",
        "decision_metrics",
        "creative_recommendations",
        "comparisons",
        "evidence_refs",
    ]
    for k in list_keys:
        if not isinstance(plan[k], list) or any(not isinstance(x, dict) for x in plan[k]):
            errors.append(f"'{k}' must be a JSON array of objects (or []).")

    if errors:
        return errors, warnings

    budget = float(evidence["request"]["budget_usd"])
    unalloc = plan["unallocated_budget_usd"]
    if isinstance(unalloc, bool) or not isinstance(unalloc, (int, float)):
        errors.append("'unallocated_budget_usd' must be a numeric value.")
        unalloc_val = 0.0
    elif unalloc < -0.001:
        errors.append(f"'unallocated_budget_usd' cannot be negative (got {unalloc}).")
        unalloc_val = float(unalloc)
    else:
        unalloc_val = float(unalloc)

    scopes_by_id = {s["scope_id"]: s for s in evidence["scopes"]}
    ads_by_id = {a["ad_id"]: a for a in evidence["ads"]}
    metrics_by_pair = {(m["ad_variant_id"], m["scope_id"]): m for m in evidence["computed_metrics"]}

    # Latest effective ad limit per (ad_id, scope_id)
    latest_limits = {}
    sorted_limits = sorted(
        evidence["ad_limits"],
        key=lambda l: (str(l.get("effective_on") or ""), str(l.get("reported_on") or ""), str(l.get("limit_id") or "")),
    )
    for lim in sorted_limits:
        if lim.get("effective_by_cutoff"):
            latest_limits[(lim["ad_id"], lim["scope_id"])] = lim

    total_alloc = 0.0
    scope_totals = {}
    seen_pairs = set()

    for idx, alloc in enumerate(plan["allocations"]):
        ad_id = alloc.get("ad_variant_id")
        scope_obj = alloc.get("scope")
        amt = alloc.get("allocation_usd")
        if not isinstance(ad_id, str) or not ad_id:
            errors.append(f"allocations[{idx}]: missing string 'ad_variant_id'.")
            continue
        if not isinstance(scope_obj, dict) or not isinstance(scope_obj.get("scope_id"), str):
            errors.append(f"allocations[{idx}]: 'scope' must be an object like {{\"scope_id\": \"scope_XX\"}}.")
            continue
        scope_id = scope_obj["scope_id"]
        if isinstance(amt, bool) or not isinstance(amt, (int, float)) or amt <= 0:
            errors.append(f"allocations[{idx}]: 'allocation_usd' must be a number > 0 (omit $0 rows).")
            continue

        amt = float(amt)
        total_alloc += amt
        scope_totals[scope_id] = scope_totals.get(scope_id, 0.0) + amt

        pair = (ad_id, scope_id)
        if pair in seen_pairs:
            errors.append(f"Duplicate allocation for ({ad_id}, {scope_id}); combine them into one entry.")
        seen_pairs.add(pair)

        if scope_id not in scopes_by_id:
            errors.append(f"Allocation uses unknown scope_id '{scope_id}'.")
        elif not _is_scope_eligible(scopes_by_id[scope_id]):
            errors.append(f"Allocation funds INELIGIBLE scope '{scope_id}'.")

        ad_row = ads_by_id.get(ad_id)
        if ad_row and "competitor" in str(ad_row.get("ad_source") or "").lower():
            errors.append(f"Allocation funds competitor ad '{ad_id}', which is forbidden.")
        elif not ad_row and pair not in metrics_by_pair:
            warnings.append(f"Allocated ad '{ad_id}' was not found in campaign ads list.")

        lim = latest_limits.get(pair)
        if lim:
            if lim.get("max_spend_usd") is not None and amt > float(lim["max_spend_usd"]) + 0.01:
                errors.append(
                    f"Allocation for ({ad_id}, {scope_id}) is ${amt}, exceeding {lim['limit_id']} cap of ${lim['max_spend_usd']}."
                )
            if lim.get("remaining_capacity") is not None and float(lim["remaining_capacity"]) <= 0:
                errors.append(
                    f"Allocation for ({ad_id}, {scope_id}) is ${amt}, but {lim['limit_id']} has 0 remaining capacity."
                )

        m = metrics_by_pair.get(pair)
        if m:
            sec = m["secondary"]
            if sec["status"] == "confirmed" and sec["meets_limit"] is False:
                errors.append(
                    f"Allocation funds ({ad_id}, {scope_id}) which FAILS secondary limit "
                    f"({sec['name']}={sec['value']}% vs {sec['operator']} {sec['limit']}%)."
                )
            elif sec["status"] in ("pending", "unavailable") or m["primary"]["status"] in ("pending", "unavailable"):
                warnings.append(
                    f"Allocation funds ({ad_id}, {scope_id}) despite unconfirmed status "
                    f"(primary={m['primary']['status']}, secondary={sec['status']})."
                )

    for scope_id, spent in scope_totals.items():
        scope = scopes_by_id.get(scope_id)
        if scope and scope.get("max_spend_usd") is not None:
            cap = float(scope["max_spend_usd"])
            if spent > cap + 0.01:
                errors.append(f"Total allocation in '{scope_id}' is ${spent:.2f}, exceeding scope cap ${cap:.2f}.")

    if abs((total_alloc + unalloc_val) - budget) > 0.01:
        errors.append(
            f"Budget does not reconcile: allocated (${total_alloc:.2f}) + unallocated (${unalloc_val:.2f}) "
            f"= ${total_alloc + unalloc_val:.2f}, expected ${budget:.2f}."
        )

    reported_pairs = set()
    for idx, dm in enumerate(plan["decision_metrics"]):
        scope_obj = dm.get("scope")
        if not isinstance(scope_obj, dict) or "scope_id" not in scope_obj:
            errors.append(f"decision_metrics[{idx}]: 'scope' must be {{\"scope_id\": \"...\"}}.")
        else:
            reported_pairs.add((dm.get("ad_variant_id"), scope_obj.get("scope_id")))
        pri = dm.get("primary")
        sec = dm.get("secondary")
        if not isinstance(pri, dict) or pri.get("status") not in VALID_STATUSES:
            errors.append(f"decision_metrics[{idx}]: 'primary' missing valid status.")
        if not isinstance(sec, dict) or sec.get("status") not in VALID_STATUSES:
            errors.append(f"decision_metrics[{idx}]: 'secondary' missing valid status.")
        elif "meets_limit" not in sec or sec["meets_limit"] not in (True, False, None):
            errors.append(f"decision_metrics[{idx}]: 'secondary.meets_limit' must be true, false, or null.")

    for pair in metrics_by_pair:
        if pair not in reported_pairs:
            warnings.append(f"decision_metrics omitted ran pair {pair}.")

    analyzed_ids = set()
    for idx, comp in enumerate(plan["comparisons"]):
        st = comp.get("status")
        if st not in ("analyzed", "proposed"):
            errors.append(f"comparisons[{idx}]: status must be 'analyzed' or 'proposed'.")
        for field in ("arms", "varied", "held_fixed"):
            val = comp.get(field)
            if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
                errors.append(f"comparisons[{idx}]: '{field}' must be a list of strings.")
        if st == "analyzed":
            cid = comp.get("comparison_id")
            if not isinstance(cid, str) or not cid.strip():
                errors.append(f"comparisons[{idx}]: analyzed test must include 'comparison_id'.")
            else:
                analyzed_ids.add(cid)
            if not str(comp.get("finding") or "").strip():
                errors.append(f"comparisons[{idx}]: analyzed test must include non-empty 'finding'.")
        elif st == "proposed":
            if comp.get("comparison_id") is not None:
                errors.append(f"comparisons[{idx}]: proposed test must have comparison_id set to null.")
            if not str(comp.get("decision_rule") or "").strip():
                errors.append(f"comparisons[{idx}]: proposed test must include non-empty 'decision_rule'.")

    for ab in evidence["ab_tests"]:
        if ab["comparison_id"] not in analyzed_ids:
            errors.append(f"Missing analyzed comparison entry for visible A/B test '{ab['comparison_id']}'.")

    known_ids = _collect_known_source_ids(evidence)
    if not plan["evidence_refs"]:
        errors.append("'evidence_refs' must cite at least one supporting record.")
    for idx, ref in enumerate(plan["evidence_refs"]):
        sid = ref.get("source_id")
        det = ref.get("detail")
        if not isinstance(sid, str) or not sid.strip() or not isinstance(det, str) or not det.strip():
            errors.append(f"evidence_refs[{idx}]: requires non-empty string 'source_id' and 'detail'.")
        elif sid not in known_ids:
            warnings.append(f"evidence_refs[{idx}]: source_id '{sid}' not in exact case ID list.")

    if not isinstance(plan["rationale"], str) or not plan["rationale"].strip():
        errors.append("'rationale' must be a non-empty string.")

    return errors, warnings


def normalize_plan(plan):
    """Clean numeric formatting so CSV output stays tidy and exact."""
    out = dict(plan)
    out["unallocated_budget_usd"] = _clean_num(out.get("unallocated_budget_usd", 0))
    clean_allocs = []
    for a in out.get("allocations", []):
        clean_allocs.append({
            "ad_variant_id": a["ad_variant_id"],
            "scope": {"scope_id": a["scope"]["scope_id"]},
            "allocation_usd": _clean_num(a["allocation_usd"]),
        })
    out["allocations"] = clean_allocs
    out["rationale"] = " ".join(str(out.get("rationale", "")).split())
    return out


def plan_to_csv_row(case_id, plan):
    """Convert a validated plan dict into the exact 8-column output.csv dictionary."""
    dump = lambda obj: json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return {
        "case_id": case_id,
        "allocations_json": dump(plan.get("allocations", [])),
        "unallocated_budget_usd": str(_clean_num(plan.get("unallocated_budget_usd", 0))),
        "decision_metrics_json": dump(plan.get("decision_metrics", [])),
        "creative_recommendations_json": dump(plan.get("creative_recommendations", [])),
        "comparisons_json": dump(plan.get("comparisons", [])),
        "evidence_refs_json": dump(plan.get("evidence_refs", [])),
        "rationale": " ".join(str(plan.get("rationale", "")).split()),
    }


def _fallback_safe_plan(evidence, errors):
    """Safe zero-allocation fallback if all model retries still fail hard validation."""
    req = evidence["request"]
    metrics = []
    for m in evidence["computed_metrics"]:
        metrics.append({
            "ad_variant_id": m["ad_variant_id"],
            "scope": {"scope_id": m["scope_id"]},
            "primary": m["primary"],
            "secondary": {
                k: m["secondary"][k]
                for k in ("name", "value", "unit", "status", "operator", "limit", "meets_limit")
            },
        })
    return {
        "allocations": [],
        "unallocated_budget_usd": _clean_num(float(req["budget_usd"])),
        "decision_metrics": metrics,
        "creative_recommendations": [],
        "comparisons": [],
        "evidence_refs": [
            {"source_id": req["case_id"], "detail": f"Budget ${req['budget_usd']} held pending validation resolution."}
        ],
        "rationale": f"Held full budget unallocated because automated validation flagged unresolved errors: {'; '.join(errors[:2])}.",
    }


def run_case(request_row, *, model=None, max_attempts=3, traces_dir=TRACES_DIR, save_trace=True):
    """Execute Retrieve -> Reason -> Verify -> Retry loop for a single marketing request."""
    case_id = request_row["case_id"]
    campaign_id = request_row["campaign_id"]
    as_of = request_row["as_of"]
    system_prompt = ensure_prompt_file()

    # Step 1: Retrieve all cutoff-filtered evidence via tools.py and log tool calls
    evidence = get_case_evidence(request_row)
    cached_media_ads = [a["ad_id"] for a in evidence["ads"] if a.get("media_analysis")]
    tool_calls = [
        {
            "tool": "get_client_brief",
            "args": {"campaign_id": campaign_id},
            "result_summary": f"Loaded brief {evidence['brief'].get('source_file')}",
        },
        {
            "tool": "get_case_evidence",
            "args": {"case_id": case_id, "as_of": as_of},
            "result_summary": (
                f"scopes={len(evidence['scopes'])}, deliveries={len(evidence['deliveries'])}, "
                f"outcomes={len(evidence['outcome_reports'])}, secondary={len(evidence['secondary_reports'])}, "
                f"ad_limits={len(evidence['ad_limits'])}, ab_tests={len(evidence['ab_tests'])}, "
                f"video_segments={len(evidence['video_segment_metrics'])}"
            ),
            "record_ids": sorted(_collect_known_source_ids(evidence)),
        },
        {
            "tool": "get_media_description",
            "args": {"campaign_id": campaign_id},
            "result_summary": f"Attached cached VLM analysis for {len(cached_media_ads)}/{len(evidence['ads'])} ads",
            "ads_with_media_analysis": cached_media_ads,
        },
    ]

    payload_json = json.dumps(_compact_evidence_for_llm(evidence), ensure_ascii=False, indent=2)
    base_user_prompt = (
        f"Review marketing request `{case_id}` (campaign `{campaign_id}`, cutoff `as_of={as_of}`) "
        f"and return the single JSON decision object following all rules.\n\n"
        f"EVIDENCE BUNDLE:\n{payload_json}"
    )

    attempts = []
    last_plan = None
    last_errors = []
    last_warnings = []
    prompt = base_user_prompt

    for attempt_num in range(1, max_attempts + 1):
        res = call_gemini(
            prompt=prompt,
            system_instruction=system_prompt,
            model=model,
            json_mode=True,
            temperature=0.1,
            max_output_tokens=8192,
            case_id=case_id,
            stage=f"agent_attempt_{attempt_num}",
        )
        raw_text = res["text"]
        parse_err = None
        parsed = None
        try:
            parsed = _parse_json_response(raw_text)
        except Exception as e:
            parse_err = f"Invalid JSON output: {e}"

        if parse_err:
            errors = [parse_err]
            warnings = []
        else:
            errors, warnings = validate_plan(parsed, evidence)
            last_plan = parsed

        attempts.append({
            "attempt": attempt_num,
            "model": res["model"],
            "finish_reason": res["finish_reason"],
            "usage": res["usage"],
            "validation_errors": errors,
            "validation_warnings": warnings,
            "raw_response_preview": raw_text[:600],
        })
        last_errors = errors
        last_warnings = warnings

        if not errors:
            final_plan = normalize_plan(parsed)
            status = "passed_with_warnings" if warnings else "passed"
            break

        # Build targeted self-correction feedback for next retry
        feedback = "\n".join(f"- {e}" for e in errors)
        prompt = (
            f"{base_user_prompt}\n\n"
            f"YOUR PREVIOUS JSON OUTPUT HAD THESE VALIDATION ERRORS:\n{feedback}\n\n"
            f"PREVIOUS OUTPUT:\n{raw_text}\n\n"
            f"Fix ALL listed errors and return ONLY the corrected complete JSON object."
        )
    else:
        final_plan = _fallback_safe_plan(evidence, last_errors)
        status = "fallback_safe_hold"

    trace = {
        "case_id": case_id,
        "campaign_id": campaign_id,
        "as_of": as_of,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "final_status": status,
        "attempts_used": len(attempts),
        "tool_calls": tool_calls,
        "attempts": attempts,
        "final_validation_errors": last_errors,
        "final_validation_warnings": last_warnings,
        "final_plan": final_plan,
        "csv_row": plan_to_csv_row(case_id, final_plan),
    }

    if save_trace:
        os.makedirs(traces_dir, exist_ok=True)
        trace_path = os.path.join(traces_dir, f"{case_id}.json")
        with open(trace_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(trace, f, indent=2, ensure_ascii=False)

    return trace


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test the marketing decision agent on one case.")
    parser.add_argument("--case", default="case_01", help="case_id to run (default: case_01)")
    parser.add_argument("--sample", action="store_true", help="Read from sample_marketing_requests.csv")
    parser.add_argument("--model", default=None, help="Optional Gemini model override")
    args = parser.parse_args()

    csv_file = "sample_marketing_requests.csv" if args.sample else "marketing_requests.csv"
    rows = load_requests(os.path.join(DATASET_DIR, csv_file))
    match = next((r for r in rows if r["case_id"] == args.case), None)
    if not match and not args.sample:
        rows = load_requests(os.path.join(DATASET_DIR, "sample_marketing_requests.csv"))
        match = next((r for r in rows if r["case_id"] == args.case), None)
    if not match:
        raise SystemExit(f"Case '{args.case}' not found.")

    print(f"Running agent on {match['case_id']} ({match['campaign_id']}, budget=${match['budget_usd']})...")
    result = run_case(match, model=args.model, traces_dir=os.path.join(CODE_DIR, "sample_traces"))
    print(f"Status: {result['final_status']} | Attempts: {result['attempts_used']}")
    print("Allocations:", json.dumps(result["final_plan"]["allocations"]))
    print("Unallocated USD:", result["final_plan"]["unallocated_budget_usd"])
    print("Rationale:", result["final_plan"]["rationale"])
    if result["final_validation_warnings"]:
        print("Warnings:", result["final_validation_warnings"])