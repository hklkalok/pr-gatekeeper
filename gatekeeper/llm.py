"""Optional LLM review (OpenAI-compatible chat completions).

The LLM is an enhancement, never a requirement: with no API key or model
configured, the agent runs in rule-engine-only mode and still completes
the full job. When configured, the model is asked to review the diff and
return extra findings in a strict JSON list; anything it returns is
validated against the known schema before it becomes a finding, and its
output is never executed.

The LLM never sees credentials, and its suggestions never bypass the
safety gates in safety.py.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

SYSTEM_PROMPT = (
    "You review pull-request diffs. Reply with a JSON array only, each item "
    "an object with keys: severity (high|medium|low), rule (short id), "
    "path, line (integer, new-file line number), message (one sentence), "
    "suggestion (one sentence). Only report real issues you can point at "
    "in the diff. Never invent file contents. If nothing is wrong, reply []."
)


def review_with_llm(diff_text: str, base_url: str, api_key: str, model: str,
                    timeout_s: int = 60) -> list[dict]:
    """Ask the LLM to review the diff. Returns validated findings (may be empty)."""
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "Review this unified diff:\n\n" + diff_text[:12000]},
        ],
        "temperature": 0,
    }).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Authorization", f"Bearer {api_key}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError):
        return []  # LLM unavailable: rule engine findings still stand.
    try:
        content = payload["choices"][0]["message"]["content"]
        items = json.loads(content)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        return []
    findings: list[dict] = []
    if not isinstance(items, list):
        return []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("severity") not in ("high", "medium", "low"):
            continue
        if not isinstance(item.get("path"), str) or not isinstance(item.get("line"), int):
            continue
        findings.append({
            "severity": item["severity"],
            "rule": str(item.get("rule", "llm-review"))[:40],
            "path": item["path"],
            "line": item["line"],
            "message": str(item.get("message", ""))[:300],
            "suggestion": str(item.get("suggestion", ""))[:300],
        })
    return findings
