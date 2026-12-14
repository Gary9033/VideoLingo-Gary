"""Render a still frame with the burned-in subtitle style, for the sidebar preview.

The frame goes through the same ffmpeg/libass filter as the final video
(`build_subtitle_filter`), so font fallback, outline and scaling match exactly.
"""

from __future__ import annotations

import glob
import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from core._7_sub_into_vid import build_subtitle_filter

PREVIEW_DIR = Path("runtime/subtitle_preview")
CANVAS_SIZE = (1920, 1080)
FALLBACK_SOURCE = "字幕のプレビューです"
FALLBACK_TRANSLATION = "這是翻譯字幕的預覽"
FONT_DIRS = [
    r"C:\Windows\Fonts",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Windows\Fonts"),
    "/usr/share/fonts",
    "/Library/Fonts",
    os.path.expanduser("~/Library/Fonts"),
]


@dataclass(frozen=True)
class PreviewLine:
    at: float  # seconds into the video, middle of the subtitle
    source: str
    translation: str


# ---------------------------------------------------------------- fonts

@lru_cache(maxsize=1)
def font_catalog() -> dict[str, frozenset[int]]:
    """Installed font families and the code points each can draw."""
    from fontTools.ttLib import TTCollection, TTFont

    files = [
        path
        for folder in FONT_DIRS
        if os.path.isdir(folder)
        for path in glob.glob(os.path.join(folder, "**", "*"), recursive=True)
        if path.lower().endswith((".ttf", ".otf", ".ttc"))
    ]
    coverage: dict[str, set[int]] = {}
    for path in files:
        try:
            if path.lower().endswith(".ttc"):
                fonts = TTCollection(path, lazy=True).fonts
            else:
                fonts = [TTFont(path, lazy=True)]
        except Exception:
            continue
        for font in fonts:
            try:
                names = font["name"]
                family = names.getName(1, 3, 1, 0x409) or names.getName(1, 3, 1)
                cmap = font.getBestCmap() or {}
            except Exception:
                continue
            if family:
                coverage.setdefault(str(family), set()).update(cmap)
    return {family: frozenset(points) for family, points in coverage.items()}


def missing_chars(font_name: str, text: str) -> str:
    """Characters of text the font cannot draw ('' when it covers them all)."""
    points = font_catalog().get(font_name)
    wanted = {char for char in text if not char.isspace()}
    if points is None:
        return "".join(sorted(wanted))
    return "".join(sorted(char for char in wanted if ord(char) not in points))


def fonts_covering(text: str) -> list[str]:
    wanted = {ord(char) for char in text if not char.isspace()}
    return sorted(
        family
        for family, points in font_catalog().items()
        if wanted <= points and not family.startswith("@")
    )


# ---------------------------------------------------------------- lines

def _seconds(stamp: str) -> float:
    hours, minutes, rest = stamp.strip().split(":")
    seconds, millis = rest.split(",")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000


def _middle(timestamp: str) -> float:
    start, end = timestamp.split(" --> ")
    return (_seconds(start) + _seconds(end)) / 2


def preview_lines() -> list[PreviewLine]:
    """Real subtitle lines, longest translation first (the hardest to fit)."""
    from core.manual_subtitle import (
        SRC_SRT, TRANS_SRT, WHISPER_SRC_SRT, burn_style_texts, read_srt,
    )

    lines: list[PreviewLine] = []
    try:
        # Show the source line as it will be burned in (subtitle convention).
        if SRC_SRT.exists() and TRANS_SRT.exists():
            sources, translations = read_srt(SRC_SRT), read_srt(TRANS_SRT)
            styled = burn_style_texts([src.text for src in sources])
            for src, text, trans in zip(sources, styled, translations):
                lines.append(PreviewLine(_middle(src.timestamp), text, trans.text))
        elif WHISPER_SRC_SRT.exists():
            sources = read_srt(WHISPER_SRC_SRT)
            styled = burn_style_texts([src.text for src in sources])
            for src, text in zip(sources, styled):
                lines.append(PreviewLine(_middle(src.timestamp), text, FALLBACK_TRANSLATION))
    except Exception:
        lines = []
    lines = [line for line in lines if line.source.strip() or line.translation.strip()]
    if not lines:
        return [PreviewLine(0.0, FALLBACK_SOURCE, FALLBACK_TRANSLATION)]
    return sorted(lines, key=lambda line: len(line.translation), reverse=True)


# ---------------------------------------------------------------- render

def _current_video() -> str | None:
    try:
        from core._1_ytdlp import find_video_files

        return find_video_files()
    except Exception:
        return None


def _video_size(video: str) -> tuple[int, int]:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", video],
        capture_output=True, text=True, check=True,
    )
    width, height = probe.stdout.strip().splitlines()[0].split(",")[:2]
    return int(width), int(height)


def _write_srt(path: Path, text: str) -> None:
    path.write_text(f"1\n00:00:00,000 --> 00:01:00,000\n{text}\n", encoding="utf-8")


def render_preview(style: dict, line: PreviewLine) -> bytes:
    """A JPEG of one video frame with both subtitle tracks burned in."""
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    src_path = PREVIEW_DIR / "src.srt"
    trans_path = PREVIEW_DIR / "trans.srt"
    _write_srt(src_path, line.source)
    _write_srt(trans_path, line.translation)

    video = _current_video()
    if video:
        width, height = _video_size(video)
        source = ["-ss", f"{line.at:.3f}", "-i", video]
    else:
        width, height = CANVAS_SIZE
        source = ["-f", "lavfi", "-i", f"color=c=0x2B2F45:s={width}x{height}"]

    vf = build_subtitle_filter(
        src_path.as_posix(), trans_path.as_posix(), width, height, style
    )
    result = subprocess.run(
        ["ffmpeg", "-v", "error", *source, "-frames:v", "1", "-vf", vf,
         "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
        capture_output=True,
    )
    if result.returncode != 0 or not result.stdout:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(message or "ffmpeg produced no preview frame")
    return result.stdout
