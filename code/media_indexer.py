import argparse
import json
import os
import re
import sqlite3
import sys
import time

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
DATASET_DIR = os.path.join(BASE_DIR, "dataset")
MEDIA_CACHE_PATH = os.path.join(CODE_DIR, "media_cache.json")

if CODE_DIR not in sys.path:
    sys.path.insert(0, CODE_DIR)

from llm_client import call_gemini, delete_gemini_file, make_media_part

IMAGE_PROMPT = """Inspect this advertisement image for a marketing budget review.
Return ONLY a valid JSON object with these keys:
- "media_type": "image"
- "summary": concise 1-2 sentence description of what the ad shows
- "visual_elements": list of key objects, people, scenes, or product details shown
- "on_screen_text": exact readable text appearing inside the image (list of strings, [] if none)
- "offer_or_claims": any prices, discounts, deadlines, guarantees, or factual claims shown (list of strings)
- "cta_text": call-to-action button or text shown inside the image (null if none)
- "disclaimers_or_fine_print": any small text, conditions, eligibility limits, or exclusions (list of strings)
- "potential_issues": visual clutter, hard-to-read text, misleading emphasis, missing proof, or quality problems (list of strings)

Be factual and exact. Do not invent text that is not visible.
"""

VIDEO_PROMPT = """Inspect this advertisement video for a marketing budget review.
Return ONLY a valid JSON object with these keys:
- "media_type": "video"
- "summary": concise 1-2 sentence description of the full video
- "opening_hook": what happens in the first 00:00–00:03
- "segments": list of short chronological segments covering the whole video (every 1 to 3 seconds), each an object:
  {"timestamp": "MM:SS–MM:SS", "visual": "what is shown", "on_screen_text": "exact text or null", "audio_or_voiceover": "spoken words/music or null"}
- "offer_or_claims": any prices, discounts, deadlines, guarantees, or factual claims shown or spoken (list of strings)
- "cta_text": main call-to-action shown or spoken (null if none)
- "cta_first_seen": timestamp like "MM:SS" when the CTA or product app/next step first clearly appears (null if none)
- "disclaimers_or_fine_print": any small text, conditions, eligibility limits, or exclusions (list of strings)
- "potential_issues": slow hook, hard-to-read text, confusing transitions, misleading emphasis, or late CTA (list of strings)

Be factual and exact with timestamps and quoted on-screen text.
"""


def load_cache():
    if os.path.exists(MEDIA_CACHE_PATH):
        with open(MEDIA_CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_cache(cache):
    tmp_path = MEDIA_CACHE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cache, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, MEDIA_CACHE_PATH)


def list_unique_media():
    """Read unique media_path entries from dataset/ads.sqlite and verify local files."""
    conn = sqlite3.connect(os.path.join(DATASET_DIR, "ads.sqlite"))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT media_path, brand FROM ads WHERE media_path IS NOT NULL AND TRIM(media_path) != '' ORDER BY media_path"
        ).fetchall()
    finally:
        conn.close()

    items = {}
    for r in rows:
        key = r["media_path"].replace("\\", "/").lstrip("/")
        if key in items:
            continue
        full_path = os.path.join(DATASET_DIR, key)
        if not os.path.exists(full_path):
            alt_path = os.path.join(DATASET_DIR, "media", key)
            full_path = alt_path if os.path.exists(alt_path) else None
        if full_path:
            items[key] = {"key": key, "full_path": full_path, "brand": r["brand"] or ""}

    # Also pick up any file in dataset/media not linked yet
    media_root = os.path.join(DATASET_DIR, "media")
    for root, _, files in os.walk(media_root):
        for name in sorted(files):
            full_path = os.path.join(root, name)
            rel = os.path.relpath(full_path, DATASET_DIR).replace("\\", "/")
            if rel not in items:
                items[rel] = {"key": rel, "full_path": full_path, "brand": ""}

    return [items[k] for k in sorted(items)]


def parse_json_text(text):
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def inspect_one_file(item, model=None):
    full_path = item["full_path"]
    ext = os.path.splitext(full_path)[1].lower()
    is_video = ext in (".mp4", ".mov", ".webm", ".avi", ".mkv")
    prompt = VIDEO_PROMPT if is_video else IMAGE_PROMPT
    if item["brand"]:
        prompt = f"Brand context: {item['brand']}\n\n" + prompt

    media_part, uploaded_name = make_media_part(full_path)
    try:
        res = call_gemini(
            prompt=prompt,
            parts=[media_part],
            model=model,
            json_mode=True,
            temperature=0.1,
            max_output_tokens=8192 if is_video else 4096,
            case_id=item["key"],
            stage="media_indexing",
            timeout=180 if is_video else 120,
        )
    finally:
        delete_gemini_file(uploaded_name)

    parsed = parse_json_text(res["text"])
    parsed["_model"] = res["model"]
    parsed["_file"] = item["key"]
    return parsed


def main():
    parser = argparse.ArgumentParser(description="Inspect and cache ad images/videos with Gemini.")
    parser.add_argument("--limit", type=int, default=0, help="Only process this many new files (0 = all).")
    parser.add_argument("--model", type=str, default=None, help="Optional override model name.")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds to pause between API calls.")
    parser.add_argument("--force", action="store_true", help="Re-analyze files already in cache.")
    args = parser.parse_args()

    items = list_unique_media()
    cache = {} if args.force else load_cache()
    pending = [it for it in items if it["key"] not in cache]

    print(f"Total media files: {len(items)} | Already cached: {len(cache)} | Remaining: {len(pending)}")
    if not pending:
        print("All media files are already cached in code/media_cache.json!")
        return

    to_run = pending[: args.limit] if args.limit > 0 else pending
    succeeded = 0
    failed = 0

    for idx, item in enumerate(to_run, 1):
        size_mb = os.path.getsize(item["full_path"]) / (1024 * 1024)
        print(f"[{idx}/{len(to_run)}] Analyzing {item['key']} ({size_mb:.2f} MB)...", flush=True)
        try:
            info = inspect_one_file(item, model=args.model)
            cache[item["key"]] = info
            save_cache(cache)
            succeeded += 1
            summary = str(info.get("summary", ""))[:110]
            print(f"  OK ({info.get('_model')}): {summary}")
        except Exception as e:
            failed += 1
            print(f"  ERROR on {item['key']}: {e}")
        if idx < len(to_run) and args.delay > 0:
            time.sleep(args.delay)

    print(f"\nDone this batch! Succeeded: {succeeded} | Failed: {failed} | Total cached: {len(cache)}/{len(items)}")


if __name__ == "__main__":
    main()