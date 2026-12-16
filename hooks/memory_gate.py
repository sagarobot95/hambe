#!/usr/bin/env python3
"""UserPromptSubmit: the user's memory commands. Only the user can approve lessons or write notes.

  /lessons                       list proposed and approved lessons
  /lessons approve 7 8 | all     approve proposed lessons
  /lessons reject 7              reject a proposed lesson
  /lessons remove 3              retire an approved lesson
  /lesson <text>                 add an approved lesson directly (topics detected from the text)
  /note <text>                   add a note to this project's memory (local only, never sent to the cloud)
  /verdict <module> pass|fail [why]   your judgement of the module's latest build (counts in the track record)
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "delegate"))

import memory  # noqa: E402


def fmt(ls):
    return "\n".join(f"  #{l['id']} [{','.join(l['topics'])}] ({l['status']}) {l['text'][:160]}" for l in ls) or "  (none)"


def main():
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    p = (payload.get("prompt") or "").strip()
    p = re.sub(r"^/hambe:", "/", p)
    if not p.startswith(("/lessons", "/lesson ", "/note ", "/verdict")):
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    if p.startswith("/verdict"):
        m = re.match(r"/verdict\s+([a-z0-9_]+)\s+(pass|ok|good|fail|bad)\b\s*(.*)", p, re.I)
        if not m:
            print("[hambe] Usage: /verdict <module> pass|fail [why]")
            return 0
        ok = m.group(2).lower() in ("pass", "ok", "good")
        memory.record(cwd, "verdict", module=m.group(1), ok=ok, why=m.group(3)[:300])
        print(f"[hambe] Recorded your verdict: {m.group(1)} {'PASS' if ok else 'FAIL'}. It counts in the track record (/report).")
        return 0
    if p.startswith("/note "):
        path = memory.add_note(cwd, p[6:])
        print(f"[hambe] Note saved to this project's memory ({path.parent.name}).")
        return 0
    if p.startswith("/lesson "):
        lid, tops = memory.add_by_user(p[8:])
        print(f"[hambe] Lesson #{lid} saved and approved (topics: {', '.join(tops)}). "
              f"It will be added to future builds on those topics.")
        return 0
    parts = p.split()
    action = parts[1] if len(parts) > 1 else "list"
    ids = ["all-proposed"] if "all" in parts[2:] else [int(x) for x in parts[2:] if x.lstrip("#").isdigit()
                                                         for x in [x.lstrip("#")]]
    if action in ("approve", "reject", "remove"):
        status = {"approve": "approved", "reject": "rejected", "remove": "removed"}[action]
        done = memory.set_status(ids, status)
        print(f"[hambe] Lessons {status}: {', '.join(f'#{i}' for i in done) or 'none matched'}")
        return 0
    print("[hambe] Proposed lessons (waiting for you: /lessons approve <ids> | all, /lessons reject <ids>):\n"
          + fmt(memory.lessons("proposed")) + "\n[hambe] Approved lessons:\n" + fmt(memory.lessons("approved")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
