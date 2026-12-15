"""SFX bed for Reel 031 (synthesised)."""
import sys, wave
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from render.sfx import SR, chime, ding, pop, thud, tick, type_click, whoosh
from render import timeline_004 as T


def build():
    S, B = T.SCENES, T.beat
    out = np.zeros(int(SR * T.DUR) + SR)
    def put(x, at, g=1.0):
        i = max(0, int(at * SR)); out[i:i + len(x)] += x[:len(out) - i] * g
    put(ding(), 0.03, .6); put(pop(520), 0.05, .4); put(whoosh(.6), B(0, "Today") - 0.15, .4); put(pop(640), B(0, "Today") + 0.2, .4)
    put(pop(480), B(1, "I get paid"), .4); put(thud(), B(1, "By the 20th") + 0.8, .5)
    put(whoosh(.5), B(1, "A spreadsheet") - 0.25, .35); put(pop(420), B(1, "A spreadsheet"), .45); put(pop(380), B(1, "The apps"), .45)
    for ph in ("Powerful", "Private ones"): put(pop(540), B(2, ph) - 0.1, .45)
    put(thud(), B(2, "Nothing was both"), .6)
    put(whoosh(.5), B(3, "Day one") - 0.2, .35); put(pop(500), B(3, "Day one"), .4); put(whoosh(.5), B(3, "But it was mine") - 0.1, .35); put(chime(), B(3, "But it was mine") + 0.3, .35)
    for ph in ("no SMS", "no bank linking", "open source"): put(tick(760), B(4, ph) - 0.05, .5)
    t0 = B(4, "And you just type") + 0.4
    for i in range(10): put(type_click(), t0 + i * 0.11, 1)
    put(ding(1760), B(4, "Done"), .5)
    put(whoosh(.5), S[5][0] - 0.2, .4); put(chime(), S[5][0] + 0.5, .8)
    return np.tanh(out * 1.1)[:int(SR * T.DUR)]


if __name__ == "__main__":
    y = build(); pcm = (np.stack([y, y], 1) * 32767 * .9).astype("<i2")
    with wave.open(sys.argv[1], "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
