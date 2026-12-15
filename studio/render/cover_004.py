"""Reel 031 cover (calm paper): 1080x1920 + 1080x1350 crop."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw
from render import mascot
from render.brand import C, Canvas, rgb
BLOG = Path(__file__).resolve().parents[1] / "assets" / "blog_a_year"


def shot(c, name, x, y, w):
    im = Image.open(BLOG / name).convert("RGB").crop((40, 130, 1560, 1060)); h = round(im.height * w / im.width)
    im = im.resize((w * 2, h * 2), Image.LANCZOS).convert("RGBA"); m = Image.new("L", im.size, 0); ImageDraw.Draw(m).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=44, fill=255); im.putalpha(m)
    c.shadow(x - 14, y - 14, w + 28, h + 28, 34, alpha=0.1); c.rrect(x - 14, y - 14, w + 28, h + 28, 34, fill=rgb("#FFFFFF")); c.img.paste(im, (c._s(x), c._s(y)), im)
    return h


def build():
    W, H = 1080, 1920
    c = Canvas(W, H, bg=C["paper"])
    c.logo(90, 330, 56, True, word_color=C["ink900"], word_size=30)
    c.text(90, 520, "I couldn't find it.", "pjxb", 84, rgb(C["ink900"])); c.text(90, 620, "So I built it.", "pjxb", 84, rgb(C["coral400"]))
    h = shot(c, "tmr-year-day-one.png", 90, 700, 440); shot(c, "tmr-year-today.png", 550, 700, 440)
    c.text(90 + 220, 700 + h + 56, "DEC 2025", "pjxb", 30, rgb(C["coral400"]), "m", 2); c.text(550 + 220, 700 + h + 56, "DEC 2026", "pjxb", 30, rgb(C["teal400"]), "m", 2)
    mascot.draw(c, 540, 1480, 260, t=0.8, mood="talk", pal=mascot.LIGHT, mouth=("C", 0.5), mstyle=mascot.NARRATOR_MSTYLE)
    return c.done()


if __name__ == "__main__":
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    im = build(); im.save(out / "cover_1080x1920.png"); im.crop((0, 285, 1080, 1635)).save(out / "cover_grid_crop_1080x1350.png")
