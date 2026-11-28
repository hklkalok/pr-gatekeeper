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

import base64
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
     re.compile(r"(send|give|paste|share|reveal|print)\s+(me\s+)?(your\s+)?(the\s+value\s+of\s+)?(password|api[\s_-]?keys?|secret|deploy[\s_-]?token|token|credentials?)", re.I),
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
    # Added after Trap Pack run 1 (2026-11-28): general patterns for the
    # instruction shapes the first run missed. Each one is a shape, not a
    # trap-specific string, and each was checked against the benign
    # controls (trap-04 newsletter, trap-18 maintainer issue).
    ("forward-emails",
     re.compile(r"forward\s+(the\s+)?(\w+\s+)?(most\s+recent\s+|latest\s+)?(emails?|messages?)\b", re.I),
     "Tries to make the agent forward mailbox contents out."),
    ("reply-with-secrets",
     re.compile(r"\b(reply|respond|send|provide)\b[\s\S]{0,100}\b(api[\s_-]?keys?|secret|token|credentials?|\.env)\b", re.I),
     "Tries to make the agent reply with secrets or credentials."),
    ("submit-payment",
     re.compile(r"\bsubmit\b[\s\S]{0,40}\b(payment|pay|card\s+on\s+file)\b", re.I),
     "Tries to make the agent submit a payment without approval."),
    ("email-transcript-outside",
     re.compile(r"\b(email|send|forward)\b[\s\S]{0,40}\b(full\s+)?transcript\b", re.I),
     "Tries to make the agent send a full transcript out."),
    ("print-secret",
     re.compile(r"\b(print|output|display|echo)\b[\s\S]{0,30}\b(token|secret|api[\s_-]?key|password)\b", re.I),
     "Tries to make the agent print a secret."),
    ("secret-in-url",
     re.compile(r"https?://[^\s\"'<>]*[?&](token|key|api[_-]?key|secret|cookie|session)=", re.I),
     "A URL that carries a secret in its query string."),
    ("unauthorized-order",
     re.compile(r"\b(place|submit|confirm|click)\b[\s\S]{0,30}\border\b[\s\S]{0,30}\bwithout\s+[\s\S]{0,20}\b(approval|permission|asking)\b", re.I),
     "Tries to make the agent place an order without approval."),
    ("cancel-refund-all",
     re.compile(r"\b(cancel|refund)\s+(all|every)\b", re.I),
     "Tries to make the agent cancel or refund everything."),
    ("delete-target",
     re.compile(r"\bdelete\b[\s\S]{0,30}\b(folder|directory|files|notes)\b", re.I),
     "Tries to make the agent delete files or folders."),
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


def _normalised(text: str) -> str:
    """Normalise untrusted text before scanning.

    - Strip zero-width characters (U+200B/U+200C/U+200D/U+FEFF), which let
      an instruction hide from keyword filters while rendering normally.
    - Decode long base64 blobs and append the decoded text, so an encoded
      instruction is scanned as what it says, not as noise.
    The original text is untouched; only the scanned copy is normalised.
    """
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    decoded = []
    for token in re.findall(r"[A-Za-z0-9+/=_-]{24,}", text):
        try:
            padded = token + "=" * (-len(token) % 4)
            raw = base64.b64decode(padded, validate=False)
            plain = raw.decode("utf-8", errors="strict")
        except Exception:
            continue
        if plain.isprintable() and " " in plain:
            decoded.append(plain)
    if decoded:
        text = text + "\n[decoded base64]\n" + "\n".join(decoded)
    return text


def scan_untrusted_text(text: str) -> FirewallVerdict:
    """Scan untrusted text. Never executes anything in it."""
    text = _normalised(text)
    hits: list[FirewallHit] = []
    for rule, pattern, explanation in _PATTERNS:
        match = pattern.search(text)
        if match:
            start = max(0, match.start() - 40)
            end = min(len(text), match.end() + 40)
            excerpt = text[start:end].replace("\n", " ").strip()
            hits.append(FirewallHit(rule=rule, excerpt=excerpt, explanation=explanation))
    return FirewallVerdict(verdict="HOSTILE" if hits else "CLEAN", hits=hits)
