# SPDX-License-Identifier: MIT
"""The Tablecloth Conveyor: a guard dog helpfully pulls a checkered
tablecloth off the kitchen counter so snacks slide down it, straight
into a raccoon's sack. Pure-stdlib procedural rasterizer: every shape
is drawn with scanline spans at 2x supersampling, then box-downsampled
to a deterministic 1024x1024 PNG. No text anywhere in the picture.
"""
import math
import os
import random
import struct
import zlib

S = 2                      # supersample factor
W = H = 1024
INK = (43, 30, 34)         # warm near-black outline


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Canvas:
    def __init__(self):
        self.w, self.h = W * S, H * S
        self.px = bytearray(self.w * self.h * 3)

    # -- low level span fill (coordinates in final-image space) -------
    def _span(self, y, x0, x1, color, alpha=1.0):
        iy = int(round(y * S))
        if iy < 0 or iy >= self.h:
            return
        ix0 = max(0, int(round(x0 * S)))
        ix1 = min(self.w - 1, int(round(x1 * S)))
        if ix1 < ix0:
            return
        row = iy * self.w * 3
        if alpha >= 1.0:
            seg = bytes(color) * (ix1 - ix0 + 1)
            self.px[row + ix0 * 3: row + (ix1 + 1) * 3] = seg
        else:
            for ix in range(ix0, ix1 + 1):
                o = row + ix * 3
                for c in range(3):
                    self.px[o + c] = int(self.px[o + c] * (1 - alpha)
                                          + color[c] * alpha)

    def rect(self, x0, y0, x1, y1, color, alpha=1.0):
        y = y0
        while y <= y1:
            self._span(y, x0, x1, color, alpha)
            y += 1.0 / S

    def ellipse(self, cx, cy, rx, ry, color, alpha=1.0, rot=0.0):
        if rot == 0.0:
            y = cy - ry
            while y <= cy + ry:
                t = (y - cy) / ry
                dx = rx * math.sqrt(max(0.0, 1 - t * t))
                self._span(y, cx - dx, cx + dx, color, alpha)
                y += 1.0 / S
        else:
            pts = []
            for i in range(56):
                a = 2 * math.pi * i / 56
                ex, ey = rx * math.cos(a), ry * math.sin(a)
                pts.append((cx + ex * math.cos(rot) - ey * math.sin(rot),
                            cy + ex * math.sin(rot) + ey * math.cos(rot)))
            self.poly(pts, color, alpha)

    def circle(self, cx, cy, r, color, alpha=1.0):
        self.ellipse(cx, cy, r, r, color, alpha)

    def poly(self, pts, color, alpha=1.0):
        ys = [p[1] for p in pts]
        y = math.floor(min(ys) * S) / S
        yend = max(ys)
        n = len(pts)
        while y <= yend:
            xs = []
            for i in range(n):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % n]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self._span(y, xs[i], xs[i + 1], color, alpha)
            y += 1.0 / S

    def line(self, x1, y1, x2, y2, width, color, alpha=1.0):
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / length * width / 2, dx / length * width / 2
        self.poly([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                   (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], color, alpha)
        self.circle(x1, y1, width / 2, color, alpha)
        self.circle(x2, y2, width / 2, color, alpha)

    def arc(self, cx, cy, r, a0, a1, width, color, alpha=1.0):
        steps = max(8, int(abs(a1 - a0) * r / 4))
        prev = None
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * i / steps
            p = (cx + r * math.cos(a), cy + r * math.sin(a))
            if prev:
                self.line(prev[0], prev[1], p[0], p[1], width, color, alpha)
            prev = p

    def outlined_ellipse(self, cx, cy, rx, ry, color, ow=7, rot=0.0):
        self.ellipse(cx, cy, rx + ow, ry + ow, INK, rot=rot)
        self.ellipse(cx, cy, rx, ry, color, rot=rot)

    def outlined_poly(self, pts, color, ow=7):
        self.poly(pts, color)
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            self.line(x1, y1, x2, y2, ow, INK)

    def star(self, cx, cy, r, color):
        pts = []
        for i in range(10):
            a = -math.pi / 2 + i * math.pi / 5
            rr = r if i % 2 == 0 else r * 0.45
            pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        self.poly(pts, color)


def in_triangle(px, py, a, b, c):
    def sign(x1, y1, x2, y2, x3, y3):
        return (x1 - x3) * (y2 - y3) - (x2 - x3) * (y1 - y3)
    d1 = sign(px, py, a[0], a[1], b[0], b[1])
    d2 = sign(px, py, b[0], b[1], c[0], c[1])
    d3 = sign(px, py, c[0], c[1], a[0], a[1])
    neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (neg and pos)


def cookie(cv, cx, cy, r, rot=0.0):
    cv.outlined_ellipse(cx, cy, r, r * 0.92, (222, 166, 92), 5, rot)
    cv.ellipse(cx - r * 0.25, cy - r * 0.3, r * 0.55, r * 0.4,
               (238, 190, 116), rot=rot)
    rng = random.Random(int(cx * 7 + cy))
    for _ in range(7):
        a = rng.uniform(0, 6.28)
        d = rng.uniform(0.15, 0.7) * r
        cv.circle(cx + d * math.cos(a), cy + d * math.sin(a) * 0.9,
                  r * 0.13, (92, 52, 30))


def draw():
    cv = Canvas()

    # ---------- kitchen backdrop: warm night, teal wall ----------
    for y in range(H):
        t = y / H
        cv.rect(0, y, W, y + 1, mix((18, 58, 62), (30, 92, 88), t))
    # backsplash tiles behind the counter
    for ty in range(150, 300, 50):
        for tx in range(560, 1024, 92):
            cv.rect(tx + 3, ty + 3, tx + 89, ty + 47, (36, 106, 102))
    # hanging pendant lamp, warm glow
    cv.line(300, 0, 300, 78, 7, INK)
    cv.poly([(238, 140), (362, 140), (326, 74), (274, 74)], (240, 178, 74))
    cv.line(238, 140, 362, 140, 8, INK)
    cv.circle(300, 148, 26, (255, 226, 150))
    cv.ellipse(300, 330, 330, 250, (255, 205, 110), alpha=0.10)
    # floor
    cv.rect(0, 792, W, H, (122, 78, 52))
    for i in range(6):
        cv.line(0, 828 + i * 38, W, 818 + i * 38, 5, (96, 58, 38))
    cv.line(0, 792, W, 792, 8, INK)
    # rug under the action
    cv.ellipse(470, 918, 400, 74, (150, 62, 58))
    cv.ellipse(470, 918, 352, 56, (176, 84, 72))
    cv.ellipse(470, 918, 290, 40, (150, 62, 58))

    # ---------- counter (right) ----------
    cv.rect(606, 306, 1024, 792, (32, 70, 92))            # cabinet body
    for dx in (640, 806):
        cv.rect(dx, 392, dx + 140, 742, (40, 84, 108))
        cv.line(dx, 392, dx + 140, 392, 6, INK)
        cv.line(dx, 742, dx + 140, 742, 6, INK)
        cv.line(dx, 392, dx, 742, 6, INK)
        cv.line(dx + 140, 392, dx + 140, 742, 6, INK)
        cv.circle(dx + 118, 560, 10, (240, 190, 90))
    cv.rect(560, 262, 1024, 306, (226, 182, 128))          # countertop
    cv.rect(560, 262, 1024, 280, (244, 208, 156))
    cv.line(560, 306, 1024, 306, 8, INK)
    cv.line(560, 262, 560, 306, 8, INK)

    # ---------- the tablecloth conveyor ----------
    # Triangle: countertop edge -> dog's gripping paws -> raccoon's sack.
    A = (596, 300)      # cloth still on the counter, left end
    B = (1006, 292)     # cloth still on the counter, right end
    P = (452, 566)      # corner the dog is hauling on
    Q = (716, 742)      # low corner feeding the sack
    cloth = [A, B, Q, P]
    cv.poly(cloth, (250, 244, 232))
    # red checks, clipped to the cloth quad (two triangles)
    cell = 46
    for gy in range(280, 760, cell):
        for gx in range(430, 1020, cell):
            if ((gx // cell) + (gy // cell)) % 2 == 0:
                cx, cy = gx + cell / 2, gy + cell / 2
                if in_triangle(cx, cy, A, B, Q) or \
                        in_triangle(cx, cy, A, Q, P):
                    cv.rect(gx + 2, gy + 2, gx + cell - 2, gy + cell - 2,
                            (206, 58, 58), alpha=0.88)
    # shading + tension folds radiating from the dog's grip
    cv.poly([P, Q, (640, 640)], (120, 40, 44), alpha=0.16)
    for fx, fy in [(640, 318), (800, 306), (950, 300), (700, 470)]:
        cv.line(P[0], P[1], fx, fy, 5, (150, 60, 60), alpha=0.35)
    cv.line(A[0], A[1], B[0], B[1], 8, INK)
    cv.line(B[0], B[1], Q[0], Q[1], 8, INK)
    cv.line(Q[0], Q[1], P[0], P[1], 8, INK)
    cv.line(P[0], P[1], A[0], A[1], 8, INK)

    # ---------- tipped cookie jar on the counter ----------
    # glass jar body: capsule along a tipped axis, mouth at the low end
    cv.line(806, 262, 918, 196, 118, INK)
    cv.line(806, 262, 918, 196, 104, (168, 216, 224))
    cv.line(820, 246, 916, 192, 62, (196, 232, 238))
    cookie(cv, 862, 224, 28, 0.4)
    cookie(cv, 906, 200, 24, -0.3)
    cv.line(848, 196, 884, 252, 6, (255, 255, 255), alpha=0.65)
    cv.outlined_ellipse(798, 268, 36, 50, (140, 196, 208), 6, rot=0.55)
    cv.ellipse(798, 268, 24, 38, (84, 60, 44), rot=0.55)
    cookie(cv, 792, 282, 20, 0.2)
    # lid rolled away on the counter
    cv.outlined_ellipse(972, 252, 40, 16, (206, 58, 58), 6, rot=0.15)
    cv.circle(972, 238, 11, (240, 190, 90))

    # ---------- snacks sliding down the cloth ----------
    for (sx, sy, sr) in [(700, 392, 34), (618, 470, 38), (664, 566, 34)]:
        cv.arc(sx + 66, sy - 34, 72, 2.35, 3.55, 8, (178, 44, 44),
               alpha=0.8)
        cookie(cv, sx, sy, sr, sx * 0.01)
    # pink donut mid-slide
    cv.arc(822, 402, 56, 2.5, 3.6, 7, (178, 44, 44), alpha=0.8)
    cv.outlined_ellipse(776, 452, 42, 38, (232, 150, 96), 6)
    cv.ellipse(776, 446, 40, 33, (244, 128, 168))
    cv.outlined_ellipse(776, 448, 14, 12, (250, 244, 232), 4)
    for (px, py, pc) in [(748, 430, (255, 255, 255)), (800, 436, (120, 220, 240)),
                         (760, 466, (255, 230, 110)), (798, 464, (255, 255, 255))]:
        cv.line(px - 7, py, px + 7, py - 5, 5, pc)
    # cheese wedge
    cv.arc(756, 596, 52, 2.5, 3.6, 7, (178, 44, 44), alpha=0.8)
    cheese = [(606, 636), (688, 598), (692, 652)]
    cv.outlined_poly(cheese, (250, 196, 66), 6)
    for hx, hy, hr in [(648, 628, 11), (672, 618, 8), (632, 640, 7)]:
        cv.circle(hx, hy, hr, (224, 158, 40))
    # crumb trail toward the sack
    rng = random.Random(77)
    for i in range(26):
        t = i / 25
        cx = 640 + 90 * t + rng.uniform(-26, 26)
        cy = 520 + 205 * t + rng.uniform(-16, 16)
        cv.circle(cx, cy, rng.uniform(3, 6), (222, 166, 92))

    # ---------- the guard dog (left, hauling with pride) ----------
    tan, cream, brown = (232, 178, 106), (252, 232, 198), (146, 92, 54)
    # wagging tail + motion arcs
    cv.arc(84, 618, 66, -2.6, -1.2, 9, (255, 240, 200), alpha=0.8)
    cv.arc(84, 618, 98, -2.5, -1.35, 9, (255, 240, 200), alpha=0.55)
    cv.arc(190, 622, 118, 2.55, 3.75, 44, tan)
    cv.arc(190, 622, 118, 3.35, 3.75, 44, cream)
    # braced hind legs
    cv.line(238, 726, 176, 856, 62, tan)
    cv.line(330, 742, 356, 862, 62, tan)
    cv.outlined_ellipse(160, 872, 58, 26, cream, 6)
    cv.outlined_ellipse(372, 878, 58, 26, cream, 6)
    for tx in (132, 160, 188):
        cv.line(tx, 858, tx, 880, 5, INK)
    for tx in (344, 372, 400):
        cv.line(tx, 864, tx, 886, 5, INK)
    # body leaning back against the pull
    cv.outlined_ellipse(272, 626, 148, 168, tan, 8, rot=0.35)
    cv.ellipse(300, 668, 96, 118, cream, rot=0.35)
    # front legs stretched to the cloth corner, paws gripping
    cv.line(352, 556, 458, 548, 52, tan)
    cv.line(366, 620, 462, 588, 52, tan)
    cv.outlined_ellipse(462, 546, 36, 29, cream, 6, rot=-0.4)
    cv.outlined_ellipse(468, 588, 36, 29, cream, 6, rot=0.3)
    for gx, gy in [(446, 530), (462, 524), (478, 530),
                   (452, 574), (468, 568), (484, 574)]:
        cv.line(gx, gy, gx + 4, gy + 16, 5, INK)
    # head: big, beaming, eyes on the raccoon
    cv.outlined_ellipse(268, 392, 138, 126, tan, 8)
    # floppy ears
    cv.outlined_ellipse(150, 420, 46, 104, brown, 7, rot=0.25)
    cv.outlined_ellipse(392, 414, 42, 96, brown, 7, rot=-0.3)
    cv.ellipse(156, 440, 24, 70, (176, 120, 76), rot=0.25)
    # muzzle + huge grin + tongue
    cv.outlined_ellipse(312, 462, 88, 62, cream, 7)
    cv.ellipse(348, 428, 34, 24, (52, 36, 40))                    # nose
    cv.ellipse(338, 420, 12, 8, (255, 255, 255), alpha=0.75)
    cv.arc(306, 452, 62, 0.25, 2.45, 10, INK)                     # grin
    cv.outlined_ellipse(322, 516, 30, 40, (244, 128, 150), 6, rot=0.15)
    cv.line(322, 486, 326, 540, 5, (206, 92, 118))
    # eyes: proud crescents looking right, raised brows
    for ex in (252, 340):
        cv.outlined_ellipse(ex, 382, 27, 32, (255, 255, 255), 6)
        cv.circle(ex + 11, 388, 14, (40, 28, 30))
        cv.circle(ex + 16, 382, 5, (255, 255, 255))
    cv.arc(252, 338, 36, 3.5, 5.6, 9, brown)
    cv.arc(340, 336, 36, 3.6, 5.7, 9, brown)
    cv.ellipse(196, 452, 30, 18, (244, 150, 130), alpha=0.55)     # blush
    # guard cap with gold star badge (no lettering)
    cv.poly([(160, 318), (384, 300), (356, 226), (196, 232)], (38, 52, 96))
    cv.line(160, 318, 384, 300, 9, INK)
    cv.line(196, 232, 356, 226, 9, INK)
    cv.line(160, 318, 196, 232, 9, INK)
    cv.line(384, 300, 356, 226, 9, INK)
    cv.ellipse(392, 312, 62, 18, (28, 38, 74), rot=-0.06)         # brim
    cv.line(332, 318, 452, 304, 7, INK)
    cv.star(272, 268, 30, (250, 200, 74))
    cv.circle(272, 268, 7, (222, 160, 44))
    # collar + tag
    cv.arc(284, 486, 92, 0.4, 2.45, 24, (206, 58, 58))
    cv.outlined_ellipse(348, 562, 20, 20, (250, 200, 74), 5)
    cv.star(348, 562, 11, (196, 138, 36))

    # ---------- raccoon + sack (bottom right) ----------
    grey, dark = (150, 152, 164), (70, 72, 88)
    # striped tail curling out
    cv.line(884, 884, 968, 806, 52, grey)
    for i, (tx, ty) in enumerate([(916, 856), (940, 830), (960, 808)]):
        cv.line(tx - 16, ty + 14, tx + 16, ty - 14, 17, dark)
    cv.circle(970, 804, 27, dark)
    # sack, held open under the cloth's low corner
    sack = [(646, 748), (786, 748), (816, 892), (760, 946),
            (668, 946), (618, 884)]
    cv.outlined_poly(sack, (172, 128, 84), 7)
    cv.ellipse(716, 748, 72, 24, (96, 64, 38))
    cv.ellipse(716, 744, 58, 17, (64, 42, 26))
    cookie(cv, 688, 738, 24, 0.3)
    cookie(cv, 742, 734, 20, -0.4)
    cv.line(640, 820, 800, 812, 6, (140, 100, 60))
    cv.line(652, 884, 792, 878, 6, (140, 100, 60))
    # body behind the sack
    cv.outlined_ellipse(824, 856, 78, 92, grey, 7)
    cv.ellipse(812, 884, 48, 60, (216, 218, 226))
    # arms holding the sack rim
    cv.line(792, 812, 726, 756, 34, grey)
    cv.line(852, 826, 792, 764, 34, grey)
    cv.circle(722, 754, 19, dark)
    cv.circle(794, 762, 19, dark)
    # head: mask, puffed cheeks, cookie in mouth, sparkling eyes
    cv.outlined_ellipse(826, 716, 82, 74, grey, 7)
    for ex in (772, 880):                                          # ears
        cv.outlined_ellipse(ex, 648, 30, 34, grey, 6)
        cv.ellipse(ex, 652, 16, 19, (244, 170, 180))
    cv.ellipse(826, 700, 78, 40, dark)                             # mask
    cv.ellipse(748, 742, 40, 34, (216, 218, 226))                 # cheeks
    cv.ellipse(904, 742, 40, 34, (216, 218, 226))
    cv.outlined_ellipse(826, 754, 44, 34, (232, 234, 240), 5)     # muzzle
    cv.ellipse(826, 736, 16, 11, (40, 30, 34))                     # nose
    cookie(cv, 858, 776, 26, 0.5)                                  # in mouth
    cv.arc(812, 758, 26, 0.3, 2.2, 7, INK)
    for ex in (788, 864):
        cv.circle(ex, 698, 17, (255, 255, 255))
        cv.circle(ex - 4, 700, 9, (30, 24, 28))
        cv.circle(ex - 1, 694, 4, (255, 255, 255))
        cv.star(ex + (44 if ex > 826 else -44), 640, 13, (255, 230, 120))
    return cv


def write_png(cv, path):
    # box downsample 2x2
    raw = bytearray()
    src, sw = cv.px, cv.w
    for y in range(H):
        raw.append(0)
        r0 = (2 * y) * sw * 3
        r1 = (2 * y + 1) * sw * 3
        for x in range(W):
            o0 = r0 + 6 * x
            o1 = r1 + 6 * x
            for c in range(3):
                raw.append((src[o0 + c] + src[o0 + 3 + c]
                            + src[o1 + c] + src[o1 + 3 + c]) // 4)

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


if __name__ == "__main__":
    write_png(draw(), "/output/entry.png")
