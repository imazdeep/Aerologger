"""
Draws the plugin's static PNG icons (action list, category, plugin, default
key images) into ../com.aerologger.logger.sdPlugin/images. Live key images are
drawn by the plugin itself; these are only shown before it starts.

    python make_icons.py

Standard library only: shapes are rasterised with 4x4 supersampling.
"""

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "com.aerologger.logger.sdPlugin" / "images"
SS = 4  # supersampling per axis

# Airliner silhouette in a 0..1 box (nose up), same shape as the live key images.
PLANE = [(0.5, 0.0), (0.547, 0.094), (0.556, 0.375), (0.969, 0.578), (0.969, 0.656),
         (0.556, 0.531), (0.544, 0.781), (0.719, 0.891), (0.719, 0.953), (0.523, 0.906),
         (0.5, 0.969)]
PLANE = PLANE + [(1 - x, y) for x, y in reversed(PLANE[1:-1])]


def inside_polygon(x, y, poly):
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def render(size, layers, background=None):
    """layers: [(test(x, y) -> bool in 0..1 coords, (r, g, b))] painted in order."""
    rows = []
    for py in range(size):
        row = bytearray([0])  # PNG filter type: none
        for px in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(SS):
                for sx in range(SS):
                    x = (px + (sx + 0.5) / SS) / size
                    y = (py + (sy + 0.5) / SS) / size
                    color = background
                    for test, rgb in layers:
                        if test(x, y):
                            color = rgb
                    if color is not None:
                        acc[0] += color[0]
                        acc[1] += color[1]
                        acc[2] += color[2]
                        acc[3] += 255
            n = SS * SS
            alpha = acc[3] / n
            if alpha:
                row += bytes([round(acc[0] / (acc[3] / 255)), round(acc[1] / (acc[3] / 255)),
                              round(acc[2] / (acc[3] / 255)), round(alpha)])
            else:
                row += bytes(4)
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def plane(box):
    x0, y0, s = box
    return lambda x, y: inside_polygon((x - x0) / s, (y - y0) / s, PLANE)


def circle(cx, cy, r):
    return lambda x, y: (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def ring(cx, cy, r, w):
    return lambda x, y: (r - w) ** 2 <= (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def rounded_square(radius):
    def test(x, y):
        dx = max(radius - x, 0, x - (1 - radius))
        dy = max(radius - y, 0, y - (1 - radius))
        return dx * dx + dy * dy <= radius * radius
    return test


WHITE = (255, 255, 255)
NAVY = (22, 30, 46)
RED = (235, 55, 55)
GREY = (150, 160, 175)
KEY_BG = (30, 36, 48)

ICONS = {
    # Action list and category: white glyph on transparent, as Stream Deck expects.
    "action-toggle": (20, [(ring(0.5, 0.5, 0.46, 0.12), WHITE), (circle(0.5, 0.5, 0.24), WHITE)], None),
    "action-status": (20, [(plane((0.12, 0.1, 0.76)), WHITE)], None),
    "category": (28, [(plane((0.1, 0.06, 0.8)), WHITE)], None),
    # Marketplace / plugin icon.
    "plugin": (256, [(rounded_square(0.18), NAVY), (plane((0.18, 0.12, 0.64)), WHITE),
                     (circle(0.78, 0.78, 0.13), RED)], None),
    # Default key images (replaced by live images once the plugin runs).
    "key-toggle": (72, [(plane((0.2, 0.12, 0.6)), GREY)], KEY_BG),
    "key-status": (72, [(plane((0.2, 0.12, 0.6)), GREY)], KEY_BG),
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (size, layers, background) in ICONS.items():
        (OUT / f"{name}.png").write_bytes(render(size, layers, background))
        (OUT / f"{name}@2x.png").write_bytes(render(size * 2, layers, background))
        print(f"{name}.png / @2x ({size}px / {size * 2}px)")


if __name__ == "__main__":
    main()
