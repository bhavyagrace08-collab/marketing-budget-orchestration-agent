import csv
import glob
import json
import os
import re
import sqlite3
from collections import defaultdict

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
MEDIA_CACHE_PATH = os.path.join(CODE_DIR, "media_cache.json")

_BRIEF_CACHE = None
_MEDIA_CACHE = None


def _norm_date(value):
    if value is None:
        return None
    text = str(value).strip()
    return text[:10] if text else None


def _visible_by_cutoff(reported_on, as_of):
    d = _norm_date(reported_on)
    return d is None or d <= as_of


def _is_pending(value, settles_on, as_of):
    s = _norm_date(settles_on)
    if s is not None and s > as_of:
        return True
    return value is None


def _to_float(value):
    if value is None or str(value).strip() == "":
        return None
    return float(value)


def _format_ms(ms):
    if ms is None:
        return None
    total_sec = int(ms) // 1000
    return f"{total_sec // 60:02d}:{total_sec % 60:02d}"


def _query_db(db_name, sql, params=()):
    path = os.path.join(DATASET_DIR, db_name)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _placeholders(items):
    return ",".join(["?"] * len(items))


def _check_secondary_limit(value, operator, limit):
    if value is None or limit is None:
        return None
    if operator == "<=":
        return value <= limit
    if operator == ">=":
        return value >= limit
    return None


def load_requests(csv_path):
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def get_client_brief(campaign_id):
    """Tool 1: Load the campaign brief markdown file matching campaign_id."""
    global _BRIEF_CACHE
    if _BRIEF_CACHE is None:
        _BRIEF_CACHE = {}
        pattern = os.path.join(DATASET_DIR, "campaign_briefs", "*.md")
        for path in sorted(glob.glob(pattern)):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            match = re.search(r"campaign_\d+", text)
            if match:
                _BRIEF_CACHE[match.group(0)] = {
                    "source_file": os.path.basename(path),
                    "content": text.strip(),
                }
    return _BRIEF_CACHE.get(
        campaign_id,
        {"source_file": None, "content": f"No brief found for {campaign_id}."},
    )


def get_media_description(media_path):
    """Tool 4 helper: Look up cached VLM notes for an image or video file."""
    global _MEDIA_CACHE
    if _MEDIA_CACHE is None:
        if os.path.exists(MEDIA_CACHE_PATH):
            with open(MEDIA_CACHE_PATH, encoding="utf-8") as f:
                _MEDIA_CACHE = json.load(f)
        else:
            _MEDIA_CACHE = {}
    if not media_path:
        return None
    key = media_path.replace("\\", "/")
    return _MEDIA_CACHE.get(key)


def _compute_pair_metrics(request_row, deliveries, outcomes_by_del, secondary_by_del):
    as_of = _norm_date(request_row["as_of"])
    objective = request_row["objective"].strip()
    success_event = request_row["success_event"].strip().lower()
    sec_metric = request_row["secondary_metric"].strip().lower()
    sec_op = request_row["secondary_operator"].strip()
    sec_limit = _to_float(request_row["secondary_limit_pct"])
    outcome_val = _to_float(request_row["outcome_value_usd"])
    incentive_cost = _to_float(request_row["incentive_cost_usd"]) or 0.0

    total_spend = sum((_to_float(d["spend_usd"]) or 0.0) for d in deliveries)

    matched_outcomes = []
    outcome_pending = False
    outcome_missing = False
    for d in deliveries:
        rows = [
            r for r in outcomes_by_del.get(d["delivery_id"], [])
            if (r.get("event") or "").strip().lower() == success_event
        ]
        if not rows:
            outcome_missing = True
            continue
        rows.sort(key=lambda r: (_norm_date(r.get("reported_on")) or "", r["report_id"]))
        latest = rows[-1]
        matched_outcomes.append(latest)
        if _is_pending(latest.get("count"), latest.get("settles_on"), as_of):
            outcome_pending = True

    if outcome_pending:
        primary_status = "pending"
        total_outcomes = None
    elif outcome_missing or not matched_outcomes:
        primary_status = "unavailable"
        total_outcomes = None
    else:
        primary_status = "confirmed"
        total_outcomes = sum(int(r["count"]) for r in matched_outcomes)

    cpo = None
    needs_question_unit_value = False
    if primary_status == "confirmed":
        cpo = round(total_spend / total_outcomes, 2) if total_outcomes > 0 else None
        if objective == "cost_per_outcome":
            primary_value = cpo
            primary_unit = "USD"
            if total_outcomes == 0:
                primary_status = "unavailable"
        elif objective == "max_confirmed_outcomes":
            primary_value = total_outcomes
            primary_unit = "count"
        elif objective == "net_value":
            primary_unit = "USD"
            if outcome_val is not None:
                primary_value = round(total_outcomes * (outcome_val - incentive_cost) - total_spend, 2)
            else:
                primary_value = None
                needs_question_unit_value = True
        else:
            primary_value = cpo
            primary_unit = "USD"
    else:
        primary_value = None
        primary_unit = "count" if objective == "max_confirmed_outcomes" else "USD"

    matched_sec = []
    sec_pending = False
    sec_missing = False
    for d in deliveries:
        rows = [
            r for r in secondary_by_del.get(d["delivery_id"], [])
            if (r.get("metric") or "").strip().lower() == sec_metric
        ]
        if not rows:
            sec_missing = True
            continue
        rows.sort(key=lambda r: (_norm_date(r.get("reported_on")) or "", r["report_id"]))
        latest = rows[-1]
        matched_sec.append(latest)
        if _is_pending(latest.get("numerator"), latest.get("settles_on"), as_of) or latest.get("denominator") is None:
            sec_pending = True

    sec_num = None
    sec_den = None
    if sec_pending:
        sec_status = "pending"
        sec_value = None
    elif sec_missing or not matched_sec:
        sec_status = "unavailable"
        sec_value = None
    else:
        sec_num = sum(float(r["numerator"]) for r in matched_sec)
        sec_den = sum(float(r["denominator"]) for r in matched_sec)
        if sec_den == 0:
            sec_status = "unavailable"
            sec_value = None
        else:
            sec_status = "confirmed"
            sec_value = round((sec_num / sec_den) * 100.0, 2)

    return {
        "delivery_ids": [d["delivery_id"] for d in deliveries],
        "total_spend_usd": round(total_spend, 2),
        "total_impressions": sum((d.get("impressions") or 0) for d in deliveries),
        "total_clicks": sum((d.get("clicks") or 0) for d in deliveries),
        "confirmed_outcomes": total_outcomes,
        "cost_per_outcome_usd": cpo,
        "needs_question_unit_value": needs_question_unit_value,
        "primary": {
            "name": objective,
            "value": primary_value,
            "unit": primary_unit,
            "status": primary_status,
        },
        "secondary": {
            "name": request_row["secondary_metric"],
            "value": sec_value,
            "unit": "percent",
            "status": sec_status,
            "operator": sec_op,
            "limit": sec_limit,
            "meets_limit": _check_secondary_limit(sec_value, sec_op, sec_limit),
            "numerator": sec_num,
            "denominator": sec_den,
        },
    }


def get_case_evidence(request_row):
    """Gather all cutoff-filtered database records, brief, metrics, and media notes for one case."""
    case_id = request_row["case_id"]
    campaign_id = request_row["campaign_id"]
    as_of = _norm_date(request_row["as_of"])

    scopes = _query_db(
        "case_scopes.sqlite",
        "SELECT * FROM case_scopes WHERE case_id = ?",
        (case_id,),
    )
    scope_ids = [s["scope_id"] for s in scopes]

    if scope_ids:
        deliveries = _query_db(
            "delivery_report.sqlite",
            f"SELECT * FROM delivery_report WHERE scope_id IN ({_placeholders(scope_ids)})",
            scope_ids,
        )
        deliveries = [d for d in deliveries if _visible_by_cutoff(d.get("delivery_date"), as_of)]
    else:
        deliveries = []

    delivery_ids = [d["delivery_id"] for d in deliveries]

    outcomes_by_del = defaultdict(list)
    secondary_by_del = defaultdict(list)
    ab_rows = []
    video_segments = []

    if delivery_ids:
        ph = _placeholders(delivery_ids)
        for r in _query_db(
            "outcome_reports.sqlite",
            f"SELECT * FROM outcome_reports WHERE delivery_id IN ({ph})",
            delivery_ids,
        ):
            if _visible_by_cutoff(r.get("reported_on"), as_of):
                outcomes_by_del[r["delivery_id"]].append(r)

        for r in _query_db(
            "secondary_reports.sqlite",
            f"SELECT * FROM secondary_reports WHERE delivery_id IN ({ph})",
            delivery_ids,
        ):
            if _visible_by_cutoff(r.get("reported_on"), as_of):
                secondary_by_del[r["delivery_id"]].append(r)

        for r in _query_db(
            "ab_tests.sqlite",
            f"SELECT * FROM ab_tests WHERE delivery_id IN ({ph})",
            delivery_ids,
        ):
            if _visible_by_cutoff(r.get("reported_on"), as_of):
                ab_rows.append(r)

        for r in _query_db(
            "video_segment_metrics.sqlite",
            f"SELECT * FROM video_segment_metrics WHERE delivery_id IN ({ph})",
            delivery_ids,
        ):
            if _visible_by_cutoff(r.get("reported_on"), as_of):
                r["timestamp_range"] = f"{_format_ms(r.get('segment_start_ms'))}–{_format_ms(r.get('segment_end_ms'))}"
                video_segments.append(r)

    ad_limits = []
    if scope_ids:
        raw_limits = _query_db(
            "ad_limits.sqlite",
            f"SELECT * FROM ad_limits WHERE scope_id IN ({_placeholders(scope_ids)})",
            scope_ids,
        )
        for lim in raw_limits:
            if _visible_by_cutoff(lim.get("reported_on"), as_of):
                lim["effective_by_cutoff"] = _visible_by_cutoff(lim.get("effective_on"), as_of)
                ad_limits.append(lim)

    ad_rows = _query_db(
        "ads.sqlite",
        "SELECT * FROM ads WHERE campaign_id = ?",
        (campaign_id,),
    )
    ads_by_id = {a["ad_id"]: a for a in ad_rows}
    missing_ad_ids = [d["ad_id"] for d in deliveries if d["ad_id"] not in ads_by_id]
    if missing_ad_ids:
        for a in _query_db(
            "ads.sqlite",
            f"SELECT * FROM ads WHERE ad_id IN ({_placeholders(missing_ad_ids)})",
            missing_ad_ids,
        ):
            ads_by_id[a["ad_id"]] = a

    ran_ad_ids = {d["ad_id"] for d in deliveries}
    ads_info = []
    for ad_id in sorted(ads_by_id):
        a = dict(ads_by_id[ad_id])
        a["ran_in_case"] = ad_id in ran_ad_ids
        a["media_analysis"] = get_media_description(a.get("media_path"))
        ads_info.append(a)

    grouped = defaultdict(list)
    for d in deliveries:
        grouped[(d["ad_id"], d["scope_id"])].append(d)

    computed_metrics = []
    for (ad_id, scope_id), del_list in sorted(grouped.items()):
        m = _compute_pair_metrics(request_row, del_list, outcomes_by_del, secondary_by_del)
        m["ad_variant_id"] = ad_id
        m["scope_id"] = scope_id
        computed_metrics.append(m)

    del_by_id = {d["delivery_id"]: d for d in deliveries}
    ab_grouped = defaultdict(lambda: defaultdict(list))
    for r in ab_rows:
        ab_grouped[r["comparison_id"]][r["arm_id"]].append(r)

    ab_tests = []
    for comp_id, arms_dict in sorted(ab_grouped.items()):
        arms_summary = []
        for arm_id, arm_rows in sorted(arms_dict.items()):
            arm_dels = [del_by_id[r["delivery_id"]] for r in arm_rows if r["delivery_id"] in del_by_id]
            arm_metrics = _compute_pair_metrics(request_row, arm_dels, outcomes_by_del, secondary_by_del)
            arms_summary.append({
                "arm_id": arm_id,
                "ad_ids": sorted({d["ad_id"] for d in arm_dels}),
                "scope_ids": sorted({d["scope_id"] for d in arm_dels}),
                "delivery_ids": [d["delivery_id"] for d in arm_dels],
                "assignment_method": arm_rows[0].get("assignment_method"),
                "changed_element": arm_rows[0].get("changed_element"),
                "held_fixed": arm_rows[0].get("held_fixed"),
                "reported_on": arm_rows[0].get("reported_on"),
                "metrics": arm_metrics,
            })
        ab_tests.append({"comparison_id": comp_id, "arms": arms_summary})

    return {
        "request": request_row,
        "brief": get_client_brief(campaign_id),
        "scopes": scopes,
        "ad_limits": ad_limits,
        "ads": ads_info,
        "deliveries": deliveries,
        "outcome_reports": [r for rows in outcomes_by_del.values() for r in rows],
        "secondary_reports": [r for rows in secondary_by_del.values() for r in rows],
        "computed_metrics": computed_metrics,
        "ab_tests": ab_tests,
        "video_segment_metrics": video_segments,
    }


def calculate_net_value(units, value_per_unit, spend_usd, incentive_per_unit=0.0):
    """Tool helper: Exact arithmetic for custom unit values mentioned in a request question."""
    return round(units * (value_per_unit - incentive_per_unit) - spend_usd, 2)


if __name__ == "__main__":
    samples = load_requests(os.path.join(DATASET_DIR, "sample_marketing_requests.csv"))
    ev = get_case_evidence(samples[0])
    print(f"Case: {ev['request']['case_id']} | Brief: {ev['brief']['source_file']}")
    print(
        f"Scopes: {len(ev['scopes'])} | Deliveries: {len(ev['deliveries'])} | "
        f"Limits: {len(ev['ad_limits'])} | AB tests: {len(ev['ab_tests'])} | "
        f"Video segments: {len(ev['video_segment_metrics'])}"
    )
    print("\nComputed metrics for case_01:")
    for m in ev["computed_metrics"]:
        print(
            f"  {m['ad_variant_id']} @ {m['scope_id']}: "
            f"primary={m['primary']} | secondary={m['secondary']}"
        )