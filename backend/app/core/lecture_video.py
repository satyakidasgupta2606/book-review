"""
BookReview API — app/core/lecture_video.py
───────────────────────────────────────────
🎬 A downloadable lecture video (MP4): the lecture's board written in chalk, item by item, in
time with the teacher's voice — a chalkboard lecture to share with students who missed class or
to upload to YouTube. No AI calls: it uses the recorded teacher voice and the 🧑‍🏫 board.

How it is drawn
  · a title card until the first board item;
  · each item is written left to right, line by line, with a piece of chalk at the pen point,
    over LECTURE_VIDEO_WRITE_* seconds (shorter if the next item comes sooner);
  · items fill the board top-down; when the next one doesn't fit, the board is wiped;
  · formulas are drawn with matplotlib's mathtext (most LaTeX; anything it can't read is
    written as plain text); 📺 videos become a "watch on YouTube" card with the short link.

Only the frames that change are drawn (about LECTURE_VIDEO_FPS a second while writing); a
still board is one frame held until the next item. ffmpeg (the imageio-ffmpeg package brings
its own copy) joins them with the voice into H.264 + AAC.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import (LECTURE_VIDEO_CRF, LECTURE_VIDEO_FPS, LECTURE_VIDEO_HEIGHT, LECTURE_VIDEO_WIDTH,
                        LECTURE_VIDEO_WRITE_MAX_SECONDS, LECTURE_VIDEO_WRITE_MIN_SECONDS,
                        LECTURE_VIDEO_WRITE_SECONDS_PER_CHAR)

logger = logging.getLogger(__name__)

W, H = LECTURE_VIDEO_WIDTH, LECTURE_VIDEO_HEIGHT
S = W / 1280                                     # sizes below are for 1280×720, scaled
FRAME = int(22 * S)                              # wooden frame
LEFT, TOP, RIGHT, BOTTOM = int(80 * S), int(64 * S), W - int(80 * S), H - int(70 * S)
GAP = int(30 * S)                                # space between items
CHALK = (244, 241, 232, 255)
CHALK_HEX = "#F4F1E8"


class VideoError(Exception):
    pass


# ── fonts ──────────────────────────────────────────────────────────────────

def _font(bold: bool, size: int) -> ImageFont.FreeTypeFont:
    """DejaVu Sans, which matplotlib ships with (so no extra font files are needed)."""
    import matplotlib
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    path = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", name)
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


# ── one board item → chalk "ink" (transparent image) + its lines in writing order ──

class Ink:
    def __init__(self, img: Image.Image, rows: list[tuple[int, int, int, int]]):
        self.img = img            # RGBA, chalk on transparent
        self.rows = rows          # (x0, y0, x1, y1) of each written line, in writing order
        self.length = sum(max(1, r[2] - r[0]) for r in rows) or 1


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _text_block(parts: list[tuple[str, object, bool]], width: int) -> Ink:
    """parts = [(text, font, underline)], each wrapped to `width`; bullets get a hanging indent."""
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    placed, y = [], 0
    for text, font, underline in parts:
        indent = 0
        if text.startswith("• "):
            indent = int(probe.textlength("• ", font=font))
        lines = _wrap(probe, text[2:] if indent else text, font, width - indent)
        asc, desc = font.getmetrics()
        lh = int((asc + desc) * 1.18)
        for k, ln in enumerate(lines):
            prefix = "• " if indent and k == 0 else ""
            x = 0 if prefix or not indent else indent
            placed.append((x, y, prefix + ln, font, underline, lh))
            y += lh
        y += int(8 * S)
    img = Image.new("RGBA", (width, max(1, y)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    rows = []
    for x, yy, ln, font, underline, lh in placed:
        d.text((x, yy), ln, font=font, fill=CHALK)
        x1 = x + int(d.textlength(ln, font=font))
        if underline:
            d.line((x, yy + lh - int(6 * S), x1, yy + lh - int(6 * S)), fill=CHALK, width=max(2, int(3 * S)))
        rows.append((x, yy, x1, yy + lh))
    return Ink(img, rows)


_LATEX_FIXES = [(r"\\dfrac|\\tfrac", r"\\frac"), (r"\\text\s*\{", r"\\mathrm{"), (r"\\operatorname\s*\{", r"\\mathrm{"),
                (r"\\displaystyle", ""), (r"\\(big|Big|bigg|Bigg)[lr]?", ""), (r"\\!", "")]


def _formula_image(latex: str, size: int) -> Image.Image | None:
    """A formula drawn by matplotlib mathtext, in chalk; None if it can't be read."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    src = latex.strip().strip("$")
    for pat, rep in _LATEX_FIXES:
        src = re.sub(pat, rep, src)
    buf = io.BytesIO()
    try:
        fig = Figure(figsize=(0.01, 0.01), dpi=100)
        FigureCanvasAgg(fig)
        fig.text(0, 0, f"${src}$", fontsize=size, color=CHALK_HEX)
        fig.savefig(buf, dpi=100, format="png", transparent=True, bbox_inches="tight", pad_inches=0.06)
    except Exception:
        return None
    img = Image.open(buf).convert("RGBA")
    return img


def _ink_for(c: dict, width: int) -> Ink:
    title_font = _font(True, int(38 * S))
    body_font = _font(False, int(29 * S))
    if c["kind"] == "formula":
        head = _text_block([(c["title"], _font(True, int(31 * S)), False)], width) if c.get("title") else None
        f = _formula_image(c.get("latex", ""), int(34 * S))
        if f is None:
            f = _text_block([(c.get("latex", ""), _font(False, int(27 * S)), False)], width).img
        if f.width > width:
            f = f.resize((width, max(1, int(f.height * width / f.width))), Image.LANCZOS)
        hh = head.img.height + int(10 * S) if head else 0
        img = Image.new("RGBA", (width, hh + f.height), (0, 0, 0, 0))
        rows = []
        if head:
            img.alpha_composite(head.img, (0, 0))
            rows += head.rows
        fx = int(30 * S)
        fx = min(fx, max(0, width - f.width))
        img.alpha_composite(f, (fx, hh))
        rows.append((fx, hh, fx + f.width, hh + f.height))
        if c.get("note"):                              # a derivation line's note, beside it
            nf = _font(False, int(22 * S))
            nx = fx + f.width + int(28 * S)
            d = ImageDraw.Draw(img)
            note = f"← {c['note']}"
            if nx + d.textlength(note, font=nf) <= width:
                ny = hh + (f.height - nf.size) // 2
                d.text((nx, ny), note, font=nf, fill=(244, 241, 232, 200))
                rows.append((nx, ny, nx + int(d.textlength(note, font=nf)), ny + nf.size + 4))
        return Ink(img, rows)
    if c["kind"] == "video":
        link = f"youtu.be/{c.get('video_id', '')}"
        return _text_block([("▶ Watch on YouTube", _font(True, int(30 * S)), False),
                            (c.get("title", ""), body_font, False), (link, _font(False, int(26 * S)), True)], width)
    parts = [(c["title"], title_font, True)] if c.get("title") else []
    parts += [(f"• {p}", body_font, False) for p in c.get("points", [])]
    return _text_block(parts or [(" ", body_font, False)], width)


def _partial(ink: Ink, progress: float) -> tuple[Image.Image, tuple[int, int] | None]:
    """The ink written so far (left to right, line by line) and where the chalk is."""
    if progress >= 1:
        return ink.img, None
    target = progress * ink.length
    out = Image.new("RGBA", ink.img.size, (0, 0, 0, 0))
    for x0, y0, x1, y1 in ink.rows:
        w = max(1, x1 - x0)
        if target >= w:
            out.alpha_composite(ink.img.crop((x0, y0, x1, y1)), (x0, y0))
            target -= w
            continue
        xe = x0 + int(target)
        if xe > x0:
            out.alpha_composite(ink.img.crop((x0, y0, xe, y1)), (x0, y0))
        return out, (xe, (y0 + y1) // 2)
    return out, None


# ── the board ──────────────────────────────────────────────────────────────

def _background(footer: str) -> Image.Image:
    import random
    bg = Image.new("RGBA", (W, H), (28, 59, 46, 255))
    d = ImageDraw.Draw(bg)
    cx, cy = W * 0.35, H * 0.35
    for r in range(int(W * 0.9), 0, -int(12 * S) or -1):    # soft light in the upper left
        k = r / (W * 0.9)
        col = (int(46 - 18 * k), int(90 - 31 * k), int(70 - 24 * k), 255)
        d.ellipse((cx - r, cy - r * 0.7, cx + r, cy + r * 0.7), fill=col)
    rnd = random.Random(7)                                    # chalk dust
    for _ in range(int(2500 * S * S)):
        x, y = rnd.randrange(W), rnd.randrange(H)
        a = rnd.randrange(6, 22)
        d.point((x, y), fill=(255, 255, 255, a))
    bg = bg.filter(ImageFilter.GaussianBlur(0.6))
    d = ImageDraw.Draw(bg)
    d.rectangle((0, 0, W - 1, H - 1), outline=(107, 74, 43, 255), width=FRAME)
    d.rectangle((FRAME, FRAME, W - FRAME - 1, H - FRAME - 1), outline=(78, 52, 29, 255), width=max(2, int(3 * S)))
    if footer:
        d.text((FRAME + int(18 * S), H - FRAME - int(34 * S)), footer, font=_font(False, int(18 * S)),
               fill=(244, 241, 232, 110))
    return bg


def _chalk(img: Image.Image, at: tuple[int, int]) -> None:
    x, y = at
    piece = Image.new("RGBA", (int(12 * S), int(40 * S)), (0, 0, 0, 0))
    ImageDraw.Draw(piece).rounded_rectangle((0, 0, piece.width - 1, piece.height - 1), radius=int(3 * S),
                                            fill=(250, 248, 240, 255))
    piece = piece.rotate(-28, expand=True, resample=Image.BICUBIC)
    img.alpha_composite(piece, (max(0, x - int(4 * S)), max(0, y - piece.height + int(8 * S))))


def write_seconds(c: dict) -> float:
    n = (len(c.get("latex", "")) * 0.6 if c.get("kind") == "formula" else 0) + len(c.get("title", "")) \
        + len(" ".join(c.get("points", [])))
    return min(LECTURE_VIDEO_WRITE_MAX_SECONDS, max(LECTURE_VIDEO_WRITE_MIN_SECONDS, n * LECTURE_VIDEO_WRITE_SECONDS_PER_CHAR))


def render(cues: list[dict], audio_mp3: bytes, audio_seconds: float, title: str, book: str,
           out_path: str, progress=None) -> dict:
    """Writes the MP4 to out_path. cues: the board's timed items [{kind, title, points|latex, t}]."""
    import imageio_ffmpeg
    if not audio_mp3:
        raise VideoError("Record the 🎙️ Teacher voice first — the video uses it.")
    flat = []
    for c in cues:          # a derivation is written line by line: one board entry per line
        if c.get("kind") == "derivation":
            for n, st in enumerate(c.get("steps") or []):
                flat.append({"kind": "formula", "title": c.get("title", "") if n == 0 else "",
                             "latex": st.get("latex", ""), "note": st.get("note", ""),
                             "t": st.get("t", c.get("t")), "_step": n > 0})
        else:
            flat.append(c)
    cues = sorted([c for c in flat if c.get("kind") in ("summary", "formula", "note", "video")],
                  key=lambda c: float(c.get("t") or 0))
    if not cues:
        raise VideoError("This lecture's board is empty — write the 🧑‍🏫 Board first.")
    end = max(float(audio_seconds or 0), float(cues[-1].get("t") or 0) + 2)
    width = RIGHT - LEFT
    footer = f"{book} · {title}" if book else title
    bg = _background(footer[:140])
    tmp = tempfile.mkdtemp(prefix="lecture_video_")
    frames: list[tuple[str, float]] = []

    def emit(img: Image.Image, seconds: float) -> None:
        if seconds <= 0:
            return
        path = os.path.join(tmp, f"f{len(frames):06d}.png")
        img.convert("RGB").save(path, compress_level=1)
        frames.append((path, seconds))

    try:
        # Title card until the first item.
        card = bg.copy()
        d = ImageDraw.Draw(card)
        y = int(H * 0.36)
        for text, font in ((title, _font(True, int(46 * S))), (book, _font(False, int(28 * S)))):
            for ln in _wrap(d, text or "", font, width):
                d.text(((W - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill=CHALK)
                y += int(font.size * 1.3)
        first = float(cues[0].get("t") or 0)
        emit(card, max(first, 1.0 / LECTURE_VIDEO_FPS))

        page = bg.copy()
        y = TOP
        total = len(cues)
        for i, c in enumerate(cues):
            ink = _ink_for(c, width)
            if ink.img.height > BOTTOM - TOP:                 # taller than the board: shrink it
                k = (BOTTOM - TOP) / ink.img.height
                ink = Ink(ink.img.resize((max(1, int(ink.img.width * k)), BOTTOM - TOP), Image.LANCZOS),
                          [(int(a * k), int(b * k), int(e * k), int(f * k)) for a, b, e, f in ink.rows])
            if y + ink.img.height > BOTTOM and y > TOP:       # full: wipe the board
                page, y = bg.copy(), TOP
            start = max(first, float(c.get("t") or 0))
            nxt = float(cues[i + 1].get("t") or 0) if i + 1 < total else end
            span = max(1.0 / LECTURE_VIDEO_FPS, nxt - start)
            wsec = min(write_seconds(c), max(0.5, span - 0.2))
            n = max(1, round(wsec * LECTURE_VIDEO_FPS))
            for k in range(n):
                part, pen = _partial(ink, (k + 1) / n)
                frame = page.copy()
                frame.alpha_composite(part, (LEFT, y))
                if pen and k < n - 1:
                    _chalk(frame, (LEFT + pen[0], y + pen[1]))
                emit(frame, wsec / n)
            page.alpha_composite(ink.img, (LEFT, y))
            emit(page, span - wsec)                           # the finished board until the next item
            follows = i + 1 < total and cues[i + 1].get("_step")
            y += ink.img.height + (GAP // 3 if follows else GAP)     # a derivation's lines sit close
            if progress:
                progress(i + 1, total, "Drawing the board")
        # Hold the last board to the end of the voice.

        if progress:
            progress(total, total, "Joining the pictures and the voice")
        listing = os.path.join(tmp, "frames.txt")
        with open(listing, "w", encoding="utf-8") as fh:
            for path, secs in frames:
                fh.write(f"file '{os.path.basename(path)}'\nduration {secs:.3f}\n")
            fh.write(f"file '{os.path.basename(frames[-1][0])}'\n")   # ffmpeg needs the last one twice
        audio = os.path.join(tmp, "voice.mp3")
        with open(audio, "wb") as fh:
            fh.write(audio_mp3)
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", listing, "-i", audio,
               "-map", "0:v", "-map", "1:a", "-vf", f"fps={LECTURE_VIDEO_FPS},format=yuv420p",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", str(LECTURE_VIDEO_CRF), "-tune", "stillimage",
               "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-shortest", out_path]
        run = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True)
        if run.returncode != 0:
            raise VideoError(f"ffmpeg couldn't make the video: {run.stderr.strip()[-300:]}")
        return {"frames": len(frames), "seconds": round(end if not audio_seconds else audio_seconds, 1),
                "bytes": os.path.getsize(out_path), "made_at": datetime.now(timezone.utc).isoformat()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
