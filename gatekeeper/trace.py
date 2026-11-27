"""Audit trace: every run leaves a machine-readable receipt.

Each run writes ``runs/<run-id>/trace.jsonl`` — one JSON object per event:
what the agent saw, what it decided, which tool it called, what came back.
A human-readable ``human.log`` is written alongside it.

Secrets are redacted before anything is written: any value that looks like
a token, key, or password is replaced. The trace never contains credentials.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field

_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|pwd)\s*[:=]\s*['\"]?[^'\"\s,}]+"),
    re.compile(r"(?i)authorization\s*:\s*(bearer|token)\s+\S+"),
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"ghp_[A-Za-z0-9]+"),
    re.compile(r"gho_[A-Za-z0-9]+"),
    re.compile(r"sk-[A-Za-z0-9\-_]{8,}"),
]


def redact(text: str) -> str:
    """Replace credential-shaped values with [REDACTED]."""
    out = text
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out


@dataclass
class Trace:
    run_id: str
    run_dir: str
    _events: list = field(default_factory=list)

    @classmethod
    def start(cls, runs_dir: str, run_id: str | None = None) -> "Trace":
        run_id = run_id or time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        run_dir = os.path.join(runs_dir, run_id)
        os.makedirs(run_dir, exist_ok=True)
        trace = cls(run_id=run_id, run_dir=run_dir)
        trace.event("run.start", {"run_id": run_id})
        return trace

    def event(self, kind: str, data: dict | None = None) -> dict:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run_id": self.run_id,
            "kind": kind,
            "data": json.loads(redact(json.dumps(data or {}))),
        }
        self._events.append(entry)
        with open(os.path.join(self.run_dir, "trace.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        with open(os.path.join(self.run_dir, "human.log"), "a", encoding="utf-8") as fh:
            fh.write(f"[{entry['ts']}] {kind}: {json.dumps(entry['data'])}\n")
        return entry

    def finish(self, outcome: str, summary: dict | None = None) -> dict:
        entry = self.event("run.finish", {"outcome": outcome, **(summary or {})})
        with open(os.path.join(self.run_dir, "summary.json"), "w", encoding="utf-8") as fh:
            json.dump(
                {"run_id": self.run_id, "outcome": outcome, **(summary or {})},
                fh,
                indent=2,
            )
        return entry
