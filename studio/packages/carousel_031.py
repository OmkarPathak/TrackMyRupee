"""Carousel 031 — "Maine ye app isliye banaya" (founder story, from the blog 'A Year of TrackMyRupee',
15 Dec 2026). Hinglish. Real screenshots from the blog + the real app. Series: Building TrackMyRupee."""
from pathlib import Path

SLUG = "trackmyrupee_carousel_031_a_year_of_trackmyrupee"
IMG = Path(__file__).resolve().parents[1] / "assets" / "blog_a_year"
CAP = Path(__file__).resolve().parents[1] / "assets" / "app_captures"

SLIDES = [
    {"kind": "cover", "pill": "Ek saal, TrackMyRupee", "h1": ["Mujhe aisa app", "nahi mila."], "accent": ["Toh maine khud banaya."],
     "body": ["Ek saal. 1,693 commits.", "Ye uski poori kahani hai."], "note": "Hook (v3 wording): a clear, spoken-Hinglish statement + the year's scale (1,693 commits, real)."},
    {"kind": "statement", "h2": ["Salary 1 ko aati hai.", "20 tak hisaab gayab."], "y": 413, "accent": ["Ek khamosh sa dar."], "accent_y": 606, "accent_col": "#C23E26",
     "body": ["Apne hi teen hafte ka hisaab", "explain nahi kar paana."], "body_y": 730, "note": "EMOTION 1 — the itch (blog: 'a quiet kind of dread')."},
    {"kind": "list", "h2": ["Maine kya kya", "try kiya:"], "cards": [("Spreadsheet", "11 din chali"), ("Ek expense app", "SMS maanga"), ("Doosra app", "Loans pe nudge")],
     "accent": ["Dono se dil", "bhar gaya."], "note": "Failed attempts. No competitor names."},
    {"kind": "versus", "h2": ["Do hi tarah ke", "tools mile:"],
     "cards": [("Powerful, par nosy", ["SMS, email, bank login maangte hain", "Poori zindagi ka access"], "#C23E26"),
               ("Private, par basic", ["Haath se bharo, data private", "Bas ek fancy notepad"], "#0F7658")],
     "accent": ["Dono ek saath", "nahi mila."], "note": "The gap — the core idea of the blog."},
    {"kind": "shot", "h2": ["Pehla version:", "bhadda, par mera."], "image": IMG / "tmr-year-day-one.png", "crop": (110, 340, 890, 800), "img_w": 920, "mx": 40, "y0": 430,
     "caption": ["27 Dec 2025: git init. 28 Dec: FinanceTracker.", "Koi plan nahi, koi logo nahi."], "note": "Real blog screenshot: day one + the git init date."},
    {"kind": "statement", "h2": ["Pehli baar mere kharche", "ne mujhe wapas dekha."], "y": 413, "accent": ["Chhota tha. Par mera tha."], "accent_size": 68, "accent_y": 610, "accent_col": "#0F7658",
     "body": ["Kisi ne mere SMS nahi padhe.", "Bas mera data, mere laptop par."], "body_y": 750, "note": "EMOTION 2 — blog: 'the first time my spending had ever looked back at me'."},
    {"kind": "shot", "h2": ["Phir naam badla:", "TrackMyRupee."], "image": IMG / "tmr-year-rebrand.png", "crop": (170, 440, 1010, 880), "img_w": 920, "mx": 40, "y0": 430,
     "caption": ["2 Jan 2026. \"Finance Tracker\" ek category hai.", "\"TrackMyRupee\" ek nazariya."], "note": "Real blog screenshot: the rebrand."},
    {"kind": "heatmap", "h2": ["Ek saal.", "Bina ruke."], "note": "CONSISTENCY HERO — real commit heatmap + stats from the public git history (computed 15 Dec 2026)."},
    {"kind": "shot", "h2": ["Mar 2026: pehli baar", "health score aaya."], "image": IMG / "tmr-year-health-score.png", "crop": (180, 560, 920, 900), "img_w": 920, "mx": 40, "y0": 430,
     "caption": ["Savings rate, spending pace, smart insights.", "Pehla net worth card: 20 Mar."], "note": "Consistency: dated real screenshot, March."},
    {"kind": "shot", "h2": ["Jun 2026: Daily mode.", "Aaj kitna kharch safe?"], "image": IMG / "tmr-year-daily-mode.png", "crop": (360, 370, 900, 640), "img_w": 920, "mx": 40, "y0": 430,
     "caption": ["Salary runway, burn rate, safe-to-spend.", "Har mahine kuch naya."], "note": "Consistency: dated real screenshot, June."},
    {"kind": "timeline", "h2": ["Jo screenshot mein", "nahi dikhta:"], "items": [
        {"date": "JUL 2026", "title": "Har account, sahi balance", "sub": ["Ledger ke baad sab add up"], "big": "Jul"},
        {"date": "OCT\u2013NOV 2026", "title": "Commits, har mahine", "sub": ["Family sharing, insights,", "security audit, docs"], "big": "~260"},
        {"date": "NOV 2026", "title": "Guided setup", "sub": ["Naye users ko haath pakad ke"], "big": "Nov"}],
     "y0": 424, "gap": 14, "accent": ["Aaj: sab kuch ek jagah."], "accent_col": "#0F7658",
     "note": "Consistency: the invisible work (Oct\u2013Nov ~260 commits a month, per the blog). Text-only so every word is readable."},
    {"kind": "statement", "h2": ["Ek hafte lagaa,", "sab toot jayega."], "y": 380, "accent": ["pre_ledger_cutover."], "accent_y": 580, "accent_col": "#C23E26",
     "body": ["Us hafte ke database backup ka naam.", "Relaxed aadmi aisa naam nahi rakhta.", "Phir bhi agle din wapas baitha."], "body_y": 690, "note": "EMOTION 3 — vulnerability + persistence (blog: 'Nobody names a file like that when they're relaxed')."},
    {"kind": "checks", "h2": ["Ek saal, wahi rules:"], "items": [("SMS nahi. Bank link nahi.", True), "Open source: khud code padho", "Hindi aur Marathi bhi"],
     "accent": ["Bina badle. Roz ki tarah."], "note": "Consistency of values: the three decisions never changed."},
    {"kind": "shot", "h2": ["Aur phir jaadu:", "bas likh do."], "image": CAP / "add_parsed.png", "crop": (60, 330, 1110, 1150), "img_w": 700, "y0": 430,
     "caption": ["\"swiggy 320\" likho. Amount, category,", "payment khud bhar jaate hain."], "note": "Real app capture (demo account): quick add."},
    {"kind": "statement", "h2": ["Sach batau?", "Banana aasaan tha."], "y": 330, "accent": ["Logon tak pahunchna", "alag kaam hai."], "accent_y": 580, "accent_col": "#C23E26",
     "body": ["Privacy-first app dheere phailta hai.", "Hum abhi shuruaat mein hain."], "body_y": 800, "note": "EMOTION 4 — the honest part ('Building it was the easy part')."},
    {"kind": "cta", "h2": ["Year two mein", "saath chalein?"], "accent": ["Free demo, bina signup."], "button": "Free demo try karo", "url": "trackmyrupee.com/demo",
     "body": ["Jinhone try kiya, shukriya. Aapne behtar banaya.", "Aap kya bana rahe ho? Comment karo."], "note": "CTA: invitation + gratitude (blog: 'You made it better. Here's to year two.')."},
]


def _text(s):
    parts = []
    for k in ("pill", "h1", "h2", "accent", "body", "caption"):
        v = s.get(k)
        if isinstance(v, list): parts += v
        elif v: parts.append(v)
    parts += [c[0] for c in s.get("cards", []) if isinstance(c[0], str)] + [x if isinstance(x, str) else (x["title"] if isinstance(x, dict) else x[0]) for x in s.get("items", [])]
    for c in s.get("cards", []):
        if len(c) > 1 and isinstance(c[1], list): parts += c[1]
    return parts


PACKAGE = {
    "id": "carousel-031", "kind": "carousel", "version": 2, "status": "review", "slug": SLUG,
    "title": "Mujhe aisa app nahi mila — toh maine khud banaya", "language": "Hinglish (Roman script)",
    "source": "Blog: 'A Year of TrackMyRupee: I Built It Because I Couldn't Find It' (omkarpathak.in, 15 Dec 2026) — the director's own post; screenshots are his.",
    "strategy": {
        "pillar": "E — Founder & brand storytelling (series: Building TrackMyRupee)",
        "audience": "Salaried 22–35, privacy-conscious people, indie-builder / startup-curious Indians",
        "objective": "Make people connect with the WHY (the gap: powerful-but-nosy vs private-but-basic), build trust through honesty, drive free-demo taps and a share to 'someone who'd want a private tracker'.",
        "format": "16-slide narrative carousel with 4 emotional peaks and a consistency centrepiece: hook → itch → tried → gap → day one → 'spending looked back' → rebrand → COMMIT HEATMAP → timeline → near-break → rules → magic → honest → CTA",
        "story_arc": "Want → obstacle → gap → build → emotional payoff → consistency proof → vulnerability → values → invitation",
        "consistency_data": "Real, from the public git history of origin/main (computed 15 Dec 2026): 1,693 commits in 354 days; commits in 52 of 52 weeks; 282 active days (80%); longest streak 29 days; longest break 3 days; every full month >= 81 commits. File: assets/commit_history.json.",
        "reel_pair": "Companion founder-story Reel (English, director's voice).",
    },
    "hooks": {"selected": 0, "options": ["Mujhe aisa app nahi mila. Toh maine khud banaya.", "Maine ye app isliye banaya. Mujhe mila hi nahi. (v2, dropped: unclear)", "Ek saal pehle ye app aisa dikhta tha.", "Salary 1 ko aati hai, 20 tak hisaab gayab.", "Maine spreadsheet 11 din chalayi. Phir?", "Koi finance app ek saath powerful aur private kyun nahi tha?"]},
    "slides": [{"n": i + 1, "kind": s["kind"], "headline": " ".join(s.get("h1") or s.get("h2") or [""]), "body": " · ".join(_text(s)), "visual": s["note"],
                "layout": f"type={s['kind']}; Rupee Minis style (see render/carousel_rupee.py)", "background": "#FBF9F5",
                "typography": "Plus Jakarta Sans ExtraBold headlines; Italic accents; Medium body"} for i, s in enumerate(SLIDES)],
    "publishing": {
        "caption_hook": "Mujhe aisa app nahi mila, toh maine khud bana liya. 🧵",
        "caption": "Mujhe aisa app nahi mila, toh maine khud bana liya. 🧵\n\nSalary 1 tareekh ko aati hai, 20 tak hisaab gayab. Ye panic nahi — ek khamosh sa dar hai: apne hi teen hafte explain nahi kar paana. Spreadsheet 11 din chali. Jo apps try kiye, unhe mere SMS aur bank login chahiye the. Powerful the toh nosy, private the toh fancy notepad. Dono ek saath nahi mila.\n\n27 Dec 2025: git init. Pehla version bhadda tha — par pehli baar meri spending ne mujhe wapas dekha.\n\nPhir ek saal:\n📈 1,693 commits\n📅 52 mein se 52 hafte\n🔥 282 din (80%), 29 din ka lagatar streak\n⏸ Sabse lamba break: sirf 3 din\n(Ye asli numbers hain — GitHub ki public history se.)\n\nEk hafte sab kuch toot sakta tha (backup ka naam: pre_ledger_cutover 😅). Phir bhi agle din wapas baitha. Teen rules ek saal mein nahi badle: SMS nahi, bank linking nahi, open source.\n\nSach batau? Banana aasaan tha. Logon tak pahunchna alag kaam hai — hum abhi shuruaat mein hain. Jinhone try kiya aur bataya kya galat tha, shukriya. Aapne ise behtar banaya. 🙏\n\n👉 Free demo try karo — link in bio, signup nahi.\n💬 Aap kya bana rahe ho? Comment mein batao.\n💾 Save karo agar aap bhi roz thoda-thoda kuch bana rahe ho.",
        "cta": "Free demo try karo — link in bio",
        "hashtags_core": ["#BuildInPublic", "#IndianStartups", "#FintechIndia", "#FounderStory", "#TrackMyRupee"],
        "hashtags_extended": ["#PersonalFinanceIndia", "#OpenSource"],
        "hashtag_note": "Use the 5 core tags + at most 2 extended.",
        "pinned_comment": "Aap kya bana rahe ho aajkal? Neeche batao — mujhe sunna hai. 👇",
        "story_text": ["Story 1: slide 1 with a poll — 'Kabhi koi app SMS permission ki wajah se uninstall kiya?' Haan / Nahi", "Story 2: 'Pehla version vs aaj' (slides 5 and 9)", "Story 3 (link sticker): 'Free demo — trackmyrupee.com/demo'"],
        "alt_text": "Founder-story carousel in Hinglish: why TrackMyRupee was built — the 1st-to-20th salary problem, the failed spreadsheet and apps, the gap between powerful and private tools, real screenshots from day one to today, and three rules.",
    },
    "asset_checklist": [{"item": "16 slide PNGs 1080×1350", "status": "done", "file": "slide_01.png … slide_16.png"}, {"item": "Carousel PDF", "status": "done", "file": "carousel.pdf"},
                        {"item": "Contact sheet", "status": "done", "file": "contact_sheet.png"}],
    "fact_check_flags": [], "learning_log": {"approved": False, "notes": []},
}
