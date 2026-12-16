#!/usr/bin/env python3
"""Records the USER's builder choices into hambe.yaml. The model can never write that file.

  pre    PreToolUse  AskUserQuestion: block if the model pre-filled "answers" (that would skip asking you).
  post   PostToolUse AskUserQuestion: read your answers from the harness and write hambe.yaml.
  prompt UserPromptSubmit: "/assign collector=local gnome_shell=claude rest=agy" or "/assign accept".
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "delegate"))

import project  # noqa: E402

LOG = project.STATE / "run" / "assign-hook.log"


def _log(obj):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(obj)[:4000] + "\n")
    except OSError:
        pass


def _answers(payload):
    """Find {question_text: answer} wherever the harness put it."""
    for src in (payload.get("tool_response"), payload.get("tool_input")):
        if isinstance(src, dict):
            a = src.get("answers")
            if isinstance(a, dict) and a:
                return a
        if isinstance(src, str):
            try:
                d = json.loads(src)
                if isinstance(d, dict) and isinstance(d.get("answers"), dict):
                    return d["answers"]
            except ValueError:
                pass
    # Last resort: text like '"Who builds module «x» ...?"="Claude"'
    text = json.dumps(payload.get("tool_response", ""))
    found = dict(re.findall(r'(Who builds module «[a-z0-9_]+»[^"=]*?)\\?"\s*=\s*\\?"([^"\\]+)', text))
    return found


def _report(applied, skipped, path):
    lines = [f"[hambe] Saved your builder choices to {path}:"] if applied else []
    lines += [f"  {m}: {e['builder']}" + (f" ({e['model']})" if e.get("model") else "") for m, e in applied.items()]
    if skipped:
        lines.append(f"[hambe] Not saved (unknown module or unclear answer): {', '.join(skipped)}")
    return "\n".join(lines)


def post(payload):
    pend = project.read_pending()
    answers = _answers(payload)
    _log({"event": "post", "has_pending": bool(pend), "answer_count": len(answers),
          "response_type": type(payload.get("tool_response")).__name__})
    if not pend or not answers:
        return 0
    choices, unclear = {}, []
    for q, a in answers.items():
        m = project.QUESTION_RX.search(q)
        if not m:
            continue
        mid = m.group(1)
        sugg = (pend["modules"].get(mid) or {}).get("suggestion")
        c = project.parse_choice(str(a), sugg)
        (choices.__setitem__(mid, c) if c else unclear.append(mid))
    if not choices and not unclear:
        return 0
    path, applied, skipped = project.save_assignments(choices, "AskUserQuestion")
    msg = _report(applied, skipped + unclear, path)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": msg}}))
    return 0


def pre(payload):
    ti = payload.get("tool_input") or {}
    if ti.get("answers"):
        print("Hambe: don't pre-fill 'answers' in AskUserQuestion. The user must answer the questions themselves.",
              file=sys.stderr)
        return 2
    return 0


def prompt(payload):
    p = (payload.get("prompt") or "").strip()
    if not p.startswith(("/assign", "/hambe:assign")):
        return 0
    pend = project.read_pending()
    if not pend:
        print("[hambe] /assign: there is no /implement in progress in this session. Run /implement <plan.md> first.")
        return 0
    args = p.split(None, 1)[1] if " " in p else ""
    mods = pend["modules"]
    choices, unclear = {}, []
    if args.strip().lower() in ("accept", "accept all", "all recommended"):
        for mid, info in mods.items():
            choices[mid] = (info["suggestion"]["builder"], info["suggestion"].get("model"))
    else:
        # "a=claude opus b=agy carbon high rest=local": each value runs until the next "name=".
        pairs = re.findall(r"([a-z0-9_]+)\s*=\s*(.*?)(?=\s+[a-z0-9_]+\s*=|$)", args.lower().strip())
        rest = None
        for mid, val in pairs:
            if mid in ("rest", "others", "all"):
                rest = val
                continue
            c = project.parse_choice(val, (mods.get(mid) or {}).get("suggestion"))
            (choices.__setitem__(mid, c) if c else unclear.append(mid))
        if rest:
            for mid, info in mods.items():
                if mid not in choices:
                    c = project.parse_choice(rest, info["suggestion"])
                    if c:
                        choices[mid] = c
    path, applied, skipped = project.save_assignments(choices, "/assign")
    print(_report(applied, skipped + unclear, path) or "[hambe] /assign: nothing recognised. "
          "Use e.g. /assign collector=local gnome_shell=claude rest=agy")
    return 0


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    return {"pre": pre, "post": post, "prompt": prompt}.get(mode, lambda _p: 0)(payload)


if __name__ == "__main__":
    sys.exit(main())
