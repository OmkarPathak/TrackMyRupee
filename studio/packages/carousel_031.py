"""Carousel 031 — "Maine ye app isliye banaya" (founder story, from the blog 'A Year of TrackMyRupee',
15 Dec 2026). Hinglish. Real screenshots from the blog + the real app. Series: Building TrackMyRupee."""
from pathlib import Path

SLUG = "trackmyrupee_carousel_031_a_year_of_trackmyrupee"
IMG = Path(__file__).resolve().parents[1] / "assets" / "blog_a_year"
CAP = Path(__file__).resolve().parents[1] / "assets" / "app_captures"

SLIDES = [
    {"kind": "cover", "pill": "Ek saal, TrackMyRupee", "h1": ["Maine ye app", "isliye banaya."], "accent": ["Mujhe mila hi nahi."],
     "body": ["Ek git init se shuru hua.", "Ye uska poora safar hai."], "note": "Hook: promise of a story + curiosity ('why didn't it exist?')."},
    {"kind": "statement", "h2": ["Salary 1 ko aati hai.", "20 tak hisaab gayab."], "y": 413, "accent": ["Ek khamosh sa dar."], "accent_y": 606, "accent_col": "#C23E26",
     "body": ["Apne hi teen hafte ka hisaab", "explain nahi kar paana."], "body_y": 730, "note": "The itch (blog: 'The itch'). Relatable, no product yet."},
    {"kind": "list", "h2": ["Maine kya kya", "try kiya:"], "cards": [("Spreadsheet", "11 din chali"), ("Ek expense app", "SMS maanga"), ("Doosra app", "Loans pe nudge")],
     "accent": ["Dono se dil", "bhar gaya."], "note": "Failed attempts (spreadsheet 11 days; apps wanted SMS / pushed loans). No competitor names."},
    {"kind": "versus", "h2": ["Do hi tarah ke", "tools mile:"],
     "cards": [("Powerful, par nosy", ["SMS, email, bank login maangte hain", "Poori zindagi ka access"], "#C23E26"),
               ("Private, par basic", ["Haath se bharo, data private", "Bas ek fancy notepad"], "#0F7658")],
     "accent": ["Dono ek saath", "nahi mila."], "note": "The gap — the core idea of the blog ('I could not find an app that was both')."},
    {"kind": "shot", "h2": ["Pehla version:", "bhadda, par mera."], "image": IMG / "tmr-year-day-one.png", "img_w": 800,
     "caption": ["28 Dec 2025 · FinanceTracker.", "Excel upload, ek table, teen neele cards."], "note": "Real screenshot from the blog: Day one."},
    {"kind": "shot", "h2": ["Phir naam badla:", "TrackMyRupee."], "image": IMG / "tmr-year-rebrand.png", "img_w": 800,
     "caption": ["2 Jan 2026. \"Finance Tracker\" ek category hai.", "\"TrackMyRupee\" ek nazariya."], "note": "Real screenshot from the blog: the rebrand."},
    {"kind": "checks", "h2": ["Teen rules:"], "items": [("SMS nahi. Bank link nahi.", True), "Open source: khud code padho", "Hindi aur Marathi bhi"],
     "accent": ["Yahi product hai."], "note": "The three decisions (blog: 'Three decisions I'd make again')."},
    {"kind": "shot", "h2": ["Aur phir jaadu:", "bas likh do."], "image": CAP / "add_parsed.png", "crop": (0, 315, 1170, 1680), "img_w": 500, "y0": 430,
     "caption": ["\"swiggy 320\" likho. Amount, category,", "payment khud bhar jaate hain."], "note": "Real app capture (demo account): quick add."},
    {"kind": "shot", "h2": ["Ek saal baad:", "sab ek hi jagah."], "image": IMG / "tmr-year-today.png", "img_w": 800,
     "caption": ["15 Dec 2026 · 1,690+ commits.", "Kharche, net worth, goals: ek jagah."], "note": "Real screenshot from the blog: today."},
    {"kind": "cta", "h2": ["Khud dekho,", "bina signup."], "accent": ["Free demo ready hai."], "button": "Free demo try karo", "url": "trackmyrupee.com/demo",
     "body": ["Abhi shuruaat hai. Feedback chahiye.", "Aap kya bana rahe ho? Comment karo."], "note": "CTA: demo + humble ask (blog: 'We're early')."},
]


def _text(s):
    parts = []
    for k in ("pill", "h1", "h2", "accent", "body", "caption"):
        v = s.get(k)
        if isinstance(v, list): parts += v
        elif v: parts.append(v)
    parts += [c[0] for c in s.get("cards", []) if isinstance(c[0], str)] + [x if isinstance(x, str) else x[0] for x in s.get("items", [])]
    for c in s.get("cards", []):
        if len(c) > 1 and isinstance(c[1], list): parts += c[1]
    return parts


PACKAGE = {
    "id": "carousel-031", "kind": "carousel", "version": 1, "status": "review", "slug": SLUG,
    "title": "Maine ye app isliye banaya — mujhe mila hi nahi", "language": "Hinglish (Roman script)",
    "source": "Blog: 'A Year of TrackMyRupee: I Built It Because I Couldn't Find It' (omkarpathak.in, 15 Dec 2026) — the director's own post; screenshots are his.",
    "strategy": {
        "pillar": "E — Founder & brand storytelling (series: Building TrackMyRupee)",
        "audience": "Salaried 22–35, privacy-conscious people, indie-builder / startup-curious Indians",
        "objective": "Make people connect with the WHY (the gap: powerful-but-nosy vs private-but-basic), build trust through honesty, drive free-demo taps and a share to 'someone who'd want a private tracker'.",
        "format": "10-slide narrative carousel: hook → itch → failed attempts → the gap → proof (real screenshots) → principles → magic moment → today → CTA",
        "story_arc": "Want → obstacle → gap → build → proof → principle → payoff → invitation",
        "reel_pair": "Companion founder-story Reel (English, director's voice).",
    },
    "hooks": {"selected": 0, "options": ["Maine ye app isliye banaya. Mujhe mila hi nahi.", "Ek saal pehle ye app aisa dikhta tha.", "Salary 1 ko aati hai, 20 tak hisaab gayab.", "Maine spreadsheet 11 din chalayi. Phir?", "Koi finance app ek saath powerful aur private kyun nahi tha?"]},
    "slides": [{"n": i + 1, "kind": s["kind"], "headline": " ".join(s.get("h1") or s.get("h2") or [""]), "body": " · ".join(_text(s)), "visual": s["note"],
                "layout": f"type={s['kind']}; Rupee Minis style (see render/carousel_rupee.py)", "background": "#FBF9F5",
                "typography": "Plus Jakarta Sans ExtraBold headlines; Italic accents; Medium body"} for i, s in enumerate(SLIDES)],
    "publishing": {
        "caption_hook": "Maine ye app isliye banaya kyunki mujhe mila hi nahi. 🧵",
        "caption": "Maine ye app isliye banaya kyunki mujhe mila hi nahi. 🧵\n\nSalary 1 tareekh ko aati hai, 20 tak hisaab gayab. Spreadsheet sirf 11 din chali. Jo apps try kiye, unhe mere SMS aur bank login chahiye the. Ek taraf powerful par nosy tools, doosri taraf private par fancy notepad. Dono ek saath nahi mila.\n\nToh ek saal pehle maine editor khola. Pehla version bhadda tha — par mera tha. Teen rules aaj bhi wahi hain: SMS nahi, bank linking nahi, aur open source.\n\nSwipe karke dekho ek saal ka safar (saare screenshots asli hain). 👉\n\n👉 Free demo try karo — link in bio, signup ki zaroorat nahi.\n💬 Aap kya bana rahe ho? Comment mein batao.\n💾 Save karo agar aap bhi apna kuch bana rahe ho.\n\nAbhi shuruaat hai — aapka feedback sabse zyada kaam aata hai.",
        "cta": "Free demo try karo — link in bio",
        "hashtags_core": ["#BuildInPublic", "#IndianStartups", "#FintechIndia", "#FounderStory", "#TrackMyRupee"],
        "hashtags_extended": ["#PersonalFinanceIndia", "#OpenSource"],
        "hashtag_note": "Use the 5 core tags + at most 2 extended.",
        "pinned_comment": "Aap kya bana rahe ho aajkal? Neeche batao — mujhe sunna hai. 👇",
        "story_text": ["Story 1: slide 1 with a poll — 'Kabhi koi app SMS permission ki wajah se uninstall kiya?' Haan / Nahi", "Story 2: 'Pehla version vs aaj' (slides 5 and 9)", "Story 3 (link sticker): 'Free demo — trackmyrupee.com/demo'"],
        "alt_text": "Founder-story carousel in Hinglish: why TrackMyRupee was built — the 1st-to-20th salary problem, the failed spreadsheet and apps, the gap between powerful and private tools, real screenshots from day one to today, and three rules.",
    },
    "asset_checklist": [{"item": "10 slide PNGs 1080×1350", "status": "done", "file": "slide_01.png … slide_10.png"}, {"item": "Carousel PDF", "status": "done", "file": "carousel.pdf"},
                        {"item": "Contact sheet", "status": "done", "file": "contact_sheet.png"}],
    "fact_check_flags": [], "learning_log": {"approved": False, "notes": []},
}
