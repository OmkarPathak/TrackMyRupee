"""Build a small copy of the vendored icon font with the icons the app uses.

The full Bootstrap Icons font is 128 KB (about 2,000 icons) and every page loads it. This keeps the icons whose name appears
in the project's own templates, scripts and Python. The full font stays as a second @font-face for all the other icons
(`unicode-range`), so a browser fetches it only for a page that shows one of them, such as a blog post: an icon can
never go missing, it can only be slower.

Regenerate with `python manage.py subset_icons` (needs `pip install fonttools brotli`); a test fails when an icon the app uses is
not in the small font.
"""
import re

from finance_tracker.css_purge import BASE, TOKEN, used_tokens

FOLDER = BASE / 'static/vendor/bootstrap-icons'
CSS = FOLDER / 'bootstrap-icons.min.css'
FULL_FONT = FOLDER / 'fonts/bootstrap-icons.woff2'
SMALL_FONT = FOLDER / 'fonts/bootstrap-icons-app.woff2'

ICON = re.compile(r'\.bi-([a-z0-9-]+)::before\{content:"\\([0-9a-f]+)"\}')
FACES = re.compile(r'(?:@font-face\{[^}]*\})+')
# A browser places a line by the first font that covers the space, so the small font has to claim it (it need not hold one).
# Without it the browser measures with some other font, and every icon is drawn a few pixels too high.
SPACE = 'U+20,'
FACE = '@font-face{{font-display:block;font-family:bootstrap-icons;src:url("fonts/{file}") format("woff2");unicode-range:{ranges}}}'


def all_icons() -> dict[str, int]:
    return {name: int(code, 16) for name, code in ICON.findall(CSS.read_text(encoding='utf-8'))}


def used_codes() -> set[int]:
    """The icons named anywhere in the project, as `bi-name` or as the bare name (icons are often passed around without the
    prefix). A name that is also an everyday word is kept too: a few more bytes, and nothing missed."""
    tokens = used_tokens()
    for path in (BASE / 'expenses/management').rglob('*.py'):          # (the demo account's categories)
        tokens.update(TOKEN.findall(path.read_text(encoding='utf-8')))
    built = tuple(t[3:] for t in tokens if re.fullmatch(r'bi-[a-z0-9-]+-', t))      # `bi-caret-{{ direction }}-fill`
    return {code for name, code in all_icons().items()
            if name in tokens or f'bi-{name}' in tokens or (built and name.startswith(built))}


def ranges(codes) -> str:
    out: list[list[int]] = []
    for code in sorted(codes):
        if out and code == out[-1][1] + 1:
            out[-1][1] = code
        else:
            out.append([code, code])
    return ','.join(f'U+{a:X}' if a == b else f'U+{a:X}-{b:X}' for a, b in out)


def small_font_codes() -> set[int]:
    """What the committed stylesheet says the small font holds."""
    found = re.search(re.escape(SMALL_FONT.name) + r'[^}]*unicode-range:([^}]*)', CSS.read_text(encoding='utf-8'))
    codes: set[int] = set()
    for part in found[1].replace('U+', '').split(',') if found else ():
        first, _, last = part.partition('-')
        codes.update(range(int(first, 16), int(last or first, 16) + 1))
    return codes


def build() -> int:
    from fontTools import subset

    codes = used_codes()
    options = subset.Options(flavor='woff2', layout_features=[], hinting=False)
    font = subset.load_font(str(FULL_FONT), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=codes)
    subsetter.subset(font)
    subset.save_font(font, str(SMALL_FONT), options)
    rest = set(all_icons().values()) - codes
    faces = FACE.format(file=FULL_FONT.name, ranges=ranges(rest)) + FACE.format(file=SMALL_FONT.name, ranges=SPACE + ranges(codes))
    CSS.write_text(FACES.sub(lambda _: faces, CSS.read_text(encoding='utf-8'), count=1), encoding='utf-8')
    return len(codes)
