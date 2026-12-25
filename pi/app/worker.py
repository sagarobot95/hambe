#!/usr/bin/env python3
"""The app's git and terminal, run in the worker container.

A project's git settings can start programs, and agents can change those settings. So the app has no git of its own:
`git` and `worker-shell` there are this file, which hands its input and output to `worker.py serve` in the worker,
where the agents' commands run anyway. Nothing goes the other way.
"""
import array
import fcntl
import json
import os
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
import tty

SOCK = "/hambe/worker/sock"


def serve():
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    lst.bind(SOCK)
    os.chmod(SOCK, 0o600)
    lst.listen(32)
    while True:
        threading.Thread(target=run, args=(lst.accept()[0],), daemon=True).start()


def run(conn):
    fds = []
    code = 125
    try:
        data, anc, _flags, _addr = conn.recvmsg(4, socket.CMSG_SPACE(3 * 4))
        for _level, _type, raw in anc:
            fds += array.array("i", raw[: len(raw) // 4 * 4])
        size = struct.unpack("!I", data)[0]
        body = b""
        while len(body) < size:
            body += conn.recv(size - len(body))
        m = json.loads(body)
        env = {**os.environ, **m["env"]}
        code = shell(conn, m, env, fds) if m["shell"] else git(conn, m, env, fds)
    except Exception as e:  # noqa: BLE001
        if len(fds) == 3:
            os.write(fds[2], f"worker: {e}\n".encode())
    finally:
        for f in fds:
            os.close(f)
        try:
            conn.sendall(struct.pack("!i", code))
        except OSError:
            pass
        conn.close()


def git(conn, m, env, fds):
    p = subprocess.Popen(["git", *m["args"]], cwd=m["cwd"], env=env, stdin=fds[0], stdout=fds[1], stderr=fds[2],
                         start_new_session=True)

    def watch():    # the app gave up on it
        try:
            conn.recv(1)
        except OSError:
            pass
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)

    threading.Thread(target=watch, daemon=True).start()
    return p.wait()


def shell(conn, m, env, fds):
    master, slave = pty.openpty()
    p = subprocess.Popen(["bash", "-i"], cwd=m["cwd"], env={**env, "SHELL": "/bin/bash"}, stdin=slave, stdout=slave,
                         stderr=slave, start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
    os.close(slave)
    size = None
    try:
        while True:
            now = fcntl.ioctl(fds[0], termios.TIOCGWINSZ, b"\0" * 8)
            if now != size:
                size = now
                fcntl.ioctl(master, termios.TIOCSWINSZ, size)
            ready = select.select([fds[0], master, conn], [], [], 0.3)[0]
            if conn in ready:
                break
            for src, dst in ((fds[0], master), (master, fds[1])):
                if src in ready:
                    data = os.read(src, 65536)
                    if not data:
                        return p.wait()
                    os.write(dst, data)
    except OSError:     # the shell ended
        pass
    finally:
        os.close(master)
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGHUP)
    try:
        return p.wait(5)
    except subprocess.TimeoutExpired:
        p.kill()
        return p.wait()


def ask(is_shell):
    keep = {k: v for k, v in os.environ.items() if k.startswith("GIT_") or k in ("TERM", "LANG", "COLORTERM")}
    body = json.dumps({"shell": is_shell, "args": sys.argv[1:], "cwd": os.getcwd(), "env": keep}).encode()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(SOCK)
    s.sendmsg([struct.pack("!I", len(body))], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [0, 1, 2]))])
    s.sendall(body)
    old = termios.tcgetattr(0) if is_shell else None
    try:
        if old:
            tty.setraw(0, termios.TCSANOW)     # not the default, which drops what was typed already
        r = s.recv(4)
    finally:
        if old:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
    code = struct.unpack("!i", r)[0] if len(r) == 4 else 125
    sys.exit(128 - code if code < 0 else code)


if __name__ == "__main__":
    name = os.path.basename(sys.argv[0])
    if name == "worker.py" and sys.argv[1:] == ["serve"]:
        serve()
    ask(name == "worker-shell")
