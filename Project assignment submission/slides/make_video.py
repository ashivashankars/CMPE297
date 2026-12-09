"""Build the presentation video from the deck.

Outputs (in video/):
  AgentShield_presentation_captioned_silent.mp4   slides + burnt-in captions, no audio (record your own voice over it)
  AgentShield_presentation_narrated.mp4           same video + synthetic narration (Kokoro TTS, local)
  AgentShield_presentation_captions.srt            caption track (upload to YouTube as subtitles)
  narration_script.md                               the full script, slide by slide

Usage: python slides/make_video.py [--tts-model DIR]
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "video"
WORK = Path("/tmp/agentshield_video")
W, H = 1920, 1080
SW, SH = 1600, 900          # slide area
CAP_Y = 900                 # caption band 900..1080
FPS = 30
SR = 24000
GAP = 0.35                  # pause after each caption chunk (s)
SLIDE_GAP = 0.8             # extra pause at the end of each slide (s)


def notes_per_slide(pptx):
    prs = Presentation(pptx)
    return [s.notes_slide.notes_text_frame.text.strip() if s.has_notes_slide else "" for s in prs.slides]


def chunks(text, max_chars=95):
    """Split narration into caption chunks: sentence-aware, at most ~2 lines."""
    sents = re.split(r"(?<=[.!?])\s+", text)
    out = []
    for s in sents:
        words, cur = s.split(), ""
        for w in words:
            if len(cur) + len(w) + 1 > max_chars:
                # prefer breaking after a comma if the chunk is long enough
                m = cur.rfind(", ")
                if m > 40:
                    out.append(cur[:m + 1].strip()); cur = cur[m + 2:]
                else:
                    out.append(cur.strip()); cur = ""
            cur += (" " if cur else "") + w
        if cur.strip():
            out.append(cur.strip())
    return out


def render_slides(pdf):
    d = WORK / "slides"
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["pdftoppm", "-png", "-scale-to-x", str(SW), "-scale-to-y", str(SH), str(pdf), str(d / "s")], check=True)
    return sorted(d.glob("s-*.png"))


FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 38)


def wrap(draw, text, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=FONT) <= width:
            cur = t
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    return lines


def frame(slide_png, caption):
    im = Image.new("RGB", (W, H), (11, 31, 51))
    sl = Image.open(slide_png).convert("RGB")
    im.paste(sl, ((W - SW) // 2, 0))
    d = ImageDraw.Draw(im)
    if caption:
        lines = wrap(d, caption, W - 260)[:3]
        lh = 48
        y0 = CAP_Y + (H - CAP_Y - lh * len(lines)) // 2
        for i, l in enumerate(lines):
            tw = d.textlength(l, font=FONT)
            d.text(((W - tw) / 2, y0 + i * lh), l, font=FONT, fill=(255, 255, 255))
    return im


def tts_all(texts, model_dir):
    from kokoro_onnx import Kokoro
    k = Kokoro(str(Path(model_dir) / "kokoro-v1.0.onnx"), str(Path(model_dir) / "voices-v1.0.bin"))
    out = []
    for i, t in enumerate(texts):
        spoken = t.replace("SSN", "S S N").replace("ASR", "A S R").replace("CRISP-DM", "crisp D M").replace("TF-IDF", "T F I D F") \
                  .replace("MCP", "M C P").replace("PII", "P I I").replace("UA ", "U A ").replace("BCC", "B C C").replace("LLM", "L L M") \
                  .replace("TLD", "T L D").replace("ML ", "M L ").replace("DLP", "D L P").replace("qwen2.5", "Qwen 2.5")
        a, sr = k.create(spoken, voice="af_heart", speed=1.05, lang="en-us")
        assert sr == SR
        out.append(a.astype(np.float32))
        if i % 20 == 0:
            print(f"  tts {i}/{len(texts)}", flush=True)
    return out


def srt_time(t):
    h, m = int(t // 3600), int(t % 3600 // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{int(s):02d},{int(round((s - int(s)) * 1000)):03d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tts-model", default="/home/claude/tts")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    pptx = ROOT / "slides" / "AgentShield_presentation.pptx"
    pdf = ROOT / "slides" / "AgentShield_presentation.pdf"
    notes = notes_per_slide(pptx)
    slides = render_slides(pdf)
    assert len(slides) == len(notes), (len(slides), len(notes))

    plan = [(si, c) for si, n in enumerate(notes) for c in chunks(n)]
    print(f"{len(slides)} slides, {len(plan)} caption chunks, {sum(len(n.split()) for n in notes)} words")
    audio = tts_all([c for _, c in plan], args.tts_model)

    # timings
    timeline, t = [], 0.0
    for k, ((si, c), a) in enumerate(zip(plan, audio)):
        dur = len(a) / SR + GAP
        last_of_slide = k == len(plan) - 1 or plan[k + 1][0] != si
        if last_of_slide:
            dur += SLIDE_GAP
        timeline.append({"slide": si, "text": c, "start": t, "dur": dur, "speech": len(a) / SR})
        t += dur
    json.dump(timeline, open(WORK / "timeline.json", "w"), indent=1)

    # audio track
    track = np.concatenate([np.concatenate([a, np.zeros(int(round((e["dur"] - e["speech"]) * SR)), np.float32)])
                            for a, e in zip(audio, timeline)])
    sf.write(WORK / "narration.wav", track, SR)

    # captions -> srt
    with open(OUT / "AgentShield_presentation_captions.srt", "w") as f:
        for i, e in enumerate(timeline, 1):
            f.write(f"{i}\n{srt_time(e['start'])} --> {srt_time(e['start'] + e['speech'] + 0.2)}\n{e['text']}\n\n")

    # one encoded file per slide (concat demuxer of caption frames), then join with -c copy
    seg_files = []
    for si, png in enumerate(slides):
        items = [e for e in timeline if e["slide"] == si]
        lst = WORK / f"slide{si:02d}.txt"
        with open(lst, "w") as f:
            for j, e in enumerate(items):
                fp = WORK / f"f_{si:02d}_{j:03d}.png"
                frame(png, e["text"]).save(fp)
                f.write(f"file '{fp}'\nduration {e['dur']:.3f}\n")
            f.write(f"file '{fp}'\n")  # concat demuxer quirk: repeat last
        tmp = WORK / f"seg{si:02d}.tmp.mp4"
        dst = WORK / f"seg{si:02d}.mp4"
        total = sum(e["dur"] for e in items)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-vf", f"fps={FPS},format=yuv420p", "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "20", "-pix_fmt", "yuv420p", str(tmp)], check=True)
        tmp.rename(dst)
        seg_files.append(dst)
        print(f"  slide {si + 1}: {total:.1f}s")
    with open(WORK / "segs.txt", "w") as f:
        f.writelines(f"file '{p}'\n" for p in seg_files)
    silent = OUT / "AgentShield_presentation_captioned_silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(WORK / "segs.txt"),
                    "-c", "copy", "-movflags", "+faststart", str(silent)], check=True)
    narrated = OUT / "AgentShield_presentation_narrated.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(WORK / "narration.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
                    "-movflags", "+faststart", str(narrated)], check=True)

    # script
    with open(OUT / "narration_script.md", "w") as f:
        f.write("# AgentShield — presentation narration script\n\nRead along with the silent captioned video; timings match the captions.\n\n")
        for si, n in enumerate(notes):
            st = min(e["start"] for e in timeline if e["slide"] == si)
            f.write(f"## Slide {si + 1}  ({int(st // 60)}:{int(st % 60):02d})\n\n{n}\n\n")
    print(f"total {t / 60:.1f} min -> {silent.name}, {narrated.name}")


if __name__ == "__main__":
    sys.exit(main())
