#!/usr/bin/env python3
"""Host side of Hambe on Pi. Pi runs in a container; Hambe's rules, state and the cloud CLIs stay out here.

usage: bridge.py <socket>     (started by bin/hambe; cwd = the project, HAMBE_* set)

One JSON object per line: {"id", "op", ...} -> {"id", ...}
  tools                    the hambe-delegate tool list
  call   {name, args}      run one of those tools                 -> {text, isError}
  prompt {prompt}          the raw text the USER typed: /delulu, /assign, /lessons ... -> {text}
  guard  {tool, input}     may this Bash/Edit/Write run?          -> {block, reason}
  ask    {input, answers}  the USER's answers to AskUserQuestion  -> {text}
  exec   {command}         only with HAMBE_WORKER (the app): run it in that container -> {part}... {code}
  kill   {of}              stop that exec
  end                      this conversation is over
Every message also has "s" (the conversation) and "cwd" (its folder, which must be inside HAMBE_ROOTS): the app has
many conversations on one connection, and each gets its own session, /delulu grant and hambe-delegate.

The socket accepts ONE connection, Pi's own, made at start before the model has said anything. Then it is closed and
removed, so nothing the model runs in the container can reach these operations (e.g. to forge a /delulu).
Every failure counts as "no".

Next to it, <socket>.model relays to the local model (colibri), the only thing on the laptop the container may reach:
it has its own network, because sharing the laptop's would also share the desktop's display.
"""
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

HAMBE_DIR = Path(os.environ.get("HAMBE_DIR") or Path(__file__).resolve().parents[1])
ROOTS = [Path(p).resolve() for p in (os.environ.get("HAMBE_ROOTS") or os.getcwd()).split(":")]
WORKER = os.environ.get("HAMBE_WORKER", "")
CHATS = os.environ.get("HAMBE_CHATS", "")      # the app's folder for chats: web search without /delulu, and no files, commands or builds
CHAT_TOOLS = ("web_search", "delegate")        # delegate still needs /delulu
CONNECT_WAIT_S = 120
HOOK_TIMEOUT_S = 30
NOT_IN_CHATS = "Chats can only search the web and plan. Work on files and commands belongs in a project."


class Conversation:
    """One chat: its folder, its session id, its own grant, and its own hambe-delegate (background builds live there)."""

    def __init__(self, key, cwd, private):
        self.cwd = cwd
        base = os.environ.get("HAMBE_SESSION", "")
        self.grant = Path(private) / f"grant-{uuid.uuid4().hex}.json"
        self.env = dict(os.environ, HAMBE_SESSION=f"{base}-{key}", HAMBE_GRANT_FILE=str(self.grant),
                        HAMBE_PENDING_FILE=str(self.grant.with_name(self.grant.name.replace("grant", "pending"))))
        self.lock, self.proc, self.n = threading.Lock(), None, 0
        self.chat = bool(CHATS) and (cwd == Path(CHATS).resolve() or Path(CHATS).resolve() in cwd.parents)
        self.env["HAMBE_CHAT"] = "1" if self.chat else ""

    def revoke(self):
        self.grant.unlink(missing_ok=True)

    def hook(self, script, args, payload):
        p = subprocess.run([sys.executable, str(HAMBE_DIR / "hooks" / script), *args], input=json.dumps(payload),
                           capture_output=True, text=True, timeout=HOOK_TIMEOUT_S, env=self.env, cwd=self.cwd)
        return p.returncode, p.stdout.strip(), p.stderr.strip()

    def delegate(self, method, params):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = subprocess.Popen([sys.executable, str(HAMBE_DIR / "delegate" / "server.py")], env=self.env,
                                             cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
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

    def close(self):
        self.revoke()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class Bridge:
    def __init__(self, private):
        self.private, self.lock = private, threading.Lock()
        self.conversations, self.running = {}, {}

    def conversation(self, m):
        cwd = Path(m.get("cwd") or os.getcwd()).resolve()
        if not any(cwd == r or r in cwd.parents for r in ROOTS):
            raise RuntimeError(f"{cwd} is not one of the folders Hambe was given")
        key = str(m.get("s") or "main")
        with self.lock:
            c = self.conversations.get(key)
            if c is None or c.cwd != cwd:
                if c:
                    c.close()
                c = self.conversations[key] = Conversation(key, cwd, self.private)
            return c

    def op_tools(self, _m, c, _emit):
        tools = c.delegate("tools/list", {})["tools"]
        if c.chat:
            tools = [dict(t, description=t["description"].replace("Needs /delulu. ", "")) for t in tools if t["name"] in CHAT_TOOLS]
        return {"tools": tools}

    def op_call(self, m, c, _emit):
        if c.chat and (m["name"] not in CHAT_TOOLS or (m.get("args") or {}).get("context_files")):
            return {"text": NOT_IN_CHATS, "isError": True}
        r = c.delegate("tools/call", {"name": m["name"], "arguments": m.get("args") or {}})
        return {"text": "\n".join(x.get("text", "") for x in r["content"]), "isError": bool(r.get("isError"))}

    def op_prompt(self, m, c, _emit):
        payload = {"prompt": m["prompt"], "cwd": str(c.cwd)}
        out = []
        try:
            for script, args in (("delulu_gate.py", []), ("assign_capture.py", ["prompt"]), ("memory_gate.py", [])):
                rc, text, err = c.hook(script, args, payload)
                if rc:
                    raise RuntimeError(f"{script} failed: {err[-300:]}")
                if not (c.chat and script == "delulu_gate.py" and "OFF" in text):
                    out.append(text)
        except Exception:
            c.revoke()
            raise
        return {"text": "\n".join(t for t in out if t)}

    def op_guard(self, m, c, _emit):
        if c.chat:
            return {"block": True, "reason": NOT_IN_CHATS}
        try:
            rc, _out, err = c.hook("guard_tools.py", [], {"tool_name": m["tool"], "tool_input": m["input"]})
        except Exception as e:  # noqa: BLE001
            return {"block": True, "reason": f"[hambe guard] could not check this: {e}"}
        return {"block": rc != 0, "reason": err}

    def op_ask(self, m, c, _emit):
        rc, _out, err = c.hook("assign_capture.py", ["pre"], {"tool_input": m["input"]})
        if rc:
            raise RuntimeError(err)
        if not m.get("answers"):
            return {"text": ""}
        rc, out, err = c.hook("assign_capture.py", ["post"], {"tool_input": m["input"],
                                                             "tool_response": {"answers": m["answers"]}})
        if rc:
            raise RuntimeError(f"saving the answers failed: {err[-300:]}")
        return {"text": json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""}

    def op_exec(self, m, c, emit):
        if not WORKER:
            raise RuntimeError("no worker container")
        if c.chat:
            raise RuntimeError(NOT_IN_CHATS)
        mark = f"HAMBE_EXEC={uuid.uuid4().hex}"
        self.running[m["id"]] = mark
        try:
            p = subprocess.Popen(["docker", "exec", "-e", mark, "-w", str(c.cwd), WORKER, "bash", "-c", m["command"]],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            while data := p.stdout.read1(65536):
                emit({"part": base64.b64encode(data).decode()})
            return {"code": p.wait()}
        finally:
            self.running.pop(m["id"], None)

    def op_kill(self, m, _c, _emit):
        mark = self.running.get(m["of"])
        if mark:    # everything that command started has the mark in its environment
            subprocess.run(["docker", "exec", WORKER, "bash", "-c", "for d in /proc/[0-9]*; do grep -qzx -- \"$0\" $d/environ "
                            "2>/dev/null && kill -9 ${d#/proc/}; done; true", mark], capture_output=True, timeout=20)
        return {}

    def op_end(self, _m, c, _emit):
        with self.lock:
            self.conversations = {k: v for k, v in self.conversations.items() if v is not c}
        c.close()
        return {}

    def handle(self, m, emit):
        op = getattr(self, f"op_{m.get('op')}", None)
        if op is None:
            return {"error": f"unknown op {m.get('op')!r}"}
        try:
            return op(m, self.conversation(m), emit)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{e.__class__.__name__}: {e}"}

    def close(self):
        for c in self.conversations.values():
            c.close()


def relay_model(path):
    url = urlsplit(os.environ.get("COLIBRI_URL", "http://127.0.0.1:8000"))
    lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    lst.bind(path)
    os.chmod(path, 0o600)
    lst.listen(16)

    def pump(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        for s, how in ((b, socket.SHUT_WR), (a, socket.SHUT_RD)):
            try:
                s.shutdown(how)
            except OSError:
                pass

    def link(client):
        with client:
            try:
                model = socket.create_connection((url.hostname, url.port or 80), timeout=10)
            except OSError:
                return
            with model:
                model.settimeout(None)
                up = threading.Thread(target=pump, args=(client, model), daemon=True)
                up.start()
                pump(model, client)
                client.close()
                model.close()

    while True:
        threading.Thread(target=link, args=(lst.accept()[0],), daemon=True).start()


def serve(path):
    threading.Thread(target=relay_model, args=(path + ".model",), daemon=True).start()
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
    wlock = threading.Lock()

    def send(m, r):
        with wlock:
            try:
                conn.sendall((json.dumps({**r, "id": m.get("id")}) + "\n").encode())
            except OSError:
                pass

    # Next to the socket's folder, which the container sees; this one it does not.
    with tempfile.TemporaryDirectory(prefix="private-", dir=Path(path).parents[1]) as private:
        bridge = Bridge(private)
        try:
            for line in conn.makefile("r", encoding="utf-8", newline="\n"):
                m = json.loads(line)
                threading.Thread(target=lambda m=m: send(m, bridge.handle(m, lambda r: send(m, r))), daemon=True).start()
        finally:
            bridge.close()


if __name__ == "__main__":
    try:
        serve(sys.argv[1])
    except TimeoutError:
        sys.exit("hambe bridge: Pi never connected")
