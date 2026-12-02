#!/usr/bin/env python3
"""Cutest Kitten Picture Showdown — make.fun entry.

Renders one original AI-generated kitten picture (procedurally drawn,
pure Python 3.13 standard library, no network, no external files) and
writes it to /output/entry.png.

Scene: a warm golden-hour portrait of an orange tabby kitten looking
up with huge glossy eyes while a tiny butterfly rests on its ear —
an endearing face that reads in the first second, with a small fresh
moment (the butterfly) beyond a plain portrait.

Gate: PNG, 1024x1024, well under 1 MiB.
"""

import math
import os
import struct
import time
import zlib

W = 1024
H = 1024


# ---------------------------------------------------------------- helpers

def clamp01(v):
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


def lerp(a, b, t):
    return a + (b - a) * t


def smoothstep(a, b, x):
    t = clamp01((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def hash2(ix, iy):
    """Deterministic pseudo-random value in [0, 1) from integer coords."""
    h = (ix * 374761393 + iy * 668265263) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return h / 4294967296.0


def vnoise(x, y):
    """Smooth value noise in [0, 1)."""
    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy
    sx = fx * fx * (3.0 - 2.0 * fx)
    sy = fy * fy * (3.0 - 2.0 * fy)
    a = hash2(ix, iy)
    b = hash2(ix + 1, iy)
    c = hash2(ix, iy + 1)
    d = hash2(ix + 1, iy + 1)
    return lerp(lerp(a, b, sx), lerp(c, d, sx), sy)


class Img:
    def __init__(self, w, h):
        self.w = w
        self.h = h
        self.px = bytearray(w * h * 3)

    def blend(self, x, y, r, g, b, a):
        if a <= 0.0:
            return
        if x < 0 or y < 0 or x >= self.w or y >= self.h:
            return
        i = (y * self.w + x) * 3
        if a >= 1.0:
            self.px[i] = r
            self.px[i + 1] = g
            self.px[i + 2] = b
        else:
            ia = 1.0 - a
            self.px[i] = int(self.px[i] * ia + r * a + 0.5)
            self.px[i + 1] = int(self.px[i + 1] * ia + g * a + 0.5)
            self.px[i + 2] = int(self.px[i + 2] * ia + b * a + 0.5)

    def get(self, x, y):
        i = (y * self.w + x) * 3
        return self.px[i], self.px[i + 1], self.px[i + 2]


def soft_disc(img, cx, cy, r, color, alpha=1.0, soft=2.0):
    """Filled circle with a soft anti-aliased edge."""
    x0 = max(0, int(cx - r - soft - 1))
    x1 = min(img.w - 1, int(cx + r + soft + 1))
    y0 = max(0, int(cy - r - soft - 1))
    y1 = min(img.h - 1, int(cy + r + soft + 1))
    rr, gg, bb = color
    for y in range(y0, y1 + 1):
        dy = (y - cy) / r
        for x in range(x0, x1 + 1):
            dx = (x - cx) / r
            d = math.sqrt(dx * dx + dy * dy)
            cov = clamp01((1.0 - d) / (soft / r) + 0.5) if soft > 0 else (1.0 if d <= 1.0 else 0.0)
            if cov > 0.0:
                img.blend(x, y, rr, gg, bb, alpha * cov)


def soft_ellipse(img, cx, cy, rx, ry, color, alpha=1.0, soft=2.5,
                 rot=0.0, fur=0.0):
    """Filled ellipse, optionally rotated, with a soft edge.

    fur > 0 modulates the outline radius with deterministic noise so
    the edge reads as fluffy fur instead of a hard vector shape.
    """
    x0 = max(0, int(cx - rx - soft - 3))
    x1 = min(img.w - 1, int(cx + rx + soft + 3))
    y0 = max(0, int(cy - ry - soft - 3))
    y1 = min(img.h - 1, int(cy + ry + soft + 3))
    rr, gg, bb = color
    cosr = math.cos(rot)
    sinr = math.sin(rot)
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            px = x - cx
            py = y - cy
            # rotate point into ellipse frame
            ux = (px * cosr + py * sinr) / rx
            uy = (-px * sinr + py * cosr) / ry
            d = math.sqrt(ux * ux + uy * uy)
            if fur > 0.0:
                ang = math.atan2(uy, ux)
                n = vnoise(math.cos(ang) * 2.0 + 7.3,
                           math.sin(ang) * 2.0 + 3.1)
                d = d / (1.0 + fur * (n - 0.5))
            cov = clamp01((1.0 - d) / (soft / min(rx, ry)) + 0.5)
            if cov > 0.0:
                img.blend(x, y, rr, gg, bb, alpha * cov)


def soft_tri(img, p0, p1, p2, color, alpha=1.0, soft=2.5):
    """Filled triangle with a soft edge (barycentric coverage)."""
    xs = [p0[0], p1[0], p2[0]]
    ys = [p0[1], p1[1], p2[1]]
    x0 = max(0, int(min(xs) - soft - 1))
    x1 = min(img.w - 1, int(max(xs) + soft + 1))
    y0 = max(0, int(min(ys) - soft - 1))
    y1 = min(img.h - 1, int(max(ys) + soft + 1))
    rr, gg, bb = color

    def edge(ax, ay, bx, by, x, y):
        return (x - ax) * (by - ay) - (y - ay) * (bx - ax)

    area = edge(p0[0], p0[1], p1[0], p1[1], p2[0], p2[1])
    if area == 0:
        return
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            w0 = edge(p1[0], p1[1], p2[0], p2[1], x, y) / area
            w1 = edge(p2[0], p2[1], p0[0], p0[1], x, y) / area
            w2 = edge(p0[0], p0[1], p1[0], p1[1], x, y) / area
            m = min(w0, w1, w2)
            # distance to the nearest edge, approximated in pixels
            cov = clamp01(m * 60.0 / soft + 0.5)
            if cov > 0.0 and m > -0.05:
                img.blend(x, y, rr, gg, bb, alpha * cov)


def draw_line(img, x0, y0, x1, y1, color, alpha=0.8, width=2.0):
    """Thin anti-aliased line segment drawn as a chain of discs."""
    dist = math.hypot(x1 - x0, y1 - y0)
    steps = max(2, int(dist / 1.5))
    for i in range(steps + 1):
        t = i / steps
        x = x0 + (x1 - x0) * t
        y = y0 + (y1 - y0) * t
        soft_disc(img, x, y, width, color, alpha, soft=1.5)


def draw_curve(img, pts, color, alpha=0.8, width=2.0):
    """Polyline through pts (list of (x, y)) as soft discs."""
    for a, b in zip(pts, pts[1:]):
        draw_line(img, a[0], a[1], b[0], b[1], color, alpha, width)


def quad_bez(p0, p1, p2, n=24):
    out = []
    for i in range(n + 1):
        t = i / n
        mt = 1.0 - t
        x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        out.append((x, y))
    return out


# ---------------------------------------------------------------- scene

def draw_background(img):
    # Warm vertical gradient: cream top -> peach bottom.
    top = (255, 233, 214)
    mid = (255, 214, 178)
    bot = (255, 196, 158)
    for y in range(H):
        t = y / (H - 1)
        if t < 0.55:
            f = t / 0.55
            r = int(lerp(top[0], mid[0], f))
            g = int(lerp(top[1], mid[1], f))
            b = int(lerp(top[2], mid[2], f))
        else:
            f = (t - 0.55) / 0.45
            r = int(lerp(mid[0], bot[0], f))
            g = int(lerp(mid[1], bot[1], f))
            b = int(lerp(mid[2], bot[2], f))
        row = y * W * 3
        for x in range(W):
            i = row + x * 3
            img.px[i] = r
            img.px[i + 1] = g
            img.px[i + 2] = b
    # Golden glow behind the kitten, upper centre-right.
    soft_disc(img, 640, 330, 420, (255, 246, 220), alpha=0.55, soft=180)
    soft_disc(img, 512, 470, 560, (255, 240, 210), alpha=0.25, soft=220)
    # Soft out-of-focus bokeh dots for depth.
    bokeh = [
        (140, 150, 46, (255, 255, 255), 0.20),
        (880, 120, 60, (255, 220, 180), 0.18),
        (920, 830, 52, (255, 200, 190), 0.16),
        (90, 830, 70, (255, 235, 200), 0.14),
        (830, 260, 26, (255, 255, 255), 0.22),
        (180, 420, 30, (255, 210, 170), 0.12),
    ]
    for (x, y, r, c, a) in bokeh:
        soft_disc(img, x, y, r, c, alpha=a, soft=r * 0.9)


def draw_ears(img):
    # Outer ears: rounded triangles, orange fur — tall enough to
    # clear the head's crown.
    soft_tri(img, (262, 340), (322, 112), (458, 306), (240, 150, 84), 1.0)
    soft_tri(img, (566, 306), (702, 112), (762, 340), (240, 150, 84), 1.0)
    # Inner ears: soft pink.
    soft_tri(img, (306, 312), (332, 158), (424, 292), (247, 163, 163), 1.0)
    soft_tri(img, (600, 292), (692, 158), (718, 312), (247, 163, 163), 1.0)
    # Ear fluff: pale tufts at the base of each ear.
    soft_disc(img, 358, 306, 26, (253, 220, 180), alpha=0.9, soft=10)
    soft_disc(img, 666, 306, 26, (253, 220, 180), alpha=0.9, soft=10)


def draw_head(img):
    cx, cy, rx, ry = 512, 552, 332, 300
    x0 = max(0, int(cx - rx - 6))
    x1 = min(W - 1, int(cx + rx + 6))
    y0 = max(0, int(cy - ry - 6))
    y1 = min(H - 1, int(cy + ry + 6))
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            px = (x - cx) / rx
            py = (y - cy) / ry
            d = math.sqrt(px * px + py * py)
            if d > 1.02:
                continue
            # Fluffy outline: noise-modulated radius.
            ang = math.atan2(py, px)
            n = vnoise(math.cos(ang) * 2.0 + 7.3,
                       math.sin(ang) * 2.0 + 3.1)
            d = d / (1.0 + 0.045 * (n - 0.5))
            cov = clamp01((1.0 - d) / (2.5 / min(rx, ry)) + 0.5)
            if cov <= 0.0:
                continue
            # Fur gradient: warm orange crown -> cream chin.
            t = clamp01((y - (cy - ry)) / (2 * ry))
            r = int(lerp(246, 253, t))
            g = int(lerp(165, 226, t))
            b = int(lerp(92, 178, t))
            # Fur speckle: fine deterministic texture (subtle).
            sp = vnoise(x * 0.20, y * 0.20)
            f = 1.0 + (sp - 0.5) * 0.05
            r = max(0, min(255, int(r * f)))
            g = max(0, min(255, int(g * f)))
            b = max(0, min(255, int(b * f)))
            img.blend(x, y, r, g, b, cov)
    # Cream muzzle / chin patch (very soft blend into the fur).
    soft_ellipse(img, 512, 680, 150, 104, (253, 232, 196), 0.90, soft=46)
    soft_ellipse(img, 512, 754, 92, 62, (253, 238, 210), 0.90, soft=32)
    # Forehead tabby stripes: soft curved bars.
    soft_ellipse(img, 512, 328, 17, 54, (217, 127, 51), 0.55, soft=8, rot=0.10)
    soft_ellipse(img, 452, 342, 14, 46, (217, 127, 51), 0.50, soft=8, rot=0.38)
    soft_ellipse(img, 572, 342, 14, 46, (217, 127, 51), 0.50, soft=8, rot=-0.38)
    # Cheek stripes.
    soft_ellipse(img, 268, 572, 10, 34, (217, 127, 51), 0.35, soft=7, rot=0.5)
    soft_ellipse(img, 756, 572, 10, 34, (217, 127, 51), 0.35, soft=7, rot=-0.5)
    # Cheek blush.
    soft_ellipse(img, 330, 648, 46, 26, (248, 150, 140), 0.32, soft=16)
    soft_ellipse(img, 694, 648, 46, 26, (248, 150, 140), 0.32, soft=16)


def draw_eye(img, cx, cy):
    # Dark rim, then amber iris with radial shading, tall pupil,
    # and two glossy highlights — the "melt" factor.
    soft_disc(img, cx, cy, 71, (120, 70, 30), alpha=0.9, soft=3)
    x0 = int(cx - 64)
    x1 = int(cx + 64)
    y0 = int(cy - 64)
    y1 = int(cy + 64)
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            dx = (x - cx) / 62.0
            dy = (y - cy) / 62.0
            d = math.sqrt(dx * dx + dy * dy)
            if d > 1.0:
                continue
            cov = clamp01((1.0 - d) / 0.05 + 0.5)
            # Iris: deep amber edge -> bright gold centre.
            r = int(lerp(232, 150, d))
            g = int(lerp(168, 80, d))
            b = int(lerp(62, 18, d))
            img.blend(x, y, r, g, b, cov)
    # Tall oval pupil.
    soft_ellipse(img, cx, cy, 21, 36, (16, 10, 8), 1.0, soft=3)
    # Glossy highlights: big one upper-left, small one lower-right.
    soft_disc(img, cx - 24, cy - 26, 14, (255, 255, 255), alpha=0.95, soft=4)
    soft_disc(img, cx + 19, cy + 21, 6, (255, 255, 255), alpha=0.85, soft=3)
    # Upper lid line for a soft sleepy-cute look.
    draw_curve(img, quad_bez((cx - 62, cy - 36), (cx, cy - 66), (cx + 62, cy - 36)),
               (150, 90, 40), alpha=0.45, width=3.0)


def draw_face(img):
    draw_eye(img, 396, 522)
    draw_eye(img, 628, 522)
    # Tiny pink nose: soft rounded triangle.
    soft_tri(img, (488, 616), (536, 616), (512, 650), (239, 138, 138), 1.0)
    soft_disc(img, 512, 620, 12, (239, 138, 138), alpha=1.0, soft=4)
    # Philtrum + little "w" mouth.
    draw_line(img, 512, 650, 512, 670, (170, 100, 70), alpha=0.7, width=2.5)
    draw_curve(img, quad_bez((512, 670), (488, 688), (470, 672)),
               (170, 100, 70), alpha=0.7, width=2.5)
    draw_curve(img, quad_bez((512, 670), (536, 688), (554, 672)),
               (170, 100, 70), alpha=0.7, width=2.5)
    # Whiskers: three fine curves per cheek, white with soft alpha.
    for (sx, sy, ex, ey, cx, cy) in [
        (330, 650, 150, 610, 235, 616),
        (330, 672, 152, 658, 236, 658),
        (330, 692, 158, 710, 240, 706),
        (694, 650, 874, 610, 789, 616),
        (694, 672, 872, 658, 788, 658),
        (694, 692, 866, 710, 784, 706),
    ]:
        draw_curve(img, quad_bez((sx, sy), (cx, cy), (ex, ey)),
                   (255, 250, 240), alpha=0.75, width=2.0)


def draw_butterfly(img):
    # A tiny butterfly resting on the right ear — the fresh moment.
    bx, by = 694, 214
    # Wings: soft lavender ellipses, slightly tilted.
    soft_ellipse(img, bx - 20, by - 15, 25, 16, (178, 168, 242), 0.95, soft=5, rot=0.5)
    soft_ellipse(img, bx + 20, by - 15, 25, 16, (178, 168, 242), 0.95, soft=5, rot=-0.5)
    soft_ellipse(img, bx - 16, by + 12, 17, 12, (150, 140, 225), 0.95, soft=5, rot=0.4)
    soft_ellipse(img, bx + 16, by + 12, 17, 12, (150, 140, 225), 0.95, soft=5, rot=-0.4)
    # Wing dots.
    soft_disc(img, bx - 22, by - 15, 5, (255, 255, 255), alpha=0.9, soft=2)
    soft_disc(img, bx + 22, by - 15, 5, (255, 255, 255), alpha=0.9, soft=2)
    # Body + antennae.
    soft_ellipse(img, bx, by, 5, 15, (60, 48, 70), 1.0, soft=2)
    draw_curve(img, quad_bez((bx - 2, by - 12), (bx - 12, by - 28), (bx - 17, by - 36)),
               (60, 48, 70), alpha=0.9, width=1.5)
    draw_curve(img, quad_bez((bx + 2, by - 12), (bx + 12, by - 28), (bx + 17, by - 36)),
               (60, 48, 70), alpha=0.9, width=1.5)


def draw_bow(img):
    # Small red bow under the chin.
    cx, cy = 512, 872
    soft_tri(img, (cx - 8, cy), (cx - 74, cy - 30), (cx - 74, cy + 30),
             (214, 72, 72), 1.0)
    soft_tri(img, (cx + 8, cy), (cx + 74, cy - 30), (cx + 74, cy + 30),
             (214, 72, 72), 1.0)
    soft_disc(img, cx, cy, 13, (178, 52, 52), alpha=1.0, soft=3)
    soft_disc(img, cx - 4, cy - 4, 4, (240, 120, 120), alpha=0.9, soft=2)


def draw_chest(img):
    # Soft cream chest + two tiny front paws at the bottom edge.
    soft_ellipse(img, 512, 1010, 210, 130, (253, 230, 192), 0.95, soft=30)
    soft_ellipse(img, 452, 996, 52, 34, (253, 236, 205), 1.0, soft=8)
    soft_ellipse(img, 572, 996, 52, 34, (253, 236, 205), 1.0, soft=8)
    for px in (436, 452, 468):
        draw_line(img, px, 982, px, 1006, (200, 140, 90), alpha=0.5, width=2.0)
    for px in (556, 572, 588):
        draw_line(img, px, 982, px, 1006, (200, 140, 90), alpha=0.5, width=2.0)
    # Soft ground shadow.
    soft_ellipse(img, 512, 1006, 300, 26, (180, 110, 60), 0.14, soft=18)


def apply_vignette(img):
    cx, cy = W / 2.0, H / 2.0
    maxd = math.hypot(cx, cy)
    for y in range(H):
        dy = (y - cy) / maxd
        for x in range(W):
            dx = (x - cx) / maxd
            d = math.sqrt(dx * dx + dy * dy)
            f = 1.0 - 0.10 * smoothstep(0.62, 1.0, d)
            if f < 1.0:
                i = (y * W + x) * 3
                img.px[i] = int(img.px[i] * f)
                img.px[i + 1] = int(img.px[i + 1] * f)
                img.px[i + 2] = int(img.px[i + 2] * f)


def render():
    img = Img(W, H)
    draw_background(img)
    draw_ears(img)
    draw_head(img)
    draw_face(img)
    draw_butterfly(img)
    draw_bow(img)
    draw_chest(img)
    apply_vignette(img)
    return img


# ---------------------------------------------------------------- PNG out

def write_png(img, path):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)  # filter: none
        raw += img.px[y * stride:(y + 1) * stride]
    comp = zlib.compress(bytes(raw), 6)

    def chunk(typ, data):
        out = struct.pack(">I", len(data)) + typ + data
        out += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return out

    ihdr = struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", comp) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, 0o644)
    return len(data)


def main():
    t0 = time.time()
    out_dir = (os.environ.get("MAKEFUN_OUTPUT_DIR")
               or os.environ.get("MAKEFUN_OUTPUT")
               or "/output")
    os.umask(0o022)
    os.makedirs(out_dir, exist_ok=True)
    img = render()
    path = os.path.join(out_dir, "entry.png")
    size = write_png(img, path)
    print("wrote %s (%d bytes, %dx%d) in %.1fs"
          % (path, size, W, H, time.time() - t0))


if __name__ == "__main__":
    main()
