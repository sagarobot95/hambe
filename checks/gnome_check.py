#!/usr/bin/env python3
"""Load a GNOME Shell extension in a throwaway headless GNOME Shell and report whether it really runs.

    python3 checks/gnome_check.py <extension_dir> [--seconds 6] [--json]

Isolation: its own D-Bus session, its own dconf/settings, a temp HOME and XDG dirs, no display (headless,
virtual monitor), plain "user" mode (no Ubuntu extensions). Nothing touches the real desktop or settings.
Exit 0 = extension ACTIVE with no errors; 1 = it failed (error shown); 2 = the check itself couldn't run.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

STATES = {1: "ACTIVE", 2: "INACTIVE", 3: "ERROR", 4: "OUT_OF_DATE", 5: "DOWNLOADING", 6: "INITIALIZED",
          7: "DISABLING", 8: "ENABLING"}

INNER = r'''
set -u
gsettings set org.gnome.shell enabled-extensions "['$UUID']"
gsettings set org.gnome.shell disable-user-extensions false
gnome-shell --headless --wayland --no-x11 --mode=user --virtual-monitor 1280x800 \
    --wayland-display "hambe-check-$$" > "$WORK/shell.log" 2>&1 &
pid=$!
ok=0
for i in $(seq 1 40); do
    sleep 0.5
    if gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
         --method org.freedesktop.DBus.Peer.Ping >/dev/null 2>&1; then ok=1; break; fi
done
sleep "$SECONDS_WAIT"   # let enable() run and the first timers/async reads fire
gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
    --method org.gnome.Shell.Extensions.GetExtensionInfo "$UUID" > "$WORK/info.txt" 2>&1
# Disable it too: catches errors in disable() (leaked timers, destroyed actors).
gsettings set org.gnome.shell enabled-extensions "[]"
sleep 1
kill $pid 2>/dev/null; wait $pid 2>/dev/null
echo "$ok" > "$WORK/started"
'''


def parse_info(text):
    m = re.search(r"'state': <([\d.]+)>", text)
    e = re.search(r"'error': <'((?:[^'\\]|\\.)*)'>", text)
    return (int(float(m.group(1))) if m else None), (e.group(1) if e else "")


def run(ext_dir, seconds=6):
    ext = Path(ext_dir).expanduser().resolve()
    meta = json.loads((ext / "metadata.json").read_text())
    uuid = meta["uuid"]
    if not shutil.which("gnome-shell") or not shutil.which("dbus-run-session"):
        return {"ok": False, "ran": False, "reason": "gnome-shell or dbus-run-session not installed"}
    work = Path(tempfile.mkdtemp(prefix="hambe-gnome-"))
    home = work / "home"
    for d in ("data/gnome-shell/extensions", "config", "cache", "state", "run"):
        (home / d).mkdir(parents=True, exist_ok=True)
    os.chmod(home / "run", 0o700)
    shutil.copytree(ext, home / "data/gnome-shell/extensions" / uuid)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "USER", "LOGNAME")}
    env.update(HOME=str(home), XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "config"),
               XDG_CACHE_HOME=str(home / "cache"), XDG_STATE_HOME=str(home / "state"),
               XDG_RUNTIME_DIR=str(home / "run"), XDG_CURRENT_DESKTOP="GNOME", XDG_SESSION_TYPE="wayland",
               UUID=uuid, WORK=str(work), SECONDS_WAIT=str(seconds))
    try:
        subprocess.run(["dbus-run-session", "--", "bash", "-c", INNER], env=env, capture_output=True, text=True,
                       timeout=90 + seconds)
    except subprocess.TimeoutExpired:
        return {"ok": False, "ran": False, "reason": "timed out starting the test GNOME Shell", "work": str(work)}
    started = (work / "started").read_text().strip() == "1" if (work / "started").exists() else False
    info = (work / "info.txt").read_text() if (work / "info.txt").exists() else ""
    log = (work / "shell.log").read_text(errors="replace") if (work / "shell.log").exists() else ""
    state, error = parse_info(info)
    tag = re.compile(re.escape(uuid) + r"|JS ERROR|JS WARNING|Gjs-CRITICAL|TypeError|ReferenceError|SyntaxError", re.I)
    lines = log.splitlines()
    relevant = []
    for i, ln in enumerate(lines):
        if tag.search(ln) and ("ding@" not in ln):
            relevant.extend(lines[i:i + 3])
    relevant = list(dict.fromkeys(l for l in relevant if l.strip()))[:25]
    ok = started and state == 1 and not error
    js_errors = [l for l in relevant if re.search(r"JS ERROR|TypeError|ReferenceError|SyntaxError", l)]
    if ok and any(uuid in l or "extension.js" in l for l in js_errors):
        ok = False
    return {"ok": ok, "ran": started, "uuid": uuid, "state": STATES.get(state, state), "error": error,
            "log": relevant, "work": str(work)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ext_dir")
    ap.add_argument("--seconds", type=int, default=6)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = run(a.ext_dir, a.seconds)
    if a.json:
        print(json.dumps(r, indent=1))
    else:
        if not r.get("ran"):
            print(f"GNOME CHECK COULD NOT RUN: {r.get('reason', 'test shell did not start')} (logs: {r.get('work')})")
        else:
            print(f"GNOME CHECK {'PASSED' if r['ok'] else 'FAILED'}: {r['uuid']} state={r['state']}"
                  + (f" error={r['error']}" if r["error"] else ""))
            for ln in r["log"]:
                print("  " + ln)
    sys.exit(0 if r.get("ok") else (1 if r.get("ran") else 2))


if __name__ == "__main__":
    main()
