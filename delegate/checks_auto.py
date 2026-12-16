"""Which real checks a module needs, and running them (checks/gnome_check.py, checks/script_check.py)."""
import json
import re
import subprocess
import sys
from pathlib import Path

CHECKS = Path(__file__).resolve().parents[1] / "checks"
GNOME_HINT = re.compile(r"(?i)gnome shell|shell extension|gjs|extension\.js|metadata\.json")
SCRIPT_HINT = re.compile(r"(?i)\b(un)?install(\.sh| script)|setup\.sh|\.sh\b")


def required(wt, module_path, hint_text=""):
    """[(kind, target, then)] for the module in worktree wt."""
    wt = Path(wt)
    base = wt / (module_path or "").strip("/")
    scope = base if base.exists() else (base.parent if base.parent.exists() else wt)
    out = []
    metas = [m for m in scope.rglob("metadata.json")] if scope.is_dir() else []
    for m in metas:
        try:
            if "uuid" in json.loads(m.read_text()):
                out.append(("gnome_extension", str(m.parent), []))
        except ValueError:
            pass
    if not metas and GNOME_HINT.search(hint_text or ""):
        out.append(("gnome_extension", f"{scope}/<extension dir with metadata.json>", []))
    if scope.is_dir():
        search = scope
    else:  # a single-file module: sibling install scripts only if they belong to it
        own = scope.suffix in (".sh", ".service") or re.search(r"(?i)\binstall", hint_text or "")
        search = scope.parent if own else None
    installs = sorted((search.rglob if search == scope else search.glob)("install*.sh")) if search and search.is_dir() else []
    for s in installs:
        un = s.with_name("un" + s.name)
        out.append(("script", str(s), [str(un)] if un.exists() else []))
    if not installs and search and SCRIPT_HINT.search(hint_text or "") and "install" in (hint_text or "").lower():
        out.append(("script", f"{search}/install.sh", [f"{search}/uninstall.sh"]))
    return out


def required_text(wt, module_path, hint_text=""):
    req = required(wt, module_path, hint_text)
    if not req:
        return "REQUIRED REAL CHECKS: none detected for this module (still run plan_checks and the tests)."
    lines = ["REQUIRED REAL CHECKS (call run_check for each, show its verdict; do not merge if any FAILED):"]
    for kind, target, then in req:
        lines.append(f"- run_check(kind='{kind}', target='{target}'" + (f", then={then}" if then else "") + ")")
    return "\n".join(lines)


def run(kind, target, then=()):
    if kind == "gnome_extension":
        cmd = [sys.executable, str(CHECKS / "gnome_check.py"), str(target)]
        timeout = 150
    elif kind == "script":
        cmd = [sys.executable, str(CHECKS / "script_check.py"), str(target)]
        for t in then:
            cmd += ["--then", str(t)]
        timeout = 300
    else:
        return False, f"unknown check kind {kind}"
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"{kind} check timed out"
    return p.returncode == 0, (p.stdout + p.stderr)[-6000:]
