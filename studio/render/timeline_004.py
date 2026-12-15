"""Reel 031 timing. With the director's recording (assets/vo/reel_004_user/durations.json) scene windows
follow the clips; otherwise they are estimated from the script (3.1 words/s + 0.15s per sentence)."""
import json, os, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from packages.reel_004 import PACKAGE

VOICE = os.environ.get("REEL4_VO", "est")
VO_DIR = ROOT / "assets" / "vo" / "reel_004_user"
VO_TEXT = [s["vo_en"] for s in PACKAGE["scenes"]]
MIN_WIN = [4.0, 8.0, 5.6, 6.4, 8.0, 5.0]
BUFFER, VO_OFFSET = 0.4, 0.1


def _est(t):
    return len(t.split()) / 3.1 + 0.15 * len(re.findall(r"[.?!:]", t))


if VOICE == "user" and (VO_DIR / "durations.json").exists():
    DURS = json.loads((VO_DIR / "durations.json").read_text())
    SEGS = json.loads((VO_DIR / "segments.json").read_text()) if (VO_DIR / "segments.json").exists() else None
else:
    DURS, SEGS = [round(_est(t), 2) for t in VO_TEXT], None
SCENES, _t = [], 0.0
for _i, _d in enumerate(DURS):
    _w = max(MIN_WIN[_i], _d + BUFFER); SCENES.append((round(_t, 3), round(_t + _w, 3))); _t += _w
DUR = round(_t, 3)
STARTS = [a + VO_OFFSET for a, _ in SCENES]
ENDS = [b for _, b in SCENES]


def beat(i, phrase, lead=0.0):
    txt = VO_TEXT[i]; k = txt.find(phrase)
    if k < 0:
        raise ValueError(f"{phrase!r} not in scene {i+1}")
    if SEGS:
        from render.timeline_003 import _assign  # same chunk-to-segment alignment as Reel 003
        for (a, b), (c0, c1) in zip(SEGS[i], _assign(txt, SEGS[i])):
            if c0 <= k < c1:
                return STARTS[i] + a + (k - c0) / max(c1 - c0, 1) * (b - a) - lead
        return STARTS[i] + SEGS[i][-1][1] - lead
    return STARTS[i] + DURS[i] * (k / max(1, len(txt))) - lead
