"""Secret / PII scanner for anything about to leave the machine. Deterministic regexes, stdlib only.

scan(text) -> list of findings; an empty list means nothing was found. Findings never contain
the secret itself, only its type, line number and a redacted preview.
"""
import os
import re

from common import config

_HOME = os.path.expanduser("~")

PATTERNS = [
    ("private_key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    ("aws_access_key", r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github_token", r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    ("api_key_sk", r"\bsk-(ant-)?[A-Za-z0-9_\-]{20,}"),
    ("google_api_key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    ("slack_token", r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    ("jwt", r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    ("url_with_credentials", r"\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:[^\s@/]+@"),
    ("secret_assignment",
     # (?<![a-z]) instead of \b so DB_PASSWORD / AWS_SECRET / GH_TOKEN also match
     r"(?i)(?<![a-z])(pass(word|wd)?|pwd|secret|token|api[_\-]?key|access[_\-]?key|auth[_\-]?key|client[_\-]?secret)"
     r"(?![a-z])\s*[:=]\s*['\"]?[^\s'\"]{4,}"),
    ("password_phrase", r"(?i)(?<![a-z])(password|passwd|passcode|pwd)(?![a-z])\s+(is\s+|=\s*|:\s*)?['\"]?[^\s'\".,;]{4,}"),
    ("email", r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
    ("private_path", re.escape(_HOME) + r"(/|\b)"),
    ("ipv4_private", r"\b(10\.\d{1,3}|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"),
]
_COMPILED = [(name, re.compile(rx)) for name, rx in PATTERNS]


def _allowed(match_text, allow):
    return any(re.search(a, match_text) for a in allow)


def scan(text, source="prompt"):
    cfg = config("policy").get("scanner", {})
    disabled = set(cfg.get("disabled", []))
    allow = cfg.get("allow", [])
    findings = []
    for lineno, line in enumerate(text.splitlines() or [text], 1):
        for name, rx in _COMPILED:
            if name in disabled:
                continue
            for m in rx.finditer(line):
                if _allowed(m.group(0), allow):
                    continue
                s = m.group(0)
                preview = s[:4] + "…" if len(s) > 6 else "…"
                findings.append({"type": name, "source": source, "line": lineno, "preview": preview})
    return findings


def format_findings(findings, limit=10):
    lines = [f"- {f['type']} in {f['source']} line {f['line']} ({f['preview']})" for f in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"- … {len(findings) - limit} more")
    return "\n".join(lines)
