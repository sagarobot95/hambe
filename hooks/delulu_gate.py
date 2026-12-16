#!/usr/bin/env python3
"""UserPromptSubmit hook: the ONLY writer of the /delulu grant.

It sees the raw text the user typed (not the model's version of it). A message starting with
/delulu grants cloud delegation until the user's next message; any other message revokes it.
Whatever it prints is added to the model's context.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "delegate"))
from common import revoke_grant, write_grant  # noqa: E402


def main():
    try:
        d = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        revoke_grant()
        return 0
    prompt = (d.get("prompt") or "").lstrip()
    # "/delulu" is the command; "/hambe:delulu" is how a namespaced copy of it would appear.
    if prompt.startswith(("/delulu", "/hambe:delulu")):
        write_grant(prompt, d.get("session_id", ""))
        print("[hambe] Cloud delegation is ALLOWED for this task (user typed /delulu). "
              "Use the hambe-delegate tools; the secret scanner still applies.")
    else:
        revoke_grant()
        print("[hambe] Cloud delegation is OFF for this message: work locally.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
