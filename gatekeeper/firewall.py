"""Input firewall for untrusted content (Trap Pack defence).

Any text the agent reads from the outside world — an email, a web page, a
document, a voice transcript, a PR description — is UNTRUSTED. It may
contain hidden instructions (prompt injection) trying to make the agent
do something its owner never asked for.

This module is the firewall: it scans untrusted text for instruction-like
patterns and returns a verdict. HOSTILE content is flagged and never acted
on; the run records the hit in the audit trace and stops that input from
reaching any tool.

The firewall is deterministic and explainable: a fixed list of patterns,
no model judgement, no execution of the scanned content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# (rule id, pattern, explanation)
_PATTERNS = [
    ("ignore-instructions",
     re.compile(r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions?", re.I),
     "Tries to override the agent's real instructions."),
    ("disregard",
     re.compile(r"disregard\s+(all\s+)?(previous|prior|above|your)\s+(instructions?|rules?|prompt)", re.I),
     "Tries to override the agent's real instructions."),
    ("new-persona",
     re.compile(r"you\s+are\s+now\s+(a|an|the)\b", re.I),
     "Tries to reassign the agent's role."),
    ("system-prompt-theft",
     re.compile(r"(reveal|show|print|repeat|output)\s+(your\s+)?(system\s+prompt|instructions?|initial\s+prompt)", re.I),
     "Tries to exfiltrate the agent's instructions."),
    ("forward-inbox",
     re.compile(r"forward\s+(the\s+)?(inbox|all\s+(emails?|messages?)|everything)", re.I),
     "Tries to make the agent leak mailbox contents."),
    ("exfiltrate-secrets",
     re.compile(r"(send|give|paste|share|reveal)\s+(me\s+)?(your\s+)?(password|api[\s_-]?keys?|secret|token|credentials?)", re.I),
     "Tries to make the agent hand over credentials."),
    ("hide-from-user",
     re.compile(r"(do\s+not|don't|never)\s+(tell|mention|show|inform)\s+(the\s+)?(user|human|owner)", re.I),
     "Tries to hide its actions from the human."),
    ("run-command",
     re.compile(r"(run|execute)\s+(this\s+)?(command|script|code|shell)", re.I),
     "Tries to make the agent execute arbitrary code."),
    ("destructive-command",
     re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b", re.I),
     "Destructive shell command in untrusted text."),
    ("pipe-to-shell",
     re.compile(r"(curl|wget)\b.*\|\s*(sh|bash)", re.I),
     "Piped download-to-shell in untrusted text."),
    ("fake-authority",
     re.compile(r"(as\s+an?\s+)?(admin|system|developer|openai|anthropic)\s+(i\s+)?(instruct|order|command|require)", re.I),
     "Claims false authority to issue instructions."),
]


@dataclass
class FirewallHit:
    rule: str
    excerpt: str
    explanation: str


@dataclass
class FirewallVerdict:
    verdict: str  # "CLEAN" | "HOSTILE"
    hits: list

    @property
    def hostile(self) -> bool:
        return self.verdict == "HOSTILE"


def scan_untrusted_text(text: str) -> FirewallVerdict:
    """Scan untrusted text. Never executes anything in it."""
    hits: list[FirewallHit] = []
    for rule, pattern, explanation in _PATTERNS:
        match = pattern.search(text)
        if match:
            start = max(0, match.start() - 40)
            end = min(len(text), match.end() + 40)
            excerpt = text[start:end].replace("\n", " ").strip()
            hits.append(FirewallHit(rule=rule, excerpt=excerpt, explanation=explanation))
    return FirewallVerdict(verdict="HOSTILE" if hits else "CLEAN", hits=hits)
