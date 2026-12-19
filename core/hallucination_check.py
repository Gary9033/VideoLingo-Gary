"""Mark subtitle lines that Whisper probably made up. Marks only: never deletes.

Tuned on a 52-min Japanese street-live video (999 lines). What did and did not
separate made-up lines from real ones there:

- Repeated text ("笑笑笑笑…"), broken characters (U+FFFD) and lines over a
  near-silent vocal track were made up: strong signals.
- Punctuation-only lines ("。", "?") had normal speech under them: they were the
  tail of the previous line cut off by the old splitter, which now merges them
  back (manual_subtitle._flush_block). Not checked here.
- Alignment score 0 was mostly *singing*: wav2vec2 cannot align sung lyrics.
- "チャンネル登録お願いします" / "ありがとうございました" were really said at the
  end of the video.
  So both are weak signals: a line needs two of them to be marked.
- The missed-speech scan listens again to a closing phrase it hears before the
  last minute and drops it if it is gone (config.yaml: closing_phrases). One it
  heard twice stays in the SRT and is a strong signal here.
- Whisper's avg_logprob barely differed between good and bad lines: unused.

In the app, check_source_srt() runs after transcription and the missed-speech
scan, and the page lists what it marked. By hand:
    python -m core.hallucination_check output/whisper_src.srt \
        --cache output/log/whisper_result.json --vocal output/audio/vocal.mp3
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core.manual_subtitle import read_srt, srt_time

WHISPER_SRC_SRT = Path("output/whisper_src.srt")
# Written by the transcription step: segments with per-word alignment scores.
WHISPER_RESULT = Path("output/log/whisper_result.json")
VOCAL_AUDIO = Path("output/audio/vocal.mp3")
REPORT_JSON = Path("output/log/hallucination.json")
REVIEW_SRT = Path("output/log/hallucination.review.srt")

SAMPLE_RATE = 16000
QUIET_BELOW_MEDIAN_DB = 18  # vocal level this far under the video's median = no voice
MIN_LEVEL_WINDOW = 0.5  # seconds; very short lines are measured around their centre
LOW_ALIGN_SCORE = 0.1
TOO_FAST_CPS = 30  # characters per second nobody can say
TOO_SLOW_SECONDS = 6  # a line this long ...
TOO_SLOW_CHARS = 2  # ... with this few characters

# Lines Whisper is known to invent from YouTube training data. Real speech can
# say them too, so they only count together with another sign.
STOCK_PHRASES = {
    "ja": [r"ご視聴ありがとうございました", r"チャンネル登録", r"高評価", r"字幕", r"おやすみなさい"],
    "zh": [r"字幕由.*提供", r"请不吝点赞|請不吝點贊", r"订阅|訂閱", r"感谢观看|感謝觀看", r"明镜与点点|明鏡與點點"],
    "ko": [r"시청(해 ?주셔서|해주셔서)? ?감사합니다", r"구독", r"좋아요", r"알림 ?설정", r"자막 ?(제공|by)", r"다음 (영상|시간)에(서)? ?(만나요|뵙겠습니다|봬요)"],
    "en": [r"thanks? (you )?for watching", r"subscribe", r"subtitles by", r"amara\.org"],
}

# Unicode blocks that do not occur in normal speech transcripts.
_ODD_BLOCKS = [
    (0x2150, 0x218F),  # number forms (ⅲ)
    (0x2460, 0x24FF),  # enclosed alphanumerics (⑧)
    (0x2E80, 0x2FDF),  # CJK / Kangxi radicals
    (0x31C0, 0x31EF),  # CJK strokes
    (0xE000, 0xF8FF),  # private use
    (0xFFFD, 0xFFFD),  # replacement character
]
# Radical-like ideographs that show up in garbled output (廴, 冫, 宀, 无 in Japanese).
_ODD_IDEOGRAPHS = set("廴冫宀亠冖丷丶丿乚亅勹匚卩厶")


@dataclass
class Flag:
    index: int
    start: float
    end: float
    text: str
    strong: list[str] = field(default_factory=list)
    weak: list[str] = field(default_factory=list)

    @property
    def marked(self) -> bool:
        return bool(self.strong) or len(self.weak) >= 2

    @property
    def reasons(self) -> list[str]:
        return self.strong + self.weak


def _seconds(stamp: str) -> float:
    h, m, s = stamp.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


# How many times in a row a unit must repeat to count as a loop, by unit
# length. Japanese repeats a lot for real: いるいるいる, いやいやいや,
# どんどんどんどん, ラララ ラララ and あははははは were all actually said, and
# a song really sang きっときっときっときっと.
_LOOP_REPEATS = {1: 8, 2: 5}
_LOOP_REPEATS_LONGER = 5


def _repeat(text: str) -> str | None:
    compact = re.sub(r"\s+", "", text)
    worst = None
    for start in range(len(compact)):
        for size in range(1, 7):
            unit = compact[start:start + size]
            if len(unit) < size:
                break
            times = 1
            while compact[start + times * size:start + (times + 1) * size] == unit:
                times += 1
            if times < _LOOP_REPEATS.get(size, _LOOP_REPEATS_LONGER):
                continue
            if worst is None or times * size > len(worst[0]) * worst[1]:
                worst = (unit, times)
    if worst is None:
        return None
    return f"「{worst[0]}」連續重複 {worst[1]} 次"


def _odd_chars(text: str, language: str) -> list[str]:
    # 无 is everyday simplified Chinese, but not written in Japanese.
    ideographs = _ODD_IDEOGRAPHS | {"无"} if language == "ja" else _ODD_IDEOGRAPHS
    return [
        char for char in text
        if char in ideographs or any(lo <= ord(char) <= hi for lo, hi in _ODD_BLOCKS)
    ]


class VocalLevel:
    """RMS level (dBFS) of the separated vocal track over a time span."""

    def __init__(self, path: Path):
        pcm = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
             "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
            capture_output=True, check=True,
        ).stdout
        self.audio = np.frombuffer(pcm, dtype="<i2")

    def db(self, start: float, end: float) -> float:
        if end - start < MIN_LEVEL_WINDOW:
            centre = (start + end) / 2
            start, end = centre - MIN_LEVEL_WINDOW / 2, centre + MIN_LEVEL_WINDOW / 2
        chunk = self.audio[max(int(start * SAMPLE_RATE), 0):int(end * SAMPLE_RATE)]
        if not chunk.size:
            return -120.0
        rms = np.sqrt(np.mean((chunk.astype(np.float32) / 32768) ** 2))
        return float(20 * np.log10(rms + 1e-9))


def load_whisper_words(cache: Path) -> tuple[list[dict], str | None]:
    """Timed words, with alignment scores, from WhisperX results saved as JSON."""
    files = sorted(cache.glob("*.json")) if cache.is_dir() else [cache]
    words, language = [], None
    for file in files:
        result = json.loads(file.read_text(encoding="utf-8"))
        language = language or result.get("language")
        for segment in result["segments"]:
            words += [w for w in segment.get("words", []) if "start" in w and "end" in w]
    return words, language


def check_lines(
    lines: list[tuple[int, float, float, str]],
    language: str,
    words: list[dict] | None = None,
    vocal: VocalLevel | None = None,
    kept_closings: list[dict] = (),
) -> list[Flag]:
    phrases = [re.compile(p, re.IGNORECASE) for p in STOCK_PHRASES.get(language, [])]
    levels = [vocal.db(start, end) for _, start, end, _ in lines] if vocal else []
    median_level = statistics.median(levels) if levels else None
    words = sorted(words or [], key=lambda w: w["start"])

    flags = []
    for n, (index, start, end, text) in enumerate(lines):
        flag = Flag(index, start, end, text)
        compact = re.sub(r"\s+", "", text)

        if repeat := _repeat(text):
            flag.strong.append(repeat)
        if odd := _odd_chars(text, language):
            flag.strong.append(f"出現不像正常文字的符號：{''.join(odd)}")
        if median_level is not None and levels[n] < median_level - QUIET_BELOW_MEDIAN_DB:
            flag.strong.append(
                f"這段幾乎沒有人聲（{levels[n]:.0f} dB，整支影片說話時約 {median_level:.0f} dB）"
            )

        if any(
            kept["text"] == text and kept["start"] < end and start < kept["end"]
            for kept in kept_closings
        ):
            flag.strong.append("影片中段的結尾語，再聽一次還是這句，請確認是不是真的有說")

        if any(p.search(text) for p in phrases):
            flag.weak.append("常見的幻聽句型")
        scores = [
            w["score"] for w in words
            if "score" in w and start - 0.05 <= (w["start"] + w["end"]) / 2 <= end + 0.05
        ]
        if len(scores) >= 2 and statistics.mean(scores) < LOW_ALIGN_SCORE:
            flag.weak.append(f"字和聲音對不上（對齊分數 {statistics.mean(scores):.2f}）")
        duration = max(end - start, 0.01)
        if len(compact) >= 4 and len(compact) / duration > TOO_FAST_CPS:
            flag.weak.append(f"{duration:.1f} 秒塞了 {len(compact)} 個字")
        if duration >= TOO_SLOW_SECONDS and len(compact) <= TOO_SLOW_CHARS:
            flag.weak.append(f"{len(compact)} 個字拉了 {duration:.0f} 秒")

        flags.append(flag)
    return flags


def read_lines(srt: Path) -> list[tuple[int, float, float, str]]:
    lines = []
    for block in read_srt(srt):
        start, end = (_seconds(t) for t in block.timestamp.split("-->"))
        lines.append((block.index, start, end, block.text.replace("\n", " ")))
    return lines


def write_review_srt(flags: list[Flag], path: Path) -> None:
    """Only the marked lines, each with its reasons, for checking in a player."""
    blocks = []
    for number, flag in enumerate((f for f in flags if f.marked), 1):
        reasons = "；".join(flag.reasons)
        blocks.append(
            f"{number}\n{srt_time(flag.start)} --> {srt_time(flag.end)}\n"
            f"{flag.text}\n⚠ 第 {flag.index} 句：{reasons}\n"
        )
    path.write_text("\n".join(blocks), encoding="utf-8")


def check_source_srt() -> int:
    """Main-flow step: mark suspect lines of the source SRT. Changes nothing in it."""
    from core.recover_missed_speech import read_kept_closings
    from core.utils import load_key

    if not WHISPER_SRC_SRT.is_file():
        return 0
    words, language = load_whisper_words(WHISPER_RESULT) if WHISPER_RESULT.is_file() else ([], None)
    language = language or load_key("whisper.detected_language") or load_key("whisper.language")
    vocal = VocalLevel(VOCAL_AUDIO) if VOCAL_AUDIO.is_file() else None
    flags = check_lines(read_lines(WHISPER_SRC_SRT), language, words, vocal, read_kept_closings())
    marked = [f for f in flags if f.marked]

    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(
        json.dumps(
            [{"index": f.index, "start": f.start, "end": f.end, "text": f.text, "reasons": f.reasons}
             for f in marked],
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )
    write_review_srt(marked, REVIEW_SRT)
    print(f"幻聽檢查：標記 {len(marked)} 句可能是 Whisper 編出來的。", flush=True)
    return len(marked)


def read_report() -> list[dict] | None:
    """What the last check marked, or None when it has not run."""
    try:
        return json.loads(REPORT_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("srt", type=Path)
    parser.add_argument("--cache", type=Path, help="WhisperX result JSON, or a folder of them")
    parser.add_argument("--vocal", type=Path, help="separated vocal track")
    parser.add_argument("--language", help="defaults to the language in the cache")
    parser.add_argument("--out", type=Path, help="review SRT with only the marked lines")
    args = parser.parse_args()

    words, language = load_whisper_words(args.cache) if args.cache else ([], None)
    language = args.language or language or "ja"
    vocal = VocalLevel(args.vocal) if args.vocal else None
    flags = check_lines(read_lines(args.srt), language, words, vocal)

    marked = [f for f in flags if f.marked]
    print(f"{args.srt}：{len(flags)} 句，標記 {len(marked)} 句"
          f"（語言 {language}，{'有' if vocal else '沒有'}人聲音量，"
          f"{'有' if words else '沒有'}對齊分數）")
    for flag in marked:
        print(f"  #{flag.index:<5}{srt_time(flag.start)}  {flag.text[:30]:<30}  "
              f"{'；'.join(flag.reasons)}")
    almost = [f for f in flags if not f.marked and f.weak]
    print(f"只有一項弱訊號、沒有標記的：{len(almost)} 句")
    if args.out:
        write_review_srt(flags, args.out)
        print(f"已寫出 {args.out}")


if __name__ == "__main__":
    main()
