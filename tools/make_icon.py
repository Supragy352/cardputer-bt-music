#!/usr/bin/env python3
"""Draw the 100x100 launcher icon (music note + Bluetooth rune) with no dependencies."""
import struct, sys, zlib

N = 100
BG, FG, ACC = (24, 119, 242), (255, 255, 255), (255, 214, 10)
px = [[(0, 0, 0, 0)] * N for _ in range(N)]

def put(x, y, c):
    if 0 <= x < N and 0 <= y < N:
        px[y][x] = c + (255,)

for y in range(N):           # rounded square
    for x in range(N):
        r, cx, cy = 18, min(max(x, 18), N - 19), min(max(y, 18), N - 19)
        if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
            put(x, y, BG)

def disc(cx, cy, r, c):
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            if (x - cx) ** 2 + ((y - cy) * 1.3) ** 2 <= r * r:
                put(x, y, c)

def rect(x0, y0, x1, y1, c):
    for y in range(y0, y1):
        for x in range(x0, x1):
            put(x, y, c)

def line(x0, y0, x1, y1, w, c):
    steps = max(abs(x1 - x0), abs(y1 - y0)) * 2
    for i in range(steps + 1):
        x = x0 + (x1 - x0) * i / steps
        y = y0 + (y1 - y0) * i / steps
        for dy in range(-w, w + 1):
            for dx in range(-w, w + 1):
                put(int(round(x + dx)), int(round(y + dy)), c)

# Two beamed eighth notes
disc(30, 72, 10, FG); disc(60, 66, 10, FG)
rect(36, 28, 41, 72, FG); rect(66, 22, 71, 66, FG)
for t in range(8):
    line(36, 28 + t, 71, 22 + t, 0, FG)
# Bluetooth rune, top-right
bx, by = 82, 30
line(bx - 6, by - 8, bx + 5, by + 3, 1, ACC); line(bx + 5, by + 3, bx, by + 9, 1, ACC)
line(bx, by + 9, bx, by - 13, 1, ACC); line(bx, by - 13, bx + 5, by - 7, 1, ACC)
line(bx + 5, by - 7, bx - 6, by + 4, 1, ACC)

raw = b"".join(b"\0" + b"".join(struct.pack("BBBB", *p) for p in row) for row in px)
chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0)) \
    + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
open(sys.argv[1] if len(sys.argv) > 1 else "btmusic.png", "wb").write(png)
