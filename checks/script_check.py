#!/usr/bin/env python3
"""Run install/uninstall scripts for real in a sandbox and show exactly what they would do to this machine.

    python3 checks/script_check.py usage/install.sh [--then usage/uninstall.sh] [--json]

Sandbox (bubblewrap): the whole filesystem read-only, a throwaway HOME, private /tmp, no network, own PID space.
Stub commands first on PATH record every call instead of acting: gsettings (keeps a fake settings store),
systemctl, gnome-extensions, journalctl, loginctl, dconf, sudo, apt, apt-get, notify-send.
Two scenarios: a normal GNOME extension list, and the empty form "@as []".
Checks: exit code; every gsettings list it writes parses, keeps the existing entries intact, has no duplicates
or mangled entries; with --then, the uninstall restores the original list. Exit 0 = all good, 1 = problems.
"""
import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCENARIOS = {
    "normal": "['ding@rastersoft.com', 'ubuntu-dock@ubuntu.com', 'tiling-assistant@ubuntu.com']",
    "empty": "@as []",
}
STUBS = ["systemctl", "gnome-extensions", "journalctl", "loginctl", "dconf", "sudo", "apt", "apt-get",
         "notify-send", "busctl"]

GSETTINGS_STUB = r'''#!/bin/bash
store="$STUB_DIR/gsettings.store"
printf '%s\0' gsettings "$@" >> "$STUB_DIR/calls.bin"; printf '\n' >> "$STUB_DIR/calls.bin"
key="$2.$3"
case "$1" in
  get)   if grep -q "^$key=" "$store" 2>/dev/null; then grep "^$key=" "$store" | tail -1 | cut -d= -f2-; else echo "@as []"; fi ;;
  set)   echo "$key=$4" >> "$store" ;;
  reset) echo "$key=@as []" >> "$store" ;;
  *)     ;;
esac
exit 0
'''
GENERIC_STUB = r'''#!/bin/bash
printf '%s\0' "$(basename "$0")" "$@" >> "$STUB_DIR/calls.bin"; printf '\n' >> "$STUB_DIR/calls.bin"
case "$(basename "$0") $1" in
  "systemctl is-active"|"systemctl is-enabled") echo active ;;
  "gnome-extensions list") echo ding@rastersoft.com ;;
esac
exit 0
'''


def parse_list(v):
    v = v.strip()
    if v.startswith("@as"):
        v = v[3:].strip()
    items = ast.literal_eval(v)
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ValueError("not a list of strings")
    return items


def read_calls(path):
    calls = []
    if path.exists():
        for rec in path.read_bytes().split(b"\0\n"):
            parts = [p.decode(errors="replace") for p in rec.split(b"\0") if p != b""]
            if parts:
                calls.append(parts)
    return calls


def snapshot(home):
    return {str(p.relative_to(home)) for p in home.rglob("*") if p.is_file()}


def run_scenario(scripts, scenario, initial):
    work = Path(tempfile.mkdtemp(prefix="hambe-script-"))
    home, stub = work / "home", work / "stub"
    home.mkdir()
    stub.mkdir()
    (stub / "gsettings").write_text(GSETTINGS_STUB)
    for name in STUBS:
        (stub / name).write_text(GENERIC_STUB)
    for f in stub.iterdir():
        f.chmod(0o755)
    (stub / "gsettings.store").write_text(f"org.gnome.shell.enabled-extensions={initial}\n")
    before = snapshot(home)
    results, problems = [], []
    for script in scripts:
        script = Path(script).resolve()
        cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
               "--bind", str(work), str(work), "--ro-bind", str(script.parent), str(script.parent), "--unshare-net", "--unshare-pid", "--die-with-parent",
               "--setenv", "HOME", str(home), "--setenv", "PATH", f"{stub}:/usr/local/bin:/usr/bin:/bin",
               "--setenv", "STUB_DIR", str(stub), "--setenv", "XDG_RUNTIME_DIR", str(work),
               "--unsetenv", "DBUS_SESSION_BUS_ADDRESS", "--unsetenv", "DISPLAY", "--unsetenv", "WAYLAND_DISPLAY",
               "--chdir", str(script.parent), "bash", str(script)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        results.append({"script": str(script), "exit": p.returncode,
                        "stdout": p.stdout[-1500:], "stderr": p.stderr[-1500:]})
        if p.returncode != 0:
            problems.append(f"{script.name} exited {p.returncode}: {p.stderr.strip()[-300:]}")
        if "Read-only file system" in p.stderr:
            problems.append(f"{script.name} tried to write outside $HOME (blocked in the sandbox): see stderr")
    calls = read_calls(stub / "calls.bin")
    orig = parse_list(initial)
    final = None
    for c in calls:
        if c[:2] == ["gsettings", "set"] and len(c) >= 5:
            try:
                new = parse_list(c[4])
            except (ValueError, SyntaxError) as e:
                problems.append(f"gsettings set {c[2]} {c[3]} wrote an unparsable value {c[4]!r} ({e})")
                continue
            if c[2:4] == ["org.gnome.shell", "enabled-extensions"]:
                final = new
                bad = [i for i in new if any(ch in i for ch in "[]'\" ,")]
                if bad:
                    problems.append(f"mangled extension entries written: {bad}")
                if len(new) != len(set(new)):
                    problems.append(f"duplicate entries written: {new}")
                lost = [i for i in orig if i not in new]
                if lost and len(scripts) == 1:
                    problems.append(f"existing extensions dropped: {lost} (they would be disabled)")
    if len(scripts) > 1 and final is not None and sorted(final) != sorted(orig):
        problems.append(f"after {' then '.join(Path(s).name for s in scripts)} the list is {final}, expected {orig}")
    created = sorted(snapshot(home) - before)
    return {"scenario": scenario, "initial": initial, "final_list": final, "runs": results,
            "calls": [" ".join(c) for c in calls if c[0] != "gsettings" or c[1] != "get"],
            "files_in_home": created[:40], "problems": problems, "work": str(work)}


def run(scripts):
    if not shutil.which("bwrap"):
        return {"ok": False, "ran": False, "reason": "bubblewrap (bwrap) is not installed"}
    out = [run_scenario(scripts, name, val) for name, val in SCENARIOS.items()]
    return {"ok": not any(r["problems"] for r in out), "ran": True, "scenarios": out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("--then", action="append", default=[])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = run([a.script] + a.then)
    if a.json:
        print(json.dumps(r, indent=1))
    elif not r["ran"]:
        print(f"SCRIPT CHECK COULD NOT RUN: {r['reason']}")
    else:
        print(f"SCRIPT CHECK {'PASSED' if r['ok'] else 'FAILED'}: {' then '.join([a.script] + a.then)}")
        for s in r["scenarios"]:
            print(f"\n[{s['scenario']} list: {s['initial']}]")
            for c in s["calls"]:
                print(f"  would run: {c}")
            for f in s["files_in_home"][:12]:
                print(f"  would create: ~/{f}")
            if s["final_list"] is not None:
                print(f"  enabled-extensions becomes: {s['final_list']}")
            for p in s["problems"]:
                print(f"  PROBLEM: {p}")
    sys.exit(0 if r.get("ok") else (1 if r.get("ran") else 2))


if __name__ == "__main__":
    main()
