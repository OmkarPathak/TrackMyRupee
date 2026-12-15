"""Reel 031 — "I built it because I couldn't find it" (founder story from the blog 'A Year of
TrackMyRupee', 15 Dec 2026). English, first person (director's own voice). Real blog screenshots +
real app capture. Series: Building TrackMyRupee."""

SLUG = "trackmyrupee_reel_031_a_year_of_trackmyrupee"

_VO = [
    "A year ago, my app looked like this. Today, like this.",
    "I get paid on the 1st. By the 20th, I can't say where it went. A spreadsheet lasted eleven days. The apps wanted my SMS.",
    "Powerful apps wanted my bank login. Private ones were fancy notepads. Nothing was both.",
    "So I opened my editor. Day one was ugly. But it was mine. Nobody was reading my SMS.",
    "Three rules: no SMS, no bank linking, open source. And you just type: swiggy 320. Done.",
    "A year later, the rules haven't changed. Try the free demo — link in bio.",
]
_COMMON = {"camera": "Locked-off. No screen-shake.", "background": "Warm off-white paper (#FAF8F6), flat.", "lighting": "Flat graphic; soft card shadows only.", "transition": "Crisp fade-through"}

PACKAGE = {
    "id": "reel-031", "version": 1, "status": "review", "slug": SLUG,
    "title": "I built it because I couldn't find it",
    "source": "Blog: 'A Year of TrackMyRupee: I Built It Because I Couldn't Find It' (omkarpathak.in, 15 Dec 2026) — the director's own post; screenshots are his.",
    "strategy": {
        "pillar": "E — Founder & brand storytelling (series: Building TrackMyRupee, episode 1)",
        "audience": "Salaried 22–35, privacy-conscious people, build-in-public / indie-builder followers",
        "objective": "Instant connection through the WHY: the 1st-to-20th problem, the failed attempts, and the gap ('nothing was both'). Drive free-demo taps; earn trust with proof (real screenshots, three rules).",
        "duration": "≈41s (first-person story; payoff-first hook, answer to 'why' by ~25s)",
        "format": "Calm-paper story Reel, director's own voice (to be recorded), mascot narrating (mouth follows the recording), real screenshots from the blog (before → after), real app capture",
        "story_arc": "Then/now hook → itch → failed attempts → the gap → build (ugly day one, rebrand) → rules + magic moment → invitation",
        "pairs_with": "Carousel 031 (Hinglish) — same story, deeper, with all the screenshots.",
        "claims_source": "Every claim is from the blog or the verified feature list: 11-day spreadsheet; apps wanted SMS / bank login; no SMS, no bank linking, open source; 'swiggy' quick-add (real capture).",
    },
    "hooks": {"selected": 0, "options": [
        "A year ago, my app looked like this. Today, like this.",
        "I built an app because I couldn't find one. This is the ugly first version.",
        "I paid for none of the apps I tried. Here's why I built my own.",
        "By the 20th, I couldn't say where my salary went. So I built this.",
        "Powerful or private. Pick one. That's why I built TrackMyRupee.",
    ], "on_screen_used": "Day-one screenshot, then today's (before → after, real screenshots from the blog)",
        "note": "Visual hook with an open loop: why did he build it, and why does the first version look like that?"},
    "scenes": [
        {**_COMMON, "n": 1, "t": "0–4", "name": "Hook: then vs now",
         "visual": "Frame 0: the ugly day-one dashboard (real screenshot, 28 Dec 2025) labelled DEC 2025. On 'Today' the current app (real screenshot, 15 Dec 2026) slides in below, labelled DEC 2026. Headline: 'This was my app.' / 'This is it now.' Mascot narrates.",
         "movement": "Cards slide up 0.4s ease-out; labels pop.", "on_screen": "This was my app. · This is it now. · DEC 2025 · DEC 2026", "vo_en": _VO[0], "sfx": "Ding, whoosh on the second card"},
        {**_COMMON, "n": 2, "t": "4–13", "name": "The itch + what I tried",
         "visual": "'Paid on the 1st. / Lost by the 20th.' A money bar drains from full to almost empty between '1st' and '20th'. Then 'I tried.' with two cards, each struck by a coral ✗: Spreadsheet — 11 days; Apps — wanted my SMS.",
         "movement": "Bar drains 1.2s ease-in-out; cards rise 0.4s.", "on_screen": "Paid on the 1st. Lost by the 20th. · Spreadsheet: 11 days ✗ · Apps: wanted my SMS ✗", "vo_en": _VO[1], "sfx": "Soft thud on the 20th; pops on cards"},
        {**_COMMON, "n": 3, "t": "13–19", "name": "The gap",
         "visual": "'Two kinds of apps.' Card 'Powerful, but nosy' (SMS, email, bank login). Card 'Private, but basic' (by hand, fancy notepad). Big coral 'Nothing was both.'",
         "movement": "Cards rise 0.4s staggered to the voice; the closing line pops.", "on_screen": "Powerful, but nosy · Private, but basic · Nothing was both.", "vo_en": _VO[2], "sfx": "Pop per card; low thud on 'both'"},
        {**_COMMON, "n": 4, "t": "19–26", "name": "I built it",
         "visual": "'So I built it.' Real screenshot: Day one — FinanceTracker (28 Dec 2025). Then the rebrand screenshot (2 Jan 2026, TrackMyRupee). Lines: 'Ugly. But mine.' and 'Nobody reading my SMS.'",
         "movement": "Screenshot cards cross-fade sequentially (no overlap).", "on_screen": "So I built it. · 28 DEC 2025 · 2 JAN 2026 · Ugly. But mine.", "vo_en": _VO[3], "sfx": "Whoosh, pops"},
        {**_COMMON, "n": 5, "t": "26–35", "name": "Three rules + the magic moment",
         "visual": "'Three rules.' Cards: No SMS · No bank linking · Open source. Then 'Just type it.' with the REAL quick-add capture (demo account): 'swiggy 320' typed, form filled. 'Done.'",
         "movement": "Rule cards rise at the beat of each rule; typing 110ms per character.", "on_screen": "No SMS · No bank linking · Open source · Just type it. · DEMO ACCOUNT · REAL APP", "vo_en": _VO[4], "sfx": "Ticks, key clicks, confirm ding"},
        {**_COMMON, "n": 6, "t": "35–40", "name": "CTA",
         "visual": "Mascot centre (happy), logo + wordmark, coral 'Built because I couldn't find it.', teal 'Try the free demo', trackmyrupee.com/demo, 'No bank login · No SMS access'.",
         "movement": "Staggered fade-up.", "on_screen": "Built because I couldn't find it. · Try the free demo · trackmyrupee.com/demo", "vo_en": _VO[5], "sfx": "Whoosh + chime"},
    ],
    "voiceover": {"direction": "First person, honest, a little wry — you telling a friend. Don't rush 'Day one was ugly. But it was mine.' (a beat between the two). Land 'Nothing was both.' slowly.",
                  "en": "\n\n".join(_VO), "hinglish": "(Reel is English; the carousel is Hinglish.)", "hindi": "(not requested)",
                  "tts_status": "To be recorded by the director (recording-script.md). Draft shows script captions only."},
    "mascot": {"role": "Narrator top-right (~190px), approved Line mouth, driven by the recording once available; wide-eyed on 'By the 20th'; happy on the CTA."},
    "music": {"direction": "Calm, minimal, warm — a gentle piano/pluck bed, very low under the voice; add licensed audio in Instagram at ~10–20%.", "structure": "Pad → light pulse during the build → resolve on the CTA chime.", "licensing": "Licensed/royalty-free or Instagram business library only."},
    "editing": {"tool": "Ready-made export", "canvas": "9:16, 1080×1920, 60 fps", "timeline": ["Video baked with motion; voice per scene; captions burned in (clean export also provided)."],
                "text_placement": "Headlines left x=72; mascot top-right; captions y≈1370–1500; nothing important below y=1640.", "zoom_movement": "None.", "transitions": "Crisp fade-through.", "export": "1080×1920 · 60 fps · H.264 · AAC 192 kbps"},
    "cover": {"title": "I built it because I couldn't find it", "design": "Paper background; day-one vs today screenshots stacked; headline 'I couldn't find it. So I built it.'; mascot; logo.", "prompt": "render/cover_004.py"},
    "publishing": {
        "caption_hook": "A year ago my app looked like this. 😅 Today it looks like that.",
        "caption": "A year ago my app looked like this. 😅 Today it looks like that.\n\nI built TrackMyRupee because I couldn't find it. I get paid on the 1st and by the 20th I can't say where it went. A spreadsheet lasted 11 days. The apps I tried wanted my SMS and my bank login. The powerful ones were nosy; the private ones were fancy notepads. Nothing was both.\n\nSo I opened my editor. Day one was ugly — but it was mine. Three rules haven't changed in a year: no SMS, no bank linking, open source. And you just type: \"swiggy 320\".\n\n👉 Try the free demo — link in bio. No signup.\n💬 What are you building? Tell me below.\n💾 Save this if you're building something in public too.\n\n(All screenshots are real. The carousel has the full story.)",
        "cta": "Try the free demo — link in bio",
        "hashtags_core": ["#BuildInPublic", "#IndianStartups", "#FintechIndia", "#FounderStory", "#TrackMyRupee"],
        "hashtags_extended": ["#PersonalFinanceIndia", "#OpenSource"],
        "hashtag_note": "Use the 5 core tags + at most 2 extended.",
        "pinned_comment": "What's the one thing you couldn't find, so you built it yourself? 👇",
        "story_text": ["Story 1 (poll): 'Ever uninstalled an app over SMS permission?' — Yes / No", "Story 2: 'Then vs now' (the two screenshots)", "Story 3 (link sticker → trackmyrupee.com/demo): 'Free demo — no signup'"],
        "alt_text": "Founder story Reel: the first ugly version of TrackMyRupee next to today's app, the 1st-to-20th salary problem, a spreadsheet and apps that wanted SMS, three rules, and a one-line expense entry.",
    },
    "image_prompts": [], "video_prompts": [],
    "character": {"name": "Rupee Minis (narrator)", "note": "Approved mascot; the director is the voice (no on-screen person).", "bible": "assets/mascot/*.svg", "consistency_rules": []},
    "asset_checklist": [{"item": "Draft video (captions, SFX; voice pending)", "status": "done", "file": "trackmyrupee_reel_031_draft_vo_est.mp4"},
                        {"item": "Recording script", "status": "done", "file": "recording-script.md"}, {"item": "Director's voice recording", "status": "pending", "file": "—"},
                        {"item": "Blog screenshots (real)", "status": "done", "file": "assets/blog_a_year/*.png"}, {"item": "Licensed music", "status": "pending", "file": "—"}],
    "fact_check_flags": [], "learning_log": {"approved": False, "notes": []},
}
