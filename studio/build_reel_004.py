"""Build Reel 031 (founder story). Draft (no voice): python studio/build_reel_004.py
With the director's recording: put it through render/voice_prep.py into assets/vo/reel_004_user, then
    REEL4_VO=user python studio/build_reel_004.py"""
import json, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from core import exporter, store
from packages.reel_004 import PACKAGE, SLUG
from render import captions, timeline_004 as T


def main():
    store.init()
    out = exporter.OUT / SLUG; out.mkdir(parents=True, exist_ok=True)
    sfx_ = "user" if T.VOICE == "user" else "est"
    subprocess.check_call([sys.executable, str(ROOT / "render/cover_004.py"), str(out)])
    subprocess.check_call([sys.executable, str(ROOT / "render/sfx_004.py"), str(out / "sfx_bed.wav")])
    audio = out / "sfx_bed.wav"
    if sfx_ == "user":
        from render import lipsync, mix
        vo = T.VO_DIR
        used, warns = mix.mix(out / "sfx_bed.wav", vo, out / "audio_mix_user.wav", T.STARTS, T.ENDS, vo_only_wav=vo / "narration.wav")
        [print("WARN", w) for w in warns]
        (vo / "cues.json").write_text(json.dumps(lipsync.analyze(vo / "narration.wav", 60, 0.0, T.DUR)))
        audio = out / "audio_mix_user.wav"
    base = out / f"trackmyrupee_reel_031_silent_{sfx_}.mp4"
    subprocess.check_call([sys.executable, str(ROOT / "render/reel_004.py"), str(base)])
    draft = out / f"trackmyrupee_reel_031_draft_vo_{sfx_}.mp4"
    captions.compose(base, audio, [{**s} for s in PACKAGE["scenes"]], "en", draft, out / "_caption_pngs", T.STARTS, T.ENDS, T.DUR, prefix="r31")
    subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", str(base), "-i", str(audio), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-shortest",
                           "-movflags", "+faststart", str(out / f"trackmyrupee_reel_031_clean_nocaptions_vo_{sfx_}.mp4")])
    exporter.write_folder(store.package("reel-031"))
    (out / "recording-script.md").write_text(RECORDING)
    print("built", out)


RECORDING = """# Reel 031 — recording script (your voice)
Your own story, so just tell it. One continuous take with a natural pause between lines is fine (I split at the pauses).

| # | Line | Delivery |
|---|---|---|
| 1 | "A year ago, my app looked like this. Today, like this." | Light, a little self-deprecating. Tiny beat before "Today". |
| 2 | "I get paid on the 1st. By the 20th, I can't say where it went. A spreadsheet lasted eleven days. The apps wanted my SMS." | Honest, wry. Slow slightly on "By the 20th". Dry on "eleven days". |
| 3 | "Powerful apps wanted my bank login. Private ones were fancy notepads. Nothing was both." | Steady. Land "Nothing was both." slowly, then stop. |
| 4 | "So I opened my editor. Day one was ugly. But it was mine. Nobody was reading my SMS." | Warm. A beat between "ugly." and "But it was mine." |
| 5 | "Three rules: no SMS, no bank linking, open source. And you just type: swiggy 320. Done." | Confident, quick. Say SMS as S-M-S. Smile on "Done." |
| 6 | "A year later, the rules haven't changed. Try the free demo — link in bio." | Proud, light. |

Tips: quiet room, phone voice memo ~15–20 cm from your mouth, no fan/AC/music, ~1 s of silence before and after, 2 takes is plenty. Any format (m4a/wav/mp3).
"""

if __name__ == "__main__":
    main()
