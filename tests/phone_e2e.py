#!/usr/bin/env python3
"""End-to-end check of the phone's way into the Hambe app: pairing, projects, threads, questions, Stop, and Hambe's rules,
through the real gateway (without Tailscale). Run: python3 tests/phone_e2e.py [seconds to stay open for a manual look]"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import app_e2e as a
import pi_e2e as t
from pi_e2e import HAMBE, TMP, check

a.PORT = 8796


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("hambe", timeout=40)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(40)
        self.sock.connect(self.path)


class Phone:
    def __init__(self, path):
        self.path, self.token = path, None

    def __call__(self, method, url, body=None, token=None):
        c = Unix(self.path)
        key = token or self.token
        c.request(method, url, json.dumps(body) if body is not None else None, {"Authorization": f"Bearer {key}"} if key else {})
        r = c.getresponse()
        return r.status, json.loads(r.read())

    def thread(self, w, i):
        from urllib.parse import quote
        return self("GET", f"/v1/thread?workspace={quote(w)}&id={i}")[1]

    def until(self, test, what, s=20):
        end = time.time() + s
        while time.time() < end:
            r = test()
            if r:
                return r
            time.sleep(0.15)
        raise SystemExit(f"timeout waiting for {what}: {json.dumps(self('GET', '/v1/projects'))[:1500]}")


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), a.Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake = TMP / "bin"
    fake.mkdir()
    (fake / "claude").write_text(f"#!/bin/sh\necho claude >> {TMP}/cloud-calls\necho '{json.dumps({'subtype': 'success', 'result': 'CLOUD ANSWER', 'usage': {}})}'\n")
    (fake / "claude").chmod(0o755)
    env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", HAMBE_COLIBRI_URL=f"http://127.0.0.1:{srv.server_port}",
               HAMBE_STATE=str(TMP / "state"), HAMBE_RUNS=str(TMP / "runs"), XDG_DATA_HOME=str(TMP / "data"), HAMBE_LAYA="off",
               HAMBE_APP_WINDOW="0", HAMBE_APP_PORT=str(a.PORT), HAMBE_PHONE="1")
    proj = TMP / "proj"
    proj.mkdir()
    subprocess.run("git init -q && echo hi > a.txt && git add -A && git -c user.name=t -c user.email=t@example.com commit -qm init", shell=True, cwd=proj, check=True)
    with a.App(env, str(proj)) as app:
        mounts = json.loads(subprocess.run(["docker", "inspect", app.app], capture_output=True, text=True).stdout)[0]["Mounts"]
        sock = next(m["Source"] for m in mounts if m["Destination"] == "/hambe/phone-sock") + "/api"
        ph = Phone(sock)
        for _ in range(100):
            if Path(sock).exists():
                break
            time.sleep(0.1)
        scenario(app, ph, proj, env)


def scenario(app, ph, proj, env):
    pair = lambda: subprocess.run([str(HAMBE / "bin/hambe"), "--pair"], env=env, capture_output=True, text=True).stdout.split("one phone: ")[1].split()[0]  # noqa: E731
    calls = lambda: len((TMP / "cloud-calls").read_text().split()) if (TMP / "cloud-calls").exists() else 0  # noqa: E731
    r = [ph("GET", "/v1/projects")[0], ph("POST", "/v1/send", {"text": "x"}, "wrong")[0], ph("POST", "/v1/pair", {"code": "AAAAAAAA"})[0]]
    check("a phone that isn't paired gets nothing", r == [401, 401, 403], r)
    code = pair()
    bad = [ph("POST", "/v1/pair", {"code": "AAAA-AAAA"})[0] for _ in range(5)]
    check("five wrong codes end the pairing", bad == [403] * 5 and ph("POST", "/v1/pair", {"code": code})[0] == 403, bad)
    code = pair()
    s, r = ph("POST", "/v1/pair", {"code": code.lower(), "name": "test phone"})
    ph.token = r.get("token")
    check("the right code pairs, once", s == 200 and ph("POST", "/v1/pair", {"code": code})[0] == 403, r)
    stored = (Path(env["XDG_DATA_HOME"]) / "hambe-app/phone/gate/devices.json")
    check("the laptop keeps no usable copy of the phone's key", ph.token not in stored.read_text() and stored.stat().st_mode & 0o77 == 0)

    lap = app.new("THREAD-L", "on the laptop")
    app.results("THREAD-L", 0)
    d = ph.until(lambda: (lambda x: x[1] if x[0] == 200 and x[1]["projects"] and x[1]["projects"][0]["threads"] else None)(ph("GET", "/v1/projects")), "the projects")
    w = d["projects"][0]["id"]
    check("the phone sees the same projects and threads", d["projects"][0]["name"] == "proj" and d["projects"][0]["threads"][0]["id"] == lap, d)

    chat = next((p for p in d["projects"] if p.get("chat")), None)
    check("the phone knows which space is for chats", chat and chat["name"] == "Chats" and not d["projects"][0]["chat"], d)
    a.SCRIPTS["THREAD-Q"] = [("bash", {"command": "touch chat.txt"}), "Only the web here."]
    s, r = ph("POST", "/v1/threads", {"workspace": chat["id"], "text": "from the phone THREAD-Q"})
    th = ph.until(lambda: (lambda x: x if x["status"] == "idle" and "Only the web here." in [m["text"] for m in x["items"]] else None)(ph.thread(chat["id"], r["id"])), "the chat")
    check("a chat from the phone has the web and no commands", "web search on" in th["note"] and "chat.txt" not in str(list(proj.iterdir())), th)

    a.SCRIPTS["THREAD-P"] = [("bash", {"command": "touch phone.txt"}), ("bash", {"command": "touch no.txt"}), ("bash", {"command": "claude -p hi"}), "All done."]
    s, r = ph("POST", "/v1/threads", {"workspace": w, "text": "from the phone THREAD-P"})
    check("the phone starts a thread", s == 200 and r.get("id"), r)
    i = r["id"]
    q = ph.until(lambda: ph.thread(w, i).get("question"), "the question")
    check("Hambe's question reaches the phone", "touch phone.txt" in q["title"] and "Yes" in q["options"] and not (proj / "phone.txt").exists(), q)
    check("only an offered answer counts", ph("POST", "/v1/answer", {"workspace": w, "id": i, "requestId": q["requestId"], "value": "Sure"})[0] == 409)
    ph("POST", "/v1/answer", {"workspace": w, "id": i, "requestId": q["requestId"], "value": "Yes"})
    q2 = ph.until(lambda: (lambda x: x if x and x["requestId"] != q["requestId"] else None)(ph.thread(w, i).get("question")), "the second question")
    check("an old question can't be answered again", ph("POST", "/v1/answer", {"workspace": w, "id": i, "requestId": q["requestId"], "value": "Yes"})[0] == 409)
    ph("POST", "/v1/answer", {"workspace": w, "id": i, "requestId": q2["requestId"], "value": "No"})
    th = ph.until(lambda: (lambda x: x if x["status"] == "idle" and x["items"][-1]["text"] == "Used 3 tools" else None)(ph.thread(w, i)), "the thread to finish")
    kinds = [x["kind"] for x in th["items"]]
    check("your Yes and No are followed on the laptop", (proj / "phone.txt").exists() and not (proj / "no.txt").exists())
    check("the phone shows the conversation, with blocked commands", kinds == ["user", "tool", "tool", "tool", "hambe", "note"] and th["items"][4]["text"] == "All done." and "hambe guard" in json.dumps(th), th)
    st = app.state()
    check("the laptop's own open thread didn't change", st["selectedSessionId"] == lap, st["selectedSessionId"])

    d = ("delegate", {"provider": "claude", "model": "haiku", "prompt": "Explain MAVLink."})
    a.SCRIPTS["THREAD-P"] = [d, "Refused."]
    ph("POST", "/v1/send", {"workspace": w, "id": i, "text": "ask Claude"})
    ph.until(lambda: (lambda x: x["status"] == "idle" and "Refused." in [m["text"] for m in x["items"]])(ph.thread(w, i)), "the refusal")
    check("no cloud from the phone without /delulu", calls() == 0)
    a.SCRIPTS["THREAD-P"] = [d, "Answered."]
    ph("POST", "/v1/send", {"workspace": w, "id": i, "text": "/delulu ask Claude"})
    ph.until(lambda: (lambda x: x["status"] == "idle" and "Answered." in [m["text"] for m in x["items"]])(ph.thread(w, i)), "the cloud answer")
    check("/delulu typed on the phone opens it for one task", calls() == 1)

    rev = ph("GET", f"/v1/thread?workspace={w}&id={i}")[1]["rev"]
    time.sleep(0.6)
    rev = ph("GET", "/v1/wait?since=0")[1]["rev"]
    t0, got = time.time(), []
    th = threading.Thread(target=lambda: got.append((ph("GET", f"/v1/wait?since={rev}")[1]["rev"], time.time() - t0)))
    th.start()
    time.sleep(1)
    a.SCRIPTS["THREAD-P"] = [("bash", {"command": "sleep 388"})]
    ph("POST", "/v1/send", {"workspace": w, "id": i, "text": "wait"})
    th.join(30)
    check("news reaches a waiting phone at once", got and got[0][0] != rev and got[0][1] < 5, got)
    q = ph.until(lambda: ph.thread(w, i).get("question"), "the question")
    ph("POST", "/v1/answer", {"workspace": w, "id": i, "requestId": q["requestId"], "value": "Yes"})
    ps = lambda: app.inside(app.worker, "cat /proc/[0-9]*/cmdline | tr '\\0' ' '").stdout  # noqa: E731
    ph.until(lambda: "sleep 388" in ps(), "the command")
    ph("POST", "/v1/stop", {"workspace": w, "id": i})
    ph.until(lambda: "sleep 388" not in ps() and ph.thread(w, i)["status"] != "running", "Stop")
    check("Stop on the phone stops it on the laptop", True)
    ph("POST", "/v1/archive", {"workspace": w, "id": i})
    ph.until(lambda: all(x["id"] != i for x in ph("GET", "/v1/projects")[1]["projects"][0]["threads"]), "archiving")
    r = [ph("GET", "/v1/thread?workspace=/etc&id=x")[0], ph("POST", "/v1/threads", {"workspace": "/etc", "text": "x"})[0], ph("GET", "/etc/passwd")[0],
         ph("POST", "/v1/send", {"workspace": w, "id": i, "text": "x" * 300000})[0]]
    check("nonsense is refused", r == [409, 409, 404, 413], r)
    subprocess.run([str(HAMBE / "bin/hambe"), "--unpair"], env=env, capture_output=True)
    check("--unpair shuts the phone out at once", ph("GET", "/v1/projects")[0] == 401)
    print(app.inside(app.app, "cat /tmp/phone.log").stdout[-600:])


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{'ALL PASSED' if not t.FAILED else f'{len(t.FAILED)} FAILED'}")
    sys.exit(bool(t.FAILED))
