#!/usr/bin/env python3
"""Host side of Hambe on Pi. Pi runs in a container; Hambe's rules, state and the cloud CLIs stay out here.

usage: bridge.py <socket>     (started by bin/hambe; cwd = the project, HAMBE_* set)

One JSON object per line: {"id", "op", ...} -> {"id", ...}
  tools                    the hambe-delegate tool list
  call   {name, args}      run one of those tools                 -> {text, isError}
  prompt {prompt}          the raw text the USER typed: /delulu, /assign, /lessons ... -> {text}
  guard  {tool, input}     may this Bash/Edit/Write run?          -> {block, reason}
  ask    {input, answers}  the USER's answers to AskUserQuestion  -> {text}

The socket accepts ONE connection, Pi's own, made at start before the model has said anything. Then it is closed and
removed, so nothing the model runs in the container can reach these operations (e.g. to forge a /delulu).
Every failure counts as "no".
"""
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

HAMBE_DIR = Path(os.environ.get("HAMBE_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(HAMBE_DIR / "delegate"))
from common import revoke_grant  # noqa: E402

CONNECT_WAIT_S = 120
HOOK_TIMEOUT_S = 30


def hook(script, args, payload):
    p = subprocess.run([sys.executable, str(HAMBE_DIR / "hooks" / script), *args], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=HOOK_TIMEOUT_S)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


class Delegate:
    """hambe-delegate (delegate/server.py), kept running: background builds live inside it."""

    def __init__(self):
        self.lock, self.proc, self.n = threading.Lock(), None, 0

    def request(self, method, params):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen([sys.executable, str(HAMBE_DIR / "delegate" / "server.py")],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            self.n += 1
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("hambe-delegate stopped")
        d = json.loads(line)
        if "error" in d:
            raise RuntimeError(d["error"].get("message", "error"))
        return d["result"]

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Bridge:
    def __init__(self):
        self.delegate = Delegate()
        self.cwd = os.getcwd()

    def op_tools(self, _m):
        return {"tools": self.delegate.request("tools/list", {})["tools"]}

    def op_call(self, m):
        r = self.delegate.request("tools/call", {"name": m["name"], "arguments": m.get("args") or {}})
        return {"text": "\n".join(c.get("text", "") for c in r["content"]), "isError": bool(r.get("isError"))}

    def op_prompt(self, m):
        payload = {"prompt": m["prompt"], "cwd": self.cwd}
        out = []
        try:
            for script, args in (("delulu_gate.py", []), ("assign_capture.py", ["prompt"]), ("memory_gate.py", [])):
                rc, text, err = hook(script, args, payload)
                if rc:
                    raise RuntimeError(f"{script} failed: {err[-300:]}")
                out.append(text)
        except Exception:
            revoke_grant()
            raise
        return {"text": "\n".join(t for t in out if t)}

    def op_guard(self, m):
        try:
            rc, _out, err = hook("guard_tools.py", [], {"tool_name": m["tool"], "tool_input": m["input"]})
        except Exception as e:  # noqa: BLE001
            return {"block": True, "reason": f"[hambe guard] could not check this: {e}"}
        return {"block": rc != 0, "reason": err}

    def op_ask(self, m):
        rc, _out, err = hook("assign_capture.py", ["pre"], {"tool_input": m["input"]})
        if rc:
            raise RuntimeError(err)
        if not m.get("answers"):
            return {"text": ""}
        rc, out, err = hook("assign_capture.py", ["post"], {"tool_input": m["input"],
                                                           "tool_response": {"answers": m["answers"]}})
        if rc:
            raise RuntimeError(f"saving the answers failed: {err[-300:]}")
        return {"text": json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""}

    def handle(self, m):
        op = getattr(self, f"op_{m.get('op')}", None)
        if op is None:
            return {"error": f"unknown op {m.get('op')!r}"}
        try:
            return op(m)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{e.__class__.__name__}: {e}"}


def serve(path):
    lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    lst.bind(path)
    os.chmod(path, 0o600)
    lst.listen(1)
    lst.settimeout(CONNECT_WAIT_S)
    try:
        conn, _ = lst.accept()
    finally:
        lst.close()
        os.unlink(path)
    conn.settimeout(None)
    bridge, wlock = Bridge(), threading.Lock()

    def work(m):
        r = json.dumps({**bridge.handle(m), "id": m.get("id")}) + "\n"
        with wlock:
            try:
                conn.sendall(r.encode())
            except OSError:
                pass

    try:
        for line in conn.makefile("r", encoding="utf-8", newline="\n"):
            threading.Thread(target=work, args=(json.loads(line),), daemon=True).start()
    finally:
        revoke_grant()
        bridge.delegate.stop()


if __name__ == "__main__":
    try:
        serve(sys.argv[1])
    except TimeoutError:
        sys.exit("hambe bridge: Pi never connected")
