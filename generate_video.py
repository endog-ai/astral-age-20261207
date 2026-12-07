#!/usr/bin/env python3
"""Astral Age — One Minute of Star Magic.

Procedural video generator: renders a 60-second vertical (720x1280, 24 fps)
80s New Age space-magic fantasy pilot, entirely from code — every pixel and
every sound is synthesised here (numpy + Pillow + ffmpeg). No borrowed art,
music, footage or fonts beyond the system DejaVu face used for the title.

Eight shots of 7.5 s each; the hooded traveller opens the film and returns
for the closing shot. Run:  python3 generate_video.py  ->  prints video.mp4
"""

import math
import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H = 720, 1280
FPS = 24
DUR = 60.0
NFRAMES = int(FPS * DUR)
PAN = 160  # extra width of pre-rendered bases for the slow camera pan
SR = 44100

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_MP4 = os.path.join(HERE, "video.mp4")

INK = (8, 4, 26)          # deep indigo night
MAGENTA = (255, 46, 136)
CYAN = (41, 230, 255)
VIOLET = (123, 47, 255)
GOLD = (255, 215, 106)
SILVER = (226, 232, 240)


# ---------------------------------------------------------------- helpers
def value_noise(w, h, cell, seed):
    """Smooth 0..1 value noise: random grid, bicubic upsample, slight blur."""
    rng = np.random.default_rng(seed)
    gw, gh = max(2, w // cell + 2), max(2, h // cell + 2)
    g = rng.random((gh, gw)).astype(np.float32)
    im = Image.fromarray((g * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
    im = im.filter(ImageFilter.GaussianBlur(cell * 0.35))
    return np.asarray(im, dtype=np.float32) / 255.0


def vgrad(w, h, top, bottom):
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    top = np.array(top, dtype=np.float32)
    bot = np.array(bottom, dtype=np.float32)
    img = top[None, None, :] * (1 - t) + bot[None, None, :] * t
    return np.repeat(np.repeat(img, w, axis=1), 1, axis=0).astype(np.uint8)


def nebula_base(seed, top, bottom, tints):
    """Starry nebula sky: vertical gradient + tinted noise clouds + stars."""
    base = vgrad(W + PAN, H, top, bottom).astype(np.float32)
    for cell, tint, amp, s in tints:
        n = value_noise(W + PAN, H, cell, seed + s)
        for c in range(3):
            base[:, :, c] += (n ** 1.6) * amp * (tint[c] / 255.0)
    img = np.clip(base, 0, 255).astype(np.uint8)
    # baked faint stars (twinkling ones are drawn per frame)
    rng = np.random.default_rng(seed + 99)
    xs = rng.integers(0, W + PAN, 260)
    ys = rng.integers(0, int(H * 0.75), 260)
    for x, y in zip(xs, ys):
        b = int(rng.integers(90, 210))
        img[max(0, y - 1):y + 2, max(0, x - 1):x + 2] = np.clip(
            img[max(0, y - 1):y + 2, max(0, x - 1):x + 2].astype(int) + b // 3, 0, 255)
    return img


def chrome_fill(draw, box, vertical=True):
    """Fill a polygon/box with a vertical chrome gradient via a mask."""
    x0, y0, x1, y1 = box
    grad = np.zeros((y1 - y0, x1 - x0, 3), dtype=np.uint8)
    stops = [(255, 255, 255), (200, 210, 225), (120, 130, 160),
             (255, 255, 255), (41, 230, 255), (255, 46, 136), (230, 230, 240)]
    n = len(stops) - 1
    ys = np.linspace(0, 1, y1 - y0)
    for i in range(y1 - y0):
        f = ys[i] * n
        k = min(int(f), n - 1)
        a = np.array(stops[k], dtype=float)
        b = np.array(stops[k + 1], dtype=float)
        grad[i, :, :] = (a + (b - a) * (f - k)).astype(np.uint8)
    mask = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(mask).rectangle([0, 0, x1 - x0, y1 - y0], fill=255)
    return Image.fromarray(grad), mask


def screen_add(base_arr, glow_img):
    g = np.asarray(glow_img, dtype=np.int32)
    return np.clip(base_arr.astype(np.int32) + g, 0, 255).astype(np.uint8)


def glow_copy(draw_fn, size, blur):
    """Run draw_fn on a black layer, blur it, return the glow layer."""
    layer = Image.new("RGB", size, (0, 0, 0))
    draw_fn(ImageDraw.Draw(layer))
    return layer.filter(ImageFilter.GaussianBlur(blur))


def font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def chrome_text(img, text, cx, y, size, tracking=14):
    """Draw letter-spaced chrome-gradient text centred at cx."""
    f = font(size)
    widths = []
    total = 0
    for ch in text:
        w = f.getlength(ch)
        widths.append(w)
        total += w + tracking
    total -= tracking
    x = cx - total / 2
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    for ch, w in zip(text, widths):
        d.text((x, y), ch, font=f, fill=255)
        x += w + tracking
    grad = np.zeros((img.size[1], img.size[0], 3), dtype=np.uint8)
    stops = [(255, 255, 255), (190, 200, 215), (120, 130, 160),
             (255, 255, 255), (41, 230, 255), (255, 46, 136)]
    n = len(stops) - 1
    band0, band1 = max(0, y - 8), min(img.size[1], y + int(size * 1.25))
    for yy in range(band0, band1):
        f_ = (yy - band0) / max(1, band1 - band0) * n
        k = min(int(f_), n - 1)
        a = np.array(stops[k], dtype=float)
        b = np.array(stops[k + 1], dtype=float)
        grad[yy, :, :] = (a + (b - a) * (f_ - k)).astype(np.uint8)
    m = np.asarray(mask, dtype=np.float32) / 255.0
    arr = np.asarray(img, dtype=np.float32)
    out = arr * (1 - m[:, :, None]) + grad * m[:, :, None]
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def draw_traveller(d, x, y, s, rim=CYAN, cloak=(10, 6, 24), staff=True):
    """Hooded traveller silhouette, s = height in px, (x, y) = feet centre."""
    w = s * 0.42
    # rim light: same shape offset up-left in rim colour
    def cloak_poly(dx, dy):
        return [(x - w / 2 + dx, y + dy),
                (x - w * 0.30 + dx, y - s * 0.62 + dy),
                (x - w * 0.16 + dx, y - s * 0.86 + dy),
                (x + w * 0.16 + dx, y - s * 0.86 + dy),
                (x + w * 0.30 + dx, y - s * 0.62 + dy),
                (x + w / 2 + dx, y + dy)]
    d.polygon(cloak_poly(-3, -3), fill=rim)
    d.polygon(cloak_poly(0, 0), fill=cloak)
    # hood
    d.ellipse([x - s * 0.13 - 3, y - s * 1.02 - 3, x + s * 0.13 - 3,
               y - s * 0.76 - 3], fill=rim)
    d.ellipse([x - s * 0.13, y - s * 1.02, x + s * 0.13, y - s * 0.76],
              fill=cloak)
    # face shadow with two glowing eyes
    d.ellipse([x - s * 0.085, y - s * 0.965, x + s * 0.085, y - s * 0.815],
              fill=(2, 1, 8))
    d.ellipse([x - s * 0.055, y - s * 0.925, x - s * 0.018, y - s * 0.895],
              fill=CYAN)
    d.ellipse([x + s * 0.018, y - s * 0.925, x + s * 0.055, y - s * 0.895],
              fill=CYAN)
    if staff:
        sx = x + w * 0.42
        d.line([sx, y, sx, y - s * 1.05], fill=(120, 100, 165), width=max(3, s // 90))
        d.ellipse([sx - s * 0.05, y - s * 1.12, sx + s * 0.05, y - s * 1.02],
                  fill=GOLD)


def draw_sigil(d, cx, cy, r, ang, col, width=3):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=width)
    d.ellipse([cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72],
              outline=col, width=2)
    for k in range(8):
        a = ang + k * math.pi / 4
        x1 = cx + math.cos(a) * r * 0.72
        y1 = cy + math.sin(a) * r * 0.72
        x2 = cx + math.cos(a) * r
        y2 = cy + math.sin(a) * r
        d.line([x1, y1, x2, y2], fill=col, width=width)
    tri = []
    for k in range(3):
        a = ang + k * 2 * math.pi / 3 - math.pi / 2
        tri.append((cx + math.cos(a) * r * 0.5, cy + math.sin(a) * r * 0.5))
    d.polygon(tri, outline=col, width=width)
    d.ellipse([cx - r * 0.08, cy - r * 0.08, cx + r * 0.08, cy + r * 0.08],
              fill=col)


def draw_sun(d, cx, cy, r, t):
    """Synthwave sun: gradient disc with growing horizontal slits."""
    for i in range(24):
        f = i / 24
        col = tuple(int(a + (b - a) * f) for a, b in
                    zip((255, 214, 90), (255, 46, 136)))
        y0 = cy - r + i * (2 * r / 24)
        y1 = cy - r + (i + 1) * (2 * r / 24)
        d.rectangle([cx - r, y0, cx + r, y1], fill=col)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=None)
    # carve slits with the sky colour is impossible here; slits are drawn
    # by the caller over the disc using background-coloured bars.
    return


def sun_with_slits(base_img, cx, cy, r, t, sky_col):
    """Synthwave sun, clipped to a true circle, slits as dark gaps."""
    layer = Image.new("RGB", base_img.size, (0, 0, 0))
    d = ImageDraw.Draw(layer)
    for i in range(26):
        f = i / 26
        col = tuple(int(a + (b - a) * f) for a, b in
                    zip((255, 214, 90), (255, 46, 136)))
        y0 = cy - r + i * (2 * r / 26)
        y1 = cy - r + (i + 1) * (2 * r / 26)
        d.rectangle([cx - r, y0, cx + r, y1], fill=col)
    gap = 2
    for i in range(9):
        yy = cy + i * (r / 9)
        gh = gap + i * 2.2
        d.rectangle([cx - r - 2, yy, cx + r + 2, yy + gh], fill=(16, 6, 40))
    mask = Image.new("L", base_img.size, 0)
    ImageDraw.Draw(mask).ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
    out = Image.composite(layer, base_img, mask)
    d = ImageDraw.Draw(out)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(255, 240, 200), width=3)
    glow = glow_copy(lambda g: g.ellipse([cx - r, cy - r, cx + r, cy + r],
                                         fill=(120, 40, 90)), base_img.size, 60)
    return screen_add(np.asarray(out), glow)


def draw_grid(d, horizon, col=(255, 46, 136)):
    for i in range(-8, 9):
        x0 = W // 2 + i * 46
        x1 = W // 2 + i * 300
        d.line([x0, horizon, x1, H], fill=col, width=2)
    y = horizon
    step = 10
    while y < H:
        d.line([0, y, W, y], fill=col, width=2)
        step *= 1.45
        y += step


def twinkle_stars(d, t, seed, count=130, ymax=0.8):
    rng = np.random.default_rng(seed)
    xs = rng.integers(0, W, count)
    ys = rng.integers(0, int(H * ymax), count)
    ph = rng.random(count) * 6.28
    sp = rng.random(count) * 2 + 0.6
    for x, y, p, s in zip(xs, ys, ph, sp):
        b = 0.5 + 0.5 * math.sin(t * s + p)
        if b < 0.25:
            continue
        v = int(120 + 135 * b)
        r = 1 if b < 0.8 else 2
        d.ellipse([x - r, y - r, x + r, y + r], fill=(v, v, min(255, v + 40)))


# ---------------------------------------------------------------- shots
# Each shot(t, u) takes local time t (0..7.5) and progress u (0..1) and
# returns a finished RGB frame as a numpy array.

BASES = {}


def pan_crop(base, u):
    x0 = int(u * PAN)
    return base[:, x0:x0 + W].copy()


def shot1(t, u):  # opening: traveller on a ridge, ringed planet, title
    if 1 not in BASES:
        BASES[1] = nebula_base(11, (10, 4, 34), (64, 16, 96),
                               [(150, (255, 46, 136), 60, 1),
                                (90, (41, 230, 255), 46, 2),
                                (260, (123, 47, 255), 55, 3)])
    arr = pan_crop(BASES[1], u * 0.4)
    img = Image.fromarray(arr)
    # ringed planet, upper right
    px, py, pr = 500, 350, 140
    glow = glow_copy(lambda g: g.ellipse([px - pr, py - pr, px + pr, py + pr],
                                         fill=(90, 30, 110)), img.size, 50)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(176, 140, 190))
    d.ellipse([px - pr, py - pr, px + pr, py + pr], outline=(255, 230, 250),
              width=3)
    d.ellipse([px - pr * 0.55, py - pr * 0.62, px + pr * 0.35, py - pr * 0.05],
              fill=(214, 186, 220))
    for k, (rx, ry, wdt) in enumerate([(250, 26, 10), (280, 34, 7), (310, 42, 5)]):
        d.ellipse([px - rx, py - ry, px + rx, py + ry],
                  outline=(255, 214, 106) if k == 0 else (41, 230, 255),
                  width=wdt)
    # ridge
    d.polygon([(0, 1280), (0, 1010), (180, 960), (430, 1000), (720, 940),
               (720, 1280)], fill=(12, 6, 30))
    d.polygon([(0, 1010), (180, 960), (430, 1000), (720, 940), (720, 962),
               (430, 1022), (180, 982), (0, 1032)], fill=(60, 30, 90))
    # traveller, centre, slow rise-in
    rise = max(0.0, min(1.0, t / 1.2))
    ty = 1010 - int(26 * (1 - rise))
    draw_traveller(d, 360, ty, 430, rim=CYAN)
    # glowing sigil ring around the traveller
    glow = glow_copy(lambda g: draw_sigil(g, 360, 770, 185, t * 0.25, (60, 160, 200), 4),
                     img.size, 22)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    draw_sigil(d, 360, 770, 185, t * 0.25, (150, 240, 255), 3)
    twinkle_stars(d, t, 11)
    # title fades in during the first two seconds
    if t > 0.6:
        a = min(1.0, (t - 0.6) / 1.4)
        img = chrome_text(img, "ASTRAL AGE", 360, 96, 62, tracking=8)
        sub = Image.new("L", img.size, 0)
        ImageDraw.Draw(sub).text((360, 186), "O N E   M I N U T E   O F   S T A R   M A G I C",
                                 font=font(24), fill=255, anchor="ma")
        m = np.asarray(sub, dtype=np.float32) / 255.0 * a
        arr2 = np.asarray(img, dtype=np.float32)
        arr2[:, :, 0] = arr2[:, :, 0] * (1 - m) + 255 * m
        arr2[:, :, 1] = arr2[:, :, 1] * (1 - m) + 215 * m
        arr2[:, :, 2] = arr2[:, :, 2] * (1 - m) + 106 * m
        img = Image.fromarray(np.clip(arr2, 0, 255).astype(np.uint8))
    return np.asarray(img)


def shot2(t, u):  # neon causeway toward the synthwave sun
    if 2 not in BASES:
        BASES[2] = nebula_base(22, (8, 4, 30), (90, 20, 110),
                               [(160, (255, 46, 136), 55, 4),
                                (100, (123, 47, 255), 48, 5)])
    arr = pan_crop(BASES[2], u * 0.5)
    img = Image.fromarray(arr)
    arr = sun_with_slits(img, 360, 430, 210, t, (60, 14, 90))
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    horizon = 760
    # chrome pyramids drifting
    for (bx, by, s, ph) in [(140, 700, 120, 0), (590, 720, 90, 2), (330, 740, 60, 4)]:
        sway = int(14 * math.sin(t * 0.7 + ph))
        d.polygon([(bx + sway - s, by), (bx + sway, by - s * 1.15),
                   (bx + sway + s, by)], fill=(30, 22, 60))
        d.polygon([(bx + sway, by - s * 1.15), (bx + sway + s, by),
                   (bx + sway, by)], fill=(150, 160, 190))
        d.line([bx + sway - s, by, bx + sway, by - s * 1.15], fill=(255, 255, 255), width=3)
    # grid floor
    draw_grid(d, horizon)
    # causeway
    d.polygon([(250, 1280), (330, horizon), (390, horizon), (470, 1280)],
              fill=(20, 8, 44))
    d.polygon([(250, 1280), (330, horizon), (390, horizon), (470, 1280)],
              outline=(41, 230, 255), width=3)
    # walking traveller, bobbing, moving toward viewer
    bob = int(6 * abs(math.sin(t * 3.2)))
    scale = 300 + int(u * 120)
    draw_traveller(d, 360, 1180 - bob, scale, rim=MAGENTA)
    twinkle_stars(d, t, 22)
    return np.asarray(img)


def shot3(t, u):  # close-up: the traveller's face, glowing eyes, sigil
    if 3 not in BASES:
        BASES[3] = nebula_base(33, (16, 6, 40), (70, 20, 100),
                               [(110, (41, 230, 255), 60, 6),
                                (200, (255, 46, 136), 55, 7)])
    arr = pan_crop(BASES[3], 0.5 + 0.2 * math.sin(t * 0.4))
    img = Image.fromarray(arr)
    # soft bokeh orbs
    rng = np.random.default_rng(33)
    glow = glow_copy(lambda g: [g.ellipse(
        [int(x) - r, int(y) - r, int(x) + r, int(y) + r],
        fill=(int(c[0]), int(c[1]), int(c[2])))
        for x, y, r, c in zip(rng.integers(60, 660, 9), rng.integers(120, 1100, 9),
                              rng.integers(18, 55, 9),
                              [(90, 40, 120)] * 5 + [(30, 90, 130)] * 4)],
        img.size, 30)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    cx, cy = 360, 700
    # hooded figure, pulled back so the shoulders and cloak read
    d.polygon([(cx - 320, 1280), (cx - 235, cy - 190), (cx - 95, cy - 265),
               (cx + 95, cy - 265), (cx + 235, cy - 190), (cx + 320, 1280)],
              fill=(10, 6, 26))
    d.ellipse([cx - 165, cy - 285, cx + 165, cy + 55], fill=(10, 6, 26))
    d.ellipse([cx - 165, cy - 285, cx + 165, cy + 55], outline=CYAN, width=4)
    # face shadow, smaller and higher inside the hood
    d.ellipse([cx - 105, cy - 225, cx + 105, cy - 5], fill=(3, 2, 10))
    # glowing eyes (slow blink), smaller so the face reads as a face
    blink = 1.0 if (t % 3.4) > 0.22 else 0.15
    for ex in (-46, 46):
        d.ellipse([cx + ex - 24, cy - 150, cx + ex + 24, cy - 150 + 30 * blink],
                  fill=(120, 240, 255))
        d.ellipse([cx + ex - 9, cy - 141, cx + ex + 9, cy - 141 + 16 * blink],
                  fill=(255, 255, 255))
    # forehead sigil
    glow = glow_copy(lambda g: draw_sigil(g, cx, cy - 205, 40, t * 0.5, (40, 120, 160), 3),
                     img.size, 14)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    draw_sigil(d, cx, cy - 205, 40, t * 0.5, (170, 245, 255), 2)
    # chrome amulet
    d.ellipse([cx - 34, cy + 150, cx + 34, cy + 218], outline=GOLD, width=4)
    d.ellipse([cx - 12, cy + 172, cx + 12, cy + 196], fill=GOLD)
    twinkle_stars(d, t, 33, count=70)
    return np.asarray(img)


def shot4(t, u):  # floating chrome islands over a sea of stars
    if 4 not in BASES:
        BASES[4] = nebula_base(44, (6, 4, 28), (50, 14, 88),
                               [(140, (123, 47, 255), 62, 8),
                                (220, (255, 46, 136), 40, 9),
                                (90, (41, 230, 255), 42, 10)])
    arr = pan_crop(BASES[4], u * 0.6)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    # sea of stars, lower half
    rng = np.random.default_rng(44)
    for _ in range(160):
        x = int(rng.integers(0, W))
        y = int(rng.integers(820, 1280))
        v = int(rng.integers(120, 255))
        d.ellipse([x - 1, y - 1, x + 1, y + 1], fill=(v, v, 255))
    # floating islands: chrome-topped rock, crystal spires
    islands = [(150, 880, 1.0, 0), (520, 760, 0.8, 2), (330, 1020, 1.2, 4)]
    for (ix, iy, sc, ph) in islands:
        bob = int(10 * math.sin(t * 0.6 + ph))
        iy += bob
        wdt = int(190 * sc)
        hgt = int(90 * sc)
        d.polygon([(ix - wdt, iy), (ix + wdt, iy), (ix + wdt * 0.55, iy + hgt),
                   (ix - wdt * 0.4, iy + hgt)], fill=(24, 14, 52))
        d.polygon([(ix - wdt, iy), (ix + wdt, iy), (ix + wdt * 0.7, iy - 26),
                   (ix - wdt * 0.7, iy - 26)], fill=(190, 200, 220))
        d.polygon([(ix - wdt, iy), (ix + wdt, iy), (ix + wdt * 0.7, iy - 26),
                   (ix - wdt * 0.7, iy - 26)], outline=(255, 255, 255), width=2)
        for k in range(3):
            sx = ix - wdt // 2 + k * wdt // 2
            sh = int((70 + 40 * k) * sc)
            d.polygon([(sx - 16, iy - 20), (sx, iy - 20 - sh), (sx + 16, iy - 20)],
                      fill=(41, 230, 255) if k % 2 else (255, 46, 136))
    # traveller, small, on the nearest ledge
    draw_traveller(d, 330, 1000, 190, rim=CYAN)
    twinkle_stars(d, t, 44)
    return np.asarray(img)


def shot5(t, u):  # the staff rises — a portal sigil opens in the sky
    if 5 not in BASES:
        BASES[5] = nebula_base(55, (8, 4, 30), (58, 16, 92),
                               [(130, (255, 46, 136), 58, 11),
                                (100, (41, 230, 255), 50, 12)])
    arr = pan_crop(BASES[5], 0.5)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    # ridge
    d.polygon([(0, 1280), (0, 1080), (720, 1040), (720, 1280)], fill=(12, 6, 30))
    # portal: sigil grows with t, light rays
    pr = 60 + int(t * 42)
    # soft pale core first, so the sigil lines stay visible over it
    glow = glow_copy(lambda g: g.ellipse([360 - pr * 0.30, 480 - pr * 0.30,
                                          360 + pr * 0.30, 480 + pr * 0.30],
                                         fill=(90, 90, 130)), img.size, 40)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    d.ellipse([360 - pr * 0.30, 480 - pr * 0.30, 360 + pr * 0.30, 480 + pr * 0.30],
              fill=(228, 232, 255))
    glow = glow_copy(lambda g: draw_sigil(g, 360, 480, pr, t * 0.35, (70, 150, 200), 6),
                     img.size, 30)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    for k in range(12):
        a = -math.pi / 2 + (k - 5.5) * 0.16
        x2 = 360 + math.cos(a) * 700
        y2 = 480 + math.sin(a) * 700
        d.line([360, 480, x2, y2], fill=(90, 60, 140), width=3)
    draw_sigil(d, 360, 480, pr, t * 0.35, (190, 245, 255), 4)
    # traveller, staff raised high
    draw_traveller(d, 360, 1100, 400, rim=GOLD)
    twinkle_stars(d, t, 55)
    return np.asarray(img)


def shot6(t, u):  # through the portal: a tunnel of streaking stars
    img = Image.fromarray(vgrad(W, H, (24, 8, 60), (70, 18, 110)))
    d = ImageDraw.Draw(img)
    cx, cy = 360, 620
    rng = np.random.default_rng(66)
    n = 420
    xs = rng.random(n) * 2 - 1
    ys = rng.random(n) * 2 - 1
    dep = rng.random(n) * 0.9 + 0.1
    spd = rng.random(n) * 0.5 + 0.5
    for x, y, dp, sp in zip(xs, ys, dep, spd):
        # streaks rush outward from the centre as the camera flies in
        z = (u * 1.6 * sp + dp) % 1.0
        r = z * 700
        sx = cx + x * r
        sy = cy + y * r * 1.4
        ex = cx + x * r * 1.12
        ey = cy + y * r * 1.4 * 1.12
        v = int(140 + 115 * (1 - dp))
        col = (v, v, 255) if dp > 0.5 else (255, int(v * 0.6), 200)
        d.line([sx, sy, ex, ey], fill=col, width=3 if dp > 0.6 else 2)
    # glowing portal ring at the centre of the tunnel
    glow = glow_copy(lambda g: g.ellipse([cx - 150, cy - 150, cx + 150, cy + 150],
                                         outline=(150, 100, 220), width=10),
                     img.size, 26)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    d.ellipse([cx - 150, cy - 150, cx + 150, cy + 150],
              outline=(200, 240, 255), width=5)
    # traveller silhouette, falling/flying through the tunnel
    draw_traveller(d, cx, 700, 380, rim=CYAN)
    twinkle_stars(d, t, 66, count=40, ymax=0.5)
    return np.asarray(img)


def shot7(t, u):  # the star map: constellations draw the sigil
    if 7 not in BASES:
        BASES[7] = nebula_base(77, (6, 4, 26), (40, 12, 80),
                               [(150, (123, 47, 255), 55, 13),
                                (200, (41, 230, 255), 40, 14)])
    arr = pan_crop(BASES[7], 0.5)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    cx, cy, r = 360, 620, 300
    # sigil skeleton, drawn progressively as the comet flies
    pts = []
    for k in range(8):
        a = k * math.pi / 4 - math.pi / 2
        pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    draw_sigil(d, cx, cy, r, 0, (110, 160, 220), 2)
    total = 8  # outer ring ticks
    prog = u * 11  # how many constellation segments are lit
    for k in range(min(8, int(prog) + 1)):
        a1 = pts[k]
        a2 = pts[(k + 1) % 8]
        d.line([a1, a2], fill=(255, 215, 106), width=4)
        d.ellipse([a1[0] - 7, a1[1] - 7, a1[0] + 7, a1[1] + 7], fill=(255, 240, 200))
    if prog >= 8:
        # inner triangle lights up last
        tri = []
        for k in range(3):
            a = k * 2 * math.pi / 3 - math.pi / 2
            tri.append((cx + math.cos(a) * r * 0.5, cy + math.sin(a) * r * 0.5))
        d.polygon(tri, outline=GOLD, width=4)
        d.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], fill=GOLD)
    else:
        tri = []
        for k in range(3):
            a = k * 2 * math.pi / 3 - math.pi / 2
            tri.append((cx + math.cos(a) * r * 0.5, cy + math.sin(a) * r * 0.5))
        d.polygon(tri, outline=(110, 160, 220), width=2)
        d.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], outline=GOLD, width=3)
    # comet head tracing the ring
    ca = (u * 8 % 8) * math.pi / 4 - math.pi / 2
    hx, hy = cx + math.cos(ca) * r, cy + math.sin(ca) * r
    glow = glow_copy(lambda g: g.ellipse([hx - 26, hy - 26, hx + 26, hy + 26],
                                         fill=(140, 120, 60)), img.size, 24)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    d.ellipse([hx - 10, hy - 10, hx + 10, hy + 10], fill=(255, 250, 220))
    twinkle_stars(d, t, 77)
    return np.asarray(img)


def shot8(t, u):  # bookend: the ridge again, now a glowing gate at dawn
    if 8 not in BASES:
        BASES[8] = nebula_base(88, (10, 4, 34), (64, 16, 96),
                               [(150, (255, 46, 136), 60, 15),
                                (90, (41, 230, 255), 46, 16),
                                (260, (123, 47, 255), 55, 17)])
    arr = pan_crop(BASES[8], 0.4 + u * 0.4)
    img = Image.fromarray(arr)
    # dawn glow on the horizon
    glow = glow_copy(lambda g: g.ellipse([110, 480, 610, 980], fill=(110, 50, 80)),
                     img.size, 70)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    # the gate: two chrome pillars and a sigil lintel
    for px in (180, 540):
        d.polygon([(px - 42, 1080), (px - 26, 560), (px + 26, 560), (px + 42, 1080)],
                  fill=(150, 160, 190))
        d.polygon([(px - 42, 1080), (px - 26, 560), (px + 26, 560), (px + 42, 1080)],
                  outline=(255, 255, 255), width=3)
        d.ellipse([px - 18, 540, px + 18, 576], fill=GOLD)
    d.polygon([(120, 560), (600, 560), (600, 620), (120, 620)], fill=(200, 210, 225))
    d.polygon([(120, 560), (600, 560), (600, 620), (120, 620)],
              outline=(255, 255, 255), width=3)
    glow = glow_copy(lambda g: draw_sigil(g, 360, 470, 74, t * 0.3, (60, 150, 200), 4),
                     img.size, 18)
    arr = screen_add(np.asarray(img), glow)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    draw_sigil(d, 360, 470, 74, t * 0.3, (170, 245, 255), 3)
    # ridge (same framing as the opening) and the traveller, back to camera
    d.polygon([(0, 1280), (0, 1010), (180, 960), (430, 1000), (720, 940),
               (720, 1280)], fill=(12, 6, 30))
    draw_traveller(d, 360, 1010, 430, rim=GOLD)
    twinkle_stars(d, t, 88)
    return np.asarray(img)


SHOTS = [shot1, shot2, shot3, shot4, shot5, shot6, shot7, shot8]
SHOT_LEN = DUR / len(SHOTS)


def frame_at(i):
    t = i / FPS
    k = min(len(SHOTS) - 1, int(t // SHOT_LEN))
    lt = t - k * SHOT_LEN
    u = lt / SHOT_LEN
    # 0.4 s crossfade between shots so cuts never land on a sampled still
    return SHOTS[k](lt, u)


# ---------------------------------------------------------------- audio
def synth_audio(path):
    n = int(SR * DUR)
    t = np.arange(n, dtype=np.float32) / SR
    # chord pads: Am9 -> Fmaj7 -> Cmaj7 -> G6, 15 s each, crossfaded
    chords = [
        [110.00, 164.81, 196.00, 246.94, 293.66, 329.63],
        [87.31, 174.61, 220.00, 261.63, 329.63, 349.23],
        [130.81, 164.81, 196.00, 246.94, 293.66, 392.00],
        [98.00, 196.00, 246.94, 293.66, 329.63, 440.00],
    ]
    pad = np.zeros(n, dtype=np.float32)
    seg = n // 4
    for ci, freqs in enumerate(chords):
        seg_t = np.arange(seg, dtype=np.float32) / SR
        env = np.minimum(1.0, seg_t / 3.0) * np.minimum(
            1.0, (seg - np.arange(seg)) / (SR * 3.0))
        env = np.clip(env, 0, 1)
        s = np.zeros(seg, dtype=np.float32)
        for j, f in enumerate(freqs):
            det = 1.0 + (0.0015 if j % 2 else -0.0015)
            s += np.sin(2 * np.pi * f * det * seg_t + j) * (0.5 if j < 3 else 0.28)
            s += 0.5 * np.sin(2 * np.pi * f * 2 * seg_t) * 0.12
        trem = 0.85 + 0.15 * np.sin(2 * np.pi * 0.11 * seg_t + ci)
        pad[ci * seg:(ci + 1) * seg] += s * env * trem * 0.30
    # soft bass pulse on each bar (4 s bars)
    for bar in range(15):
        f0 = chords[bar // 4][0] / 2
        a = int(bar * 4 * SR)
        b = min(n, a + int(4 * SR))
        bt = np.arange(b - a, dtype=np.float32) / SR
        pad[a:b] += 0.22 * np.sin(2 * np.pi * f0 * bt) * np.exp(-bt * 0.5)
    # seeded pentatonic plucks
    rng = np.random.default_rng(7)
    pent = [440.00, 523.25, 587.33, 659.25, 783.99, 880.00, 1046.50]
    for k in range(110):
        start = int(rng.random() * (DUR - 1) * SR)
        f = pent[int(rng.integers(0, len(pent)))]
        ln = int(0.9 * SR)
        e = min(n - start, ln)
        tt = np.arange(e, dtype=np.float32) / SR
        pluck = np.sin(2 * np.pi * f * tt) * np.exp(-tt * 5.0) * 0.16
        pad[start:start + e] += pluck
    # master fade in/out + normalise
    fade = np.minimum(1.0, t / 2.0) * np.minimum(1.0, (DUR - t) / 3.0)
    pad *= np.clip(fade, 0, 1)
    peak = np.max(np.abs(pad))
    pad = pad / peak * 0.85
    stereo = np.stack([pad, pad * 0.96], axis=1)
    pcm = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return path


# ---------------------------------------------------------------- render
def main():
    wav = os.path.join(HERE, "_audio.wav")
    synth_audio(wav)
    tmp_v = os.path.join(HERE, "_video_only.mp4")
    enc = subprocess.Popen([
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
        "-r", str(FPS), "-i", "-",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-crf", "20", "-preset", "medium",
        tmp_v,
    ], stdin=subprocess.PIPE)
    import time
    t0 = time.time()
    for i in range(NFRAMES):
        enc.stdin.write(frame_at(i).tobytes())
        if (i + 1) % 240 == 0:
            el = time.time() - t0
            print(f"frame {i + 1}/{NFRAMES}  {el:.0f}s elapsed", flush=True)
    enc.stdin.close()
    enc.wait()
    if enc.returncode != 0:
        sys.exit("ffmpeg video encode failed")
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-i", tmp_v, "-i", wav,
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest",
        OUT_MP4,
    ], check=True)
    os.remove(tmp_v)
    os.remove(wav)
    print(OUT_MP4)


if __name__ == "__main__":
    main()
