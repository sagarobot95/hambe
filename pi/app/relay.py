#!/usr/bin/env python3
"""Relay connections: relay.py <listen> <target>, each unix:/path or tcp:127.0.0.1:port."""
import os
import socket
import sys
import threading


def address(spec):
    kind, rest = spec.split(":", 1)
    if kind == "unix":
        return socket.AF_UNIX, rest
    host, port = rest.rsplit(":", 1)
    return socket.AF_INET, (host, int(port))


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


def link(client, target):
    family, addr = address(target)
    with client, socket.socket(family) as up:
        try:
            up.connect(addr)
        except OSError:
            return
        t = threading.Thread(target=pump, args=(client, up), daemon=True)
        t.start()
        pump(up, client)
        t.join()


def main(listen, target):
    family, addr = address(listen)
    lst = socket.socket(family)
    if family == socket.AF_INET:
        lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    lst.bind(addr)
    if family == socket.AF_UNIX:
        os.chmod(addr, 0o600)
    lst.listen(16)
    while True:
        threading.Thread(target=link, args=(lst.accept()[0], target), daemon=True).start()


if __name__ == "__main__":
    main(*sys.argv[1:])
