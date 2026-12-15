"""Build carousel 031: python studio/build_carousel_031.py"""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from PIL import Image
from core import exporter, store
from packages.carousel_031 import PACKAGE, SLIDES, SLUG
from render import carousel_rupee as R


def main():
    store.init()
    out = exporter.OUT / SLUG; out.mkdir(parents=True, exist_ok=True)
    ims = R.render_all(SLIDES, out)
    if R.WARN:
        print("WARNINGS:", *R.WARN, sep="\n  ")
    sheet = Image.new("RGB", (5 * 432, 2 * 540), "white")
    for i, im in enumerate(ims):
        sheet.paste(im.convert("RGB").resize((432, 540)), ((i % 5) * 432, (i // 5) * 540))
    sheet.save(out / "contact_sheet.png")
    exporter.write_carousel_folder(store.package("carousel-031"))
    print("built", out)


if __name__ == "__main__":
    main()
