import base64
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CODE_DIR)
ENV_PATH = os.path.join(BASE_DIR, ".env")
USAGE_LOG_PATH = os.path.join(CODE_DIR, "usage_log.jsonl")
API_BASE = "https://generativelanguage.googleapis.com/v1beta"
UPLOAD_BASE = "https://generativelanguage.googleapis.com/upload/v1beta/files"

DEFAULT_FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash",
]

# Reference standard paid rates (USD per 1M tokens) for usage_report.md.
# Free-tier requests are billed $0; estimated_cost_usd gives the paid-tier equivalent.
MODEL_RATES_PER_1M = {
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-2.5-flash": (0.30, 2.50),
}


def load_env():
    """Load key=value pairs from the repo-root .env file into os.environ."""
    if not os.path.exists(ENV_PATH):
        return
    with open(ENV_PATH, encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def get_api_key():
    load_env()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or key == "PASTE_YOUR_KEY_HERE":
        raise RuntimeError(
            "GEMINI_API_KEY is missing. Open the .env file in the main project folder "
            "and paste your real Gemini API key."
        )
    return key


def _clean_model_name(name):
    name = (name or "").strip()
    return name[7:] if name.startswith("models/") else name


def get_candidate_models(preferred=None):
    load_env()
    ordered = []
    for item in [preferred, os.environ.get("GEMINI_MODEL")]:
        cleaned = _clean_model_name(item)
        if cleaned and cleaned not in ordered:
            ordered.append(cleaned)
    extra = os.environ.get("GEMINI_FALLBACK_MODELS", "")
    if extra.strip():
        fallbacks = [_clean_model_name(m) for m in extra.split(",") if m.strip()]
    else:
        fallbacks = DEFAULT_FALLBACK_MODELS
    for m in fallbacks:
        if m not in ordered:
            ordered.append(m)
    return ordered


def estimate_cost_usd(model, prompt_tokens, output_plus_thinking_tokens):
    in_rate, out_rate = MODEL_RATES_PER_1M.get(_clean_model_name(model), (0.75, 3.75))
    cost = (prompt_tokens / 1_000_000.0) * in_rate + (output_plus_thinking_tokens / 1_000_000.0) * out_rate
    return round(cost, 6)


def _log_usage(entry):
    os.makedirs(os.path.dirname(USAGE_LOG_PATH), exist_ok=True)
    with open(USAGE_LOG_PATH, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _extract_retry_seconds(err_text, attempt):
    match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', err_text)
    if match:
        return min(60.0, float(match.group(1)) + 1.0)
    return min(45.0, float(2 ** (attempt + 1)))


def list_generate_models():
    """Return available Gemini model IDs that support generateContent."""
    api_key = get_api_key()
    req = urllib.request.Request(
        f"{API_BASE}/models?pageSize=100",
        headers={"x-goog-api-key": api_key},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    models = []
    for m in data.get("models", []):
        methods = m.get("supportedGenerationMethods", [])
        if "generateContent" in methods:
            models.append(_clean_model_name(m.get("name", "")))
    return sorted(models)


def upload_file_to_gemini(file_path):
    """Upload a larger image/video file via the Gemini resumable Files API."""
    api_key = get_api_key()
    mime_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
    file_size = os.path.getsize(file_path)
    meta = json.dumps({"file": {"display_name": os.path.basename(file_path)}}).encode("utf-8")

    start_req = urllib.request.Request(
        UPLOAD_BASE,
        data=meta,
        headers={
            "x-goog-api-key": api_key,
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(file_size),
            "X-Goog-Upload-Header-Content-Type": mime_type,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(start_req, timeout=60) as resp:
        upload_url = resp.headers.get("X-Goog-Upload-URL")
    if not upload_url:
        raise RuntimeError(f"Failed to start upload for {file_path}")

    with open(file_path, "rb") as f:
        raw_bytes = f.read()

    fin_req = urllib.request.Request(
        upload_url,
        data=raw_bytes,
        headers={
            "Content-Length": str(file_size),
            "X-Goog-Upload-Offset": "0",
            "X-Goog-Upload-Command": "upload, finalize",
        },
        method="POST",
    )
    with urllib.request.urlopen(fin_req, timeout=180) as resp:
        info = json.loads(resp.read().decode("utf-8"))
    file_obj = info.get("file", info)
    file_name = file_obj["name"]

    for _ in range(40):
        state = file_obj.get("state", "ACTIVE")
        if state == "ACTIVE":
            return file_name, file_obj["uri"], mime_type
        if state == "FAILED":
            raise RuntimeError(f"Gemini failed processing file {file_path}")
        time.sleep(3)
        poll_req = urllib.request.Request(
            f"{API_BASE}/{file_name}",
            headers={"x-goog-api-key": api_key},
            method="GET",
        )
        with urllib.request.urlopen(poll_req, timeout=30) as resp:
            file_obj = json.loads(resp.read().decode("utf-8"))
    raise TimeoutError(f"Timed out waiting for Gemini to process {file_path}")


def delete_gemini_file(file_name):
    """Delete a temporary file uploaded to the Gemini Files API."""
    if not file_name:
        return
    try:
        req = urllib.request.Request(
            f"{API_BASE}/{file_name}",
            headers={"x-goog-api-key": get_api_key()},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=20):
            pass
    except Exception:
        pass


def make_media_part(file_path):
    """Prepare an image or video for Gemini (inline if <= 10 MB, else Files API)."""
    mime_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
    if os.path.getsize(file_path) <= 10 * 1024 * 1024:
        with open(file_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        return {"inlineData": {"mimeType": mime_type, "data": b64}}, None
    file_name, file_uri, mime_type = upload_file_to_gemini(file_path)
    return {"fileData": {"mimeType": mime_type, "fileUri": file_uri}}, file_name


def call_gemini(
    prompt=None,
    *,
    system_instruction=None,
    parts=None,
    contents=None,
    tools=None,
    model=None,
    json_mode=False,
    temperature=0.1,
    max_output_tokens=4096,
    case_id=None,
    stage="agent",
    max_retries=4,
    allow_fallback=True,
    timeout=120,
):
    """Send a generateContent request to Gemini with retries, fallback, and usage logging."""
    api_key = get_api_key()
    models_to_try = get_candidate_models(model) if allow_fallback else [_clean_model_name(model or get_candidate_models()[0])]

    if contents is None:
        msg_parts = list(parts) if parts else []
        if prompt is not None:
            msg_parts.append({"text": prompt})
        contents = [{"role": "user", "parts": msg_parts}]

    gen_config = {
        "temperature": temperature,
        "maxOutputTokens": max_output_tokens,
    }
    if json_mode and not tools:
        gen_config["responseMimeType"] = "application/json"

    payload = {"contents": contents, "generationConfig": gen_config}
    if system_instruction:
        payload["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if tools:
        payload["tools"] = tools

    body = json.dumps(payload).encode("utf-8")
    last_error = None

    for candidate_model in models_to_try:
        url = f"{API_BASE}/models/{candidate_model}:generateContent"
        for attempt in range(max_retries):
            t0 = time.time()
            req = urllib.request.Request(
                url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                latency = round(time.time() - t0, 2)

                candidates = data.get("candidates") or []
                content_obj = candidates[0].get("content", {}) if candidates else {}
                resp_parts = content_obj.get("parts") or []
                finish_reason = candidates[0].get("finishReason") if candidates else "NO_CANDIDATES"

                text_chunks = []
                function_calls = []
                for p in resp_parts:
                    if p.get("thought") is True:
                        continue
                    if "text" in p:
                        text_chunks.append(p["text"])
                    if "functionCall" in p:
                        function_calls.append(p["functionCall"])

                usage_raw = data.get("usageMetadata") or {}
                prompt_tokens = int(usage_raw.get("promptTokenCount") or 0)
                cand_tokens = int(usage_raw.get("candidatesTokenCount") or 0)
                thought_tokens = int(usage_raw.get("thoughtsTokenCount") or 0)
                total_tokens = int(usage_raw.get("totalTokenCount") or (prompt_tokens + cand_tokens + thought_tokens))
                cost = estimate_cost_usd(candidate_model, prompt_tokens, cand_tokens + thought_tokens)

                usage_entry = {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "case_id": case_id,
                    "stage": stage,
                    "model": candidate_model,
                    "prompt_tokens": prompt_tokens,
                    "output_tokens": cand_tokens,
                    "thinking_tokens": thought_tokens,
                    "total_tokens": total_tokens,
                    "estimated_cost_usd": cost,
                    "latency_sec": latency,
                    "finish_reason": finish_reason,
                }
                _log_usage(usage_entry)

                return {
                    "text": "".join(text_chunks).strip(),
                    "function_calls": function_calls,
                    "raw_content": content_obj,
                    "model": candidate_model,
                    "usage": usage_entry,
                    "finish_reason": finish_reason,
                }
            except urllib.error.HTTPError as e:
                err_text = e.read().decode("utf-8", errors="replace")
                last_error = f"{candidate_model} HTTP {e.code}: {err_text[:300]}"
                if e.code == 404:
                    break
                if e.code in (429, 500, 502, 503, 504):
                    if attempt < max_retries - 1:
                        wait_s = _extract_retry_seconds(err_text, attempt)
                        print(f"  [wait] {candidate_model} returned {e.code}; retrying in {wait_s:.0f}s...")
                        time.sleep(wait_s)
                        continue
                    break
                raise RuntimeError(last_error) from None
            except (urllib.error.URLError, TimeoutError) as e:
                last_error = f"{candidate_model} network error: {e}"
                if attempt < max_retries - 1:
                    time.sleep(2 ** (attempt + 1))
                    continue
                break

    raise RuntimeError(f"All Gemini models failed. Last error: {last_error}")


if __name__ == "__main__":
    print("Checking available Flash models on your key...")
    flash_models = [m for m in list_generate_models() if "flash" in m.lower()]
    print("Available Flash models:", flash_models[:12])
    print("\nSending quick test prompt...")
    res = call_gemini("Reply with exactly: Gemini connected!", stage="connection_test", max_output_tokens=64)
    print("Model used:", res["model"])
    print("Reply:", res["text"])
    print("Tokens:", res["usage"]["total_tokens"])