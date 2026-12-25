#!/usr/bin/env python3
"""Draw the plain app icons (an H on orange) as loose files, without any library. usage: icons.py <folder>"""
import struct
import sys
import zlib
from pathlib import Path


def png(n):
    rows = b""
    for y in range(n):
        rows += b"\0"
        for x in range(n):
            u, v = x / n, y / n
            bar = (0.28 < u < 0.39 or 0.61 < u < 0.72) and 0.25 < v < 0.75 or 0.3 < u < 0.7 and 0.445 < v < 0.555
            k = (u + v) / 2
            rows += bytes((7, 9, 8)) if bar else bytes((0xFD, round(0x80 + (0x4F - 0x80) * k), round(0x36 + (0x2A - 0x36) * k)))
    c = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + c(b"IHDR", struct.pack(">2I5B", n, n, 8, 2, 0, 0, 0)) + c(b"IDAT", zlib.compress(rows)) + c(b"IEND", b"")


for name, size in (("AppIcon60x60@2x", 120), ("AppIcon60x60@3x", 180), ("AppIcon76x76@2x~ipad", 152), ("HambeIcon", 360)):
    Path(sys.argv[1], f"{name}.png").write_bytes(png(size))
