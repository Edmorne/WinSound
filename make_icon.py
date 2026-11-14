"""WinSound ikonunu (PNG) uretir: AirPlay tarzi - ic ice yaylar ve altta ucgen."""

import math
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP = (64, 170, 255)     # ust renk (acik mavi)
BOTTOM = (22, 82, 220)   # alt renk (koyu mavi)
WHITE = (255, 255, 255)
SS = 3                   # kenar yumusatma icin alt ornekleme

CX, CY = 0.5, 0.546      # yaylarin merkezi = ucgenin tepesi (sekil dikeyde ortali)
RINGS = (0.11, 0.21, 0.31)
RING_W = 0.045
GAP_DEG = 46             # alttaki bosluk (asagi yonden her iki yana)


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def in_shape(u, v):
    # ucgen: tepe merkezde, taban asagida
    top = CY + 0.02
    if top <= v <= top + 0.22:
        half = (v - top) / 0.22 * 0.15
        if abs(u - CX) <= half:
            return True
    dx, dy = u - CX, v - CY
    r = math.hypot(dx, dy)
    # asagi yone gore aci
    ang = math.degrees(math.atan2(dx, dy))  # 0 = tam asagi
    if abs(ang) < GAP_DEG:
        return False
    for R in RINGS:
        if abs(r - R) <= RING_W / 2:
            return True
    return False


def pixel(x, y, s):
    bg = mix(TOP, BOTTOM, y / s)
    hits = 0
    for i in range(SS):
        for j in range(SS):
            u = (x + (i + 0.5) / SS) / s
            v = (y + (j + 0.5) / SS) / s
            hits += in_shape(u, v)
    return tuple(round(c) for c in mix(bg, WHITE, hits / (SS * SS)))


def write_png(path: Path, s: int):
    rows = bytearray()
    for y in range(s):
        rows.append(0)
        for x in range(s):
            rows.extend(pixel(x, y, s))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", s, s, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


if __name__ == "__main__":
    write_png(HERE / "icon-180.png", 180)
    write_png(HERE / "icon-512.png", 512)
    print("ikonlar yazildi")
