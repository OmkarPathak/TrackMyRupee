"""Reel 031 — "I built it because I couldn't find it" (founder story). Calm-paper style, Rupee Minis
narrates (Line mouth, audio-driven when the director's recording exists), real screenshots from the
blog (assets/blog_a_year) and the real app (assets/app_captures). Timing: timeline_004.py."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from functools import lru_cache
from multiprocessing import Pool
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render import mascot, timeline_004 as T  # noqa: E402
from render.brand import C, Canvas, clamp, prog, rgb  # noqa: E402
from render.reel_001 import env, io, lerp, mix, pill, put_app, q, rise, txt  # noqa: E402

W, H, FPS, DUR = 1080, 1920, 60, T.DUR
LM, S = 72, T.SCENES
BLOG = Path(__file__).resolve().parents[1] / "assets" / "blog_a_year"
CUES_PATH = T.VO_DIR / "cues.json"
_cues = None


def cue(n):
    global _cues
    if _cues is None:
        _cues = json.loads(CUES_PATH.read_text()) if (T.VOICE == "user" and CUES_PATH.exists()) else []
    return _cues[n] if n < len(_cues) else {"shape": "X", "open": 0.0, "energy": 0.0}


@lru_cache(maxsize=16)
def blog_img(name, w, crop=None):
    im = Image.open(BLOG / name).convert("RGB")
    if crop:
        im = im.crop(crop)
    h = round(im.height * w / im.width)
    im = im.resize((w * 2, h * 2), Image.LANCZOS).convert("RGBA")
    m = Image.new("L", im.size, 0); ImageDraw.Draw(m).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=44, fill=255)
    im.putalpha(m)
    return im, w, h


def put_blog(c, name, x, y, w, a=1.0, crop=None):
    if a <= 0.01:
        return 0
    im, w, h = blog_img(name, w, crop)
    c.shadow(x - 16, y - 16, w + 32, h + 32, 36, alpha=0.10 * a)
    c.rrect(x - 16, y - 16, w + 32, h + 32, 36, fill=rgb("#FFFFFF", a))
    if a < 1:
        im = im.copy(); im.putalpha(im.getchannel("A").point(lambda v: int(v * a)))
    c.img.paste(im, (c._s(x), c._s(y)), im)
    return h


def draw_mascot(c, t, n):
    corner, end = (925, 345, 190), (540, 700, 300)
    if t < S[5][0]:
        cx, yb, sz = corner
    else:
        k = io(prog(t, S[5][0], 0.6)); cx, yb, sz = (lerp(a, b, k) for a, b in zip(corner, end))
    cu = cue(n); en = cu["energy"]
    if t < 0.5:
        sz *= max(0.01, min(1.06, q(prog(t, 0.05, 0.4)) * 1.03))
    wide = T.beat(1, "By the 20th") - 0.1 <= t < T.beat(1, "A spreadsheet") or T.beat(4, "Done") <= t < S[4][1] + 0.2
    mood = "wide" if wide else "talk"
    if t >= S[5][0] + 0.3:
        mood = "happy" if cu["shape"] == "X" else "talk"
    rot = math.sin(t * 2.1) * 1.6 + en * 2.2 * math.sin(t * 9)
    mascot.draw(c, cx, yb, sz, t=t, mood=mood, rot=rot, squash=0.05 * en, pal=mascot.LIGHT, wiggle=0.6,
                mouth=(cu["shape"], cu["open"]), mstyle=mascot.NARRATOR_MSTYLE, blink=1.0 if (t % 3.3) < 0.12 else 0.0)


def hdr(c, t, a0, l1, l2=None, size=76, e=1.0, col2="coral400", y1=330, y2=430):
    a, dy = rise(t, a0); txt(c, LM, y1 + dy, l1, "pjxb", size, C["ink900"], a * e)
    if l2:
        a, dy = rise(t, a0 + 0.3); txt(c, LM, y2 + dy, l2, "pjxb", size, C[col2], a * e)


def tag(c, x, y, s, fg, bg, size=22, a=1.0):
    w = c.text_width(s, "pjsb", size, 2) + 40
    c.rrect(x, y - 24, w, 48, 24, fill=rgb(bg, a)); txt(c, x + 20, y + size * 0.36, s, "pjsb", size, fg, a, "l", 2)


def scene1(c, t):
    a0, b0 = S[0]; e = env(t, a0, b0, 0.1, 0.25)
    a, dy = rise(t, 0.0, 0.3, 14); txt(c, LM, 330 + dy, "This was my app.", "pjxb", 76, C["ink900"], max(0.9, a) * e)
    tt = T.beat(0, "Today") - 0.1
    a, dy = rise(t, tt, 0.35); txt(c, LM, 430 + dy, "This is it now.", "pjxb", 76, C["coral400"], a * e)
    cw = 700; x = (W - cw) // 2
    crop = (40, 130, 1560, 1060)
    a1 = max(0.92, q(prog(t, 0.0, 0.25))) * e
    put_blog(c, "tmr-year-day-one.png", x, 500 + (1 - q(prog(t, 0.0, 0.3))) * 14, cw, a1, crop)
    tag(c, x - 8, 500, "DEC 2025 · DAY ONE", "#FFFFFF", C["coral400"], 20, a1)
    a2 = q(prog(t, tt, 0.4)) * e
    y2 = 950 + (1 - q(prog(t, tt, 0.4))) * 40
    put_blog(c, "tmr-year-today.png", x, y2, cw, a2, crop)
    tag(c, x - 8, y2, "DEC 2026 · TODAY", "#FFFFFF", C["teal400"], 20, a2)


def scene2(c, t):
    a0, b0 = S[1]; e = env(t, a0, b0, 0.25, 0.25)
    t_paid, t_20, t_sheet, t_apps = T.beat(1, "I get paid") - 0.1, T.beat(1, "By the 20th") - 0.1, T.beat(1, "A spreadsheet") - 0.15, T.beat(1, "The apps") - 0.15
    p1 = env(t, a0, t_sheet - 0.05, 0.25, 0.25) * e; p2 = env(t, t_sheet + 0.05, b0, 0.3, 0.25) * e
    if p1 > 0.01:
        hdr(c, t, t_paid, "Paid on the 1st.", None, 80, e=p1)
        a, dy = rise(t, t_20 - 0.1); txt(c, LM, 430 + dy, "Lost by the 20th.", "pjxb", 80, C["coral400"], a * p1)
        bx, by, bw, bh = LM, 640, W - 2 * LM, 64
        g = q(prog(t, t_paid, 0.4)) * p1
        c.rrect(bx, by, bw, bh, 32, fill=rgb("#E9E6E1", g))
        fill = 1 - 0.88 * io(prog(t, t_20 - 0.2, 1.3))
        col = tuple(int(lerp(rgb(C["teal200"])[j], rgb(C["coral200"])[j], io(prog(t, t_20 - 0.2, 1.3)))) for j in range(3))
        if fill > 0.02:
            c.rrect(bx, by, bw * fill, bh, 32, fill=col + (int(255 * g),))
        txt(c, bx, by + 120, "1st", "pjxb", 44, C["ink900"], g); txt(c, bx + bw, by + 120, "20th ?", "pjxb", 44, C["coral400"], g, "r")
        txt(c, W / 2, by + 260, "Where did it go?", "pjsb", 46, C["grey"], q(prog(t, t_20 + 0.5, 0.4)) * p1, "m")
    if p2 > 0.01:
        hdr(c, t, t_sheet + 0.05, "So I tried.", None, 80, e=p2)
        for k, (lab, tg, tb) in enumerate((("Spreadsheet", "11 days", t_sheet + 0.2), ("The apps", "wanted my SMS", t_apps + 0.0))):
            ce = env(t, tb, b0, 0.3, 0.25) * e
            if ce <= 0.01:
                continue
            y = 520 + k * 150 + (1 - q(prog(t, tb, 0.4))) * 22
            c.card(LM, y, W - 2 * LM, 120, 30, alpha=ce)
            c.ellipse(LM + 62, y + 60, 26, fill=rgb(C["coral400"], ce))
            c.line([(LM + 51, y + 49), (LM + 73, y + 71)], (255, 255, 255, int(255 * ce)), 5); c.line([(LM + 73, y + 49), (LM + 51, y + 71)], (255, 255, 255, int(255 * ce)), 5)
            txt(c, LM + 112, y + 76, lab, "pjxb", 38, C["ink900"], ce)
            pw = c.text_width(tg, "pjsb", 28, 0) + 48
            c.rrect(W - LM - 34 - pw, y + 30, pw, 60, 30, outline=rgb(C["coral400"], ce), width=3); txt(c, W - LM - 34 - pw / 2, y + 70, tg, "pjsb", 28, C["coral400"], ce, "m")


def scene3(c, t):
    a0, b0 = S[2]; e = env(t, a0, b0, 0.25, 0.25)
    hdr(c, t, a0 + 0.05, "Two kinds of apps.", None, 76, e=e)
    spec = [(T.beat(2, "Powerful") - 0.1, "Powerful, but nosy", ["SMS, email, bank login", "Wants it all"], C["coral400"]),
            (T.beat(2, "Private ones") - 0.1, "Private, but basic", ["Fill it by hand", "A fancy notepad"], C["teal400"])]
    for k, (ta, title, lines, col) in enumerate(spec):
        ce = env(t, ta, b0, 0.3, 0.25) * e
        if ce <= 0.01:
            continue
        y = 440 + k * 262 + (1 - q(prog(t, ta, 0.4))) * 24
        c.card(LM, y, W - 2 * LM, 232, 36, alpha=ce)
        txt(c, LM + 40, y + 70, title, "pjxb", 44, col, ce, "l", -1)
        for j, ln in enumerate(lines):
            txt(c, LM + 40, y + 128 + j * 52, ln, "pj", 38, C["ink900"], ce)
    tn = T.beat(2, "Nothing was both") - 0.1
    k = q(prog(t, tn, 0.4)) * e
    txt(c, LM, 1050, "Nothing was both.", "pjxb", int(84 * (1 + 0.15 * (1 - q(prog(t, tn + 0.1, 0.3))))), C["coral400"], k)


def scene4(c, t):
    a0, b0 = S[3]; e = env(t, a0, b0, 0.25, 0.25)
    hdr(c, t, T.beat(3, "So I opened") - 0.1, "So I built it.", None, 80, e=e)
    t_d1, t_mine, t_nobody = T.beat(3, "Day one") - 0.1, T.beat(3, "But it was mine") - 0.1, T.beat(3, "Nobody") - 0.1
    cw, x = 640, 220
    p1 = env(t, t_d1, t_mine + 0.3, 0.3, 0.25) * e; p2 = env(t, t_mine + 0.4, b0, 0.3, 0.25) * e
    if p1 > 0.01:
        y = 470 + (1 - q(prog(t, t_d1, 0.4))) * 26
        h = put_blog(c, "tmr-year-day-one.png", x, y, cw, p1)
        tag(c, x - 8, y, "28 DEC 2025 · FINANCETRACKER", "#FFFFFF", C["coral400"], 20, p1)
        txt(c, LM, y + h + 100, "Ugly.", "pjxb", 80, C["coral400"], q(prog(t, t_d1 + 0.5, 0.35)) * p1)
    if p2 > 0.01:
        y = 470 + (1 - q(prog(t, t_mine + 0.4, 0.4))) * 26
        h = put_blog(c, "tmr-year-rebrand.png", x, y, cw, p2)
        tag(c, x - 8, y, "2 JAN 2026 · TRACKMYRUPEE", "#FFFFFF", C["teal400"], 20, p2)
        txt(c, LM, y + h + 100, "But mine.", "pjxb", 80, C["teal400"], q(prog(t, t_mine + 0.7, 0.35)) * p2)
    txt(c, LM, 1250, "Nobody reading my SMS.", "pjsb", 40, C["grey"], q(prog(t, t_nobody, 0.4)) * e)


def scene5(c, t):
    a0, b0 = S[4]; e = env(t, a0, b0, 0.25, 0.25)
    t_type = T.beat(4, "And you just type") - 0.1
    p1 = env(t, a0, t_type - 0.05, 0.25, 0.22) * e; p2 = env(t, t_type + 0.05, b0, 0.3, 0.25) * e
    if p1 > 0.01:
        hdr(c, t, a0 + 0.05, "Three rules.", None, 84, e=p1)
        for k, (ph, lab) in enumerate((("no SMS", "No SMS"), ("no bank linking", "No bank linking"), ("open source", "Open source"))):
            ta = T.beat(4, ph) - 0.1; ce = env(t, ta, t_type - 0.05, 0.3, 0.22) * e
            if ce <= 0.01:
                continue
            y = 480 + k * 140 + (1 - q(prog(t, ta, 0.4))) * 24
            c.card(LM, y, W - 2 * LM, 112, 30, alpha=ce); c.check(LM + 58, y + 56, 24, C["teal400"], ce); txt(c, LM + 108, y + 72, lab, "pjxb", 42, C["ink900"], ce)
    if p2 > 0.01:
        hdr(c, t, t_type + 0.05, "Just type it.", None, 84, e=p2)
        td = T.beat(4, "Done") - 0.1
        txt(c, LM, 430, "Done.", "pjxb", int(84 * (1 + 0.15 * (1 - q(prog(t, td + 0.1, 0.3))))), C["coral400"], q(prog(t, td, 0.3)) * p2)
        n = min(10, int(max(0, t - (t_type + 0.5)) / 0.11) + 1)
        name = "add_parsed" if t >= t_type + 1.9 else f"add_t{n:02d}"
        y = 540 + (1 - q(prog(t, t_type + 0.1, 0.4))) * 26
        put_app(c, name, (W - 660) // 2, y, 660, 105, 560, p2)
        txt(c, W / 2, 520, "DEMO ACCOUNT · REAL APP", "pjsb", 22, C["grey"], p2 * 0.9, "m", 3)


def scene6(c, t):
    t0 = S[5][0]
    if t < t0:
        return
    a = q(prog(t, t0 + 0.35, 0.4)); b = q(prog(t, t0 + 0.7, 0.4)); d = q(prog(t, t0 + 1.0, 0.4)); f = q(prog(t, t0 + 1.35, 0.4))
    c.logo(W / 2 - 40, 790 - (1 - a) * 18, 80, False)
    txt(c, W / 2, 960, "TrackMyRupee", "pjxb", 92, C["ink900"], a, "m")
    txt(c, W / 2, 1030, "Built because I couldn't find it.", "pjsb", 36, C["coral400"], b, "m")
    c.card(W / 2 - 320, 1110, 640, 118, 59, fill=C["teal400"], alpha=d)
    txt(c, W / 2, 1186, "Try the free demo", "pjxb", 48, "#FFFFFF", d, "m")
    txt(c, W / 2, 1290, "trackmyrupee.com/demo", "pjsb", 38, C["ink900"], f, "m")
    txt(c, W / 2, 1356, "No bank login  ·  No SMS access", "pj", 30, C["grey"], f, "m")


def frame(n):
    t = n / FPS
    c = Canvas(W, H, bg=C["paper"])
    if t < S[5][0] - 0.2:
        c.logo(LM, 110, 46, True, word_color=C["ink900"], word_size=26)
    scene1(c, t); scene2(c, t); scene3(c, t); scene4(c, t); scene5(c, t); scene6(c, t)
    draw_mascot(c, t, n)
    return c.done().tobytes()


def render(out, preview=None):
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
    if preview:
        for n in preview:
            Image.frombytes("RGB", (W, H), frame(n)).save(out.parent / f"preview_{n:05d}.png")
        return
    total = int(DUR * FPS)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-an",
           "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    with Pool(4) as pool:
        for i, buf in enumerate(pool.imap(frame, range(total), chunksize=8)):
            p.stdin.write(buf)
            if i % 300 == 0:
                print(f"  frame {i}/{total}", flush=True)
    p.stdin.close(); p.wait()


if __name__ == "__main__":
    args = sys.argv[1:]; prev = None
    if "--preview" in args:
        i = args.index("--preview"); prev = [int(x) for x in args[i + 1].split(",")]; args = args[:i]
    render(args[0], prev)
