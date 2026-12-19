"""Create subtitle suggestions from uncovered speech in the separated vocal track."""

import argparse
import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

from core import missed_speech_merge
from core.manual_subtitle import (
    WHISPER_SRC_SRT, polish_timing, read_srt, srt_time, write_timed_srt,
)
from core.utils.config_utils import load_key
from core.utils.transcript_cleanup import collapse_repetitions, strip_broken_chars
from core.utils.models import _VOCAL_AUDIO_FILE

DEFAULT_GPU_PRECISION = "int8_float32"
REPORT_DIR = Path("output/log/missed_speech")
REVIEW_SRT = REPORT_DIR / "missed_speech.review.srt"
REPORT_CSV = REPORT_DIR / "missed_speech.csv"
# Every line the scan heard, with Whisper's scores and what became of it.
LINES_CSV = REPORT_DIR / "missed_speech.lines.csv"
# Closing phrases that were heard twice and kept: hallucination_check marks them.
KEPT_CLOSINGS_JSON = REPORT_DIR / "kept_closings.json"

CLOSING_SECONDS = 60  # a closing phrase this near the end of the video is normal
RELISTEN_MARGIN = 6  # seconds of audio added on both sides for the second listen


@dataclass
class Heard:
    """A line the scan heard in a subtitle gap."""

    start: float
    end: float
    text: str
    gap: tuple
    no_speech_prob: float
    avg_logprob: float
    compression_ratio: float
    closing: str = ""  # the closing phrase (pattern) this line consists of
    second: str | None = None  # what the second listen heard, None if there was none
    dropped: bool = False
    probability: float = 0.0  # mean of its words
    replaced_by: str = ""  # the wording two hearings with more audio agree on
    origin: str = ""  # "added" or "corrected" by those hearings

    @property
    def kept_closing(self):
        return self.second is not None and self.used

    @property
    def used(self):
        return not self.dropped and not self.replaced_by

    @property
    def outcome(self):
        if self.replaced_by:
            return f"換成「{self.replaced_by}」：多聽前後文兩次都是這樣"
        if self.origin:
            return "新增：多聽前後文兩次都有" if self.origin == "added" else "修正後的句子"
        if self.dropped:
            return "捨棄：再聽一次沒有這句結尾語"
        if self.kept_closing:
            return "保留，請確認：再聽一次還是這句結尾語"
        return "保留：影片結尾的結尾語" if self.closing else "保留"


def _seconds(timestamp):
    hours, minutes, seconds = timestamp.replace(",", ".").split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _find_gaps(subtitles, speech, start, end):
    covered_until = start
    ranges = sorted(
        tuple(map(_seconds, block.timestamp.split(" --> ")))
        for block in subtitles
    )
    for left, right in [*ranges, (end, end)]:
        if right <= covered_until:
            continue
        gap_end = min(left, end)
        if gap_end - covered_until >= 2:
            regions = [
                (max(covered_until, a), min(gap_end, b))
                for a, b in speech
                if min(gap_end, b) - max(covered_until, a) >= 0.6
            ]
            if sum(b - a for a, b in regions) >= 1.2:
                yield covered_until, gap_end, regions
        covered_until = max(covered_until, right)
        if covered_until >= end:
            break


def _closing_patterns(language):
    """The closing phrases of config.yaml for this language, compiled."""
    try:
        phrases = (load_key("closing_phrases") or {}).get(language) or []
    except KeyError:  # a config.yaml from before this setting
        return []
    patterns = []
    for phrase in phrases:
        try:
            patterns.append(re.compile(str(phrase), re.IGNORECASE))
        except re.error as error:
            print(f"略過 config.yaml 裡寫錯的結尾語「{phrase}」：{error}", flush=True)
    return patterns


def _spellings(text):
    """The line without outer punctuation, with and without its spaces."""
    text = re.sub(r"^[\W_]+|[\W_]+$", "", text)
    return text, re.sub(r"\s+", "", text)


def _closing_phrase(text, patterns):
    """The pattern the whole line matches, or None."""
    for pattern in patterns:
        if any(pattern.fullmatch(spelling) for spelling in _spellings(text)):
            return pattern
    return None


def _check_closings(heard, patterns, duration, listen):
    """Listen again to closing phrases heard before the end of the video.

    Whisper writes ご視聴ありがとうございました over singing it cannot make out,
    as sure of it as of real lines: its scores do not tell the two apart. With
    the speech around it in the audio, all 9 made-up ones in two street-live
    videos turned into something else, while the チャンネル登録 really said at
    the end was heard again. What the second listen heard instead is only
    reported, not used: some of it was made up as well.
    """
    for line in heard:
        pattern = _closing_phrase(line.text, patterns)
        if pattern is None:
            continue
        line.closing = pattern.pattern
        if line.start >= duration - CLOSING_SECONDS:
            continue
        line.second = listen(
            max(0.0, line.start - RELISTEN_MARGIN), min(duration, line.end + RELISTEN_MARGIN)
        )
        line.dropped = not any(pattern.search(spelling) for spelling in _spellings(line.second))
        print(
            f"再聽一次 {srt_time(line.start)}「{line.text}」：{'捨棄' if line.dropped else '保留，請確認'}",
            flush=True,
        )


def _with_more_audio(lines, words_with_margin, window, before, after, regions, patterns, duration):
    """The lines of one window after missed_speech_merge, as Heard. Replaced
    ones stay in the list, marked, for the report."""
    def trusted(word):
        return (
            word.start >= duration - CLOSING_SECONDS
            or _closing_phrase(word.segment.text, patterns) is None
        )

    sources = {}
    first = []
    for heard in lines:
        if heard.used:
            line = missed_speech_merge.Line(
                heard.start, heard.end, heard.text, heard.probability,
                fixed=bool(heard.closing) and not heard.kept_closing,
                suspect=heard.kept_closing,
            )
            sources[id(line)] = heard
            first.append(line)
    merged = missed_speech_merge.merge(
        first, words_with_margin, window, before, after,
        clean=lambda text: re.sub(
            r"^[\s、。,.]+|[\s、。,.]+$", "", collapse_repetitions(strip_broken_chars(text))
        ),
        has_speech=lambda a, b: any(min(b, y) - max(a, x) >= 0.15 for x, y in regions),
        trusted=trusted,
    )
    result = [heard for heard in lines if not heard.used]
    for line in merged:
        if id(line) in sources:
            result.append(sources[id(line)])
            continue
        for old in line.replaces:
            old = sources[id(old)]
            old.replaced_by = f"{old.replaced_by} {line.text}".strip()
            if not any(old is heard for heard in result):
                result.append(old)
        result.append(Heard(
            line.start, line.end, line.text, lines[0].gap if lines else window,
            line.segment.no_speech_prob, line.segment.avg_logprob, line.segment.compression_ratio,
            probability=line.probability, origin="corrected" if line.replaces else "added",
        ))
    return sorted(result, key=lambda heard: heard.start)


def _neighbours(subtitles, left, right):
    """The text of the subtitles just before and just after a gap."""
    before = after = ""
    for block in subtitles:
        start, end = map(_seconds, block.timestamp.split(" --> "))
        if end <= left + 0.3:
            before = block.text
        elif start >= right - 0.3:
            after = block.text
            break
    return before, after


def scan(start=0.0, end=None, device="auto", gpu_precision=DEFAULT_GPU_PRECISION, align=True):
    """Transcribe speech the source SRT does not cover.

    Returns (suggestions, report, heard): suggestions are (start, end, text)
    tuples, report rows are (gap start, gap end, suggestion count), heard is
    every line as a Heard, those left out of the suggestions included.
    """
    import ctranslate2
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    vocal_file = Path(_VOCAL_AUDIO_FILE)
    if not vocal_file.is_file():
        raise FileNotFoundError("找不到分離後的人聲。請先啟用人聲分離並完成一次轉錄。")
    subtitles = read_srt(WHISPER_SRC_SRT)
    language = load_key("whisper.language")
    if language == "auto":
        language = load_key("whisper.detected_language")
    language = language or None

    rate = 16000
    print("掃描分離後的人聲與字幕空窗…", flush=True)
    audio = decode_audio(str(vocal_file), sampling_rate=rate)
    end = len(audio) / rate if end is None else min(end, len(audio) / rate)
    if not 0 <= start < end:
        raise ValueError("補轉的起訖時間必須落在音訊範圍內。")
    begin_sample = round(start * rate)
    speech = [
        ((begin_sample + region["start"]) / rate, (begin_sample + region["end"]) / rate)
        for region in get_speech_timestamps(
            audio[begin_sample:round(end * rate)],
            VadOptions(threshold=0.5, min_silence_duration_ms=600, speech_pad_ms=0),
        )
    ]
    gaps = list(_find_gaps(subtitles, speech, start, end))
    print(f"找到 {len(gaps)} 段待補轉空窗。", flush=True)
    suggestions, report, heard = [], [], []
    patterns = _closing_patterns(language or load_key("whisper.detected_language"))
    if gaps:
        if device == "auto":
            device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
        compute_type = gpu_precision if device == "cuda" else "int8"
        device_label = "GPU (CUDA)" if device == "cuda" else "CPU"
        print(f"補轉裝置：{device_label} · 精度：{compute_type}", flush=True)
        model_dir = Path(load_key("model_dir"))
        model_name = load_key("whisper.model")
        local_model = model_dir / model_name
        model = WhisperModel(
            str(local_model) if local_model.is_dir() else model_name,
            device=device,
            compute_type=compute_type,
            download_root=str(model_dir),
            local_files_only=True,
        )

        def transcribe(begin, stop):
            segments, _ = model.transcribe(
                audio[round(begin * rate):round(stop * rate)], language=language,
                beam_size=4, vad_filter=False, condition_on_previous_text=False,
                no_repeat_ngram_size=10,
                word_timestamps=True,
            )
            return segments

        duration = len(audio) / rate

        def listen(begin, stop):
            return " ".join(
                segment.text.strip() for segment in transcribe(begin, stop)
                if segment.avg_logprob >= -1
            )

        for index, (left, right, regions) in enumerate(gaps, 1):
            print(f"補轉 {index}/{len(gaps)} · {srt_time(left)} → {srt_time(right)}", flush=True)
            before, after = _neighbours(subtitles, left, right)
            # Keep neighbouring lines out of the prompt and bound each inference.
            cursor = left
            while cursor < right:
                stop = min(cursor + 28, right)
                if any(min(stop, b) - max(cursor, a) >= 0.6 for a, b in regions):
                    offset = round(cursor * rate) / rate
                    lines = []
                    for segment in transcribe(cursor, stop):
                        a = max(cursor, offset + segment.start)
                        b = min(stop, offset + segment.end)
                        text = collapse_repetitions(strip_broken_chars(segment.text)).strip()
                        if not text or b - a < 0.15 or segment.avg_logprob < -1:
                            continue
                        if not any(min(b, y) - max(a, x) >= 0.15 for x, y in regions):
                            continue
                        lines.append(Heard(
                            a, b, text, (left, right), segment.no_speech_prob,
                            segment.avg_logprob, segment.compression_ratio,
                            probability=sum(w.probability for w in segment.words or [])
                            / max(len(segment.words or []), 1),
                        ))
                    _check_closings(lines, patterns, duration, listen)

                    def words_with_margin(margin, cursor=cursor, stop=stop):
                        begin = round(max(0.0, cursor - margin) * rate) / rate
                        return [
                            missed_speech_merge.Word(
                                begin + word.start, begin + word.end, word.word, word.probability, segment,
                            )
                            for segment in transcribe(begin, min(duration, stop + margin))
                            if segment.avg_logprob >= -1
                            for word in segment.words or []
                        ]

                    lines = _with_more_audio(
                        lines, words_with_margin, (cursor, stop),
                        before if cursor == left else "", after if stop == right else "",
                        regions, patterns, duration,
                    )
                    for line in lines:
                        line.gap = (left, right)
                    heard += lines
                cursor = stop
        del model
        kept = [line for line in heard if line.used]
        report = [
            (srt_time(left), srt_time(right), sum(line.gap == (left, right) for line in kept))
            for left, right, _ in gaps
        ]
        suggestions = [(line.start, line.end, line.text) for line in kept]
        if align and suggestions:
            suggestions = _align(
                suggestions, [line.gap for line in kept], audio,
                language or load_key("whisper.detected_language"), device,
            )
            for line, (a, b, _) in zip(kept, suggestions):
                line.start, line.end = a, b
    return suggestions, report, heard


ALIGN_SLACK = 0.5  # seconds an aligned edge may move outside the Whisper guess


def _align(suggestions, windows, audio, language, device):
    """Refine each line's edges with the wav2vec2 forced alignment the main
    transcription uses; Whisper's own timestamps drift by a few tenths.

    Each line is aligned in its Whisper span widened by ALIGN_SLACK, kept
    inside its subtitle gap so neighbouring lines' speech is never searched."""
    import whisperx

    print("用強制對齊校正補進句子的時間…", flush=True)
    try:
        model, metadata = whisperx.load_align_model(language_code=language, device=device)
    except Exception as error:  # no alignment model for this language
        print(f"略過時間校正：{error}", flush=True)
        return suggestions
    aligned = []
    for i, ((a, b, text), (left, right)) in enumerate(zip(suggestions, windows)):
        # Lines from the same gap bound each other as well.
        if i > 0 and windows[i - 1] == windows[i]:
            left = max(left, suggestions[i - 1][1])
        if i + 1 < len(suggestions) and windows[i + 1] == windows[i]:
            right = min(right, suggestions[i + 1][0])
        lo, hi = max(left, a - ALIGN_SLACK), min(right, b + ALIGN_SLACK)
        try:
            result = whisperx.align(
                [{"start": lo, "end": hi, "text": text}], model, metadata, audio, device,
                return_char_alignments=False,
            )
            words = [w for s in result["segments"] for w in s.get("words", []) if "start" in w]
        except Exception:
            words = []
        if words:
            a2 = min(w["start"] for w in words)
            b2 = max(w["end"] for w in words)
            if lo <= a2 < b2 <= hi:
                # wav2vec2 pins the onset precisely but ends a held note at
                # its first frame; keep the later end so text never leaves early.
                a, b = a2, max(b, b2)
        aligned.append((a, b, text))
    del model
    return aligned


def _write_heard(heard):
    with LINES_CSV.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow((
            "開始", "結束", "字幕", "結果", "再聽一次聽到的內容",
            "no_speech_prob", "avg_logprob", "compression_ratio",
        ))
        for line in heard:
            writer.writerow((
                srt_time(line.start), srt_time(line.end), line.text, line.outcome, line.second or "",
                f"{line.no_speech_prob:.2f}", f"{line.avg_logprob:.2f}", f"{line.compression_ratio:.2f}",
            ))
    # Added to, not replaced: a second scan no longer hears what the first one
    # put in the SRT. A line that is not in the SRT any more marks nothing.
    kept = read_kept_closings()
    kept += [line for line in (
        {"start": line.start, "end": line.end, "text": _source_text(line.text)}
        for line in heard if line.kept_closing
    ) if line not in kept]
    if kept:
        KEPT_CLOSINGS_JSON.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")


def read_kept_closings():
    """Closing phrases kept before the end of the video: start, end, text."""
    try:
        return json.loads(KEPT_CLOSINGS_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _source_text(text):
    """The text as it is written in the source SRT."""
    from core.utils.chinese_conversion import (
        should_convert_source_to_traditional,
        to_traditional_chinese,
    )

    return to_traditional_chinese(text) if should_convert_source_to_traditional() else text


def write_report(suggestions, report, heard=()):
    """Save this run's suggestions and gap list, replacing the previous run's."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    REVIEW_SRT.unlink(missing_ok=True)
    if suggestions:
        with REVIEW_SRT.open("w", encoding="utf-8", newline="\n") as file:
            for i, (a, b, text) in enumerate(suggestions, 1):
                file.write(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
    with REPORT_CSV.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("空窗開始", "空窗結束", "待確認字幕數"))
        writer.writerows(report)
    _write_heard(heard)


def insert_into_srt(suggestions, path=WHISPER_SRC_SRT):
    """Merge suggestions into the source SRT in time order and renumber it."""
    if not suggestions:
        return 0
    suggestions = [(a, b, _source_text(text)) for a, b, text in suggestions]
    blocks = [
        (*map(_seconds, block.timestamp.split(" --> ")), block.text)
        for block in read_srt(path)
    ]
    # Same timing rules as the generated SRT: no flicker, no too-short lines.
    write_timed_srt(polish_timing(blocks + list(suggestions)), path)
    return len(suggestions)


def recover(start=0.0, end=None, device="auto", gpu_precision=DEFAULT_GPU_PRECISION, insert=False):
    suggestions, report, heard = scan(start, end, device, gpu_precision)
    write_report(suggestions, report, heard)
    if dropped := sum(line.dropped for line in heard):
        print(f"捨棄 {dropped} 句再聽一次就消失的結尾語，記錄在 {LINES_CSV}。", flush=True)
    corrected = sum(bool(line.replaced_by) for line in heard)
    added = sum(line.origin == "added" for line in heard)
    if corrected or added:
        print(f"多聽前後文：修正 {corrected} 句、新增 {added} 句，記錄在 {LINES_CSV}。", flush=True)
    if insert:
        insert_into_srt(suggestions)
        print(f"完成。已把 {len(suggestions)} 句補進 {WHISPER_SRC_SRT}。", flush=True)
    else:
        print(f"完成。找到 {len(suggestions)} 條待核對原文。\n{REPORT_DIR.resolve()}", flush=True)
    return suggestions


def recover_into_source_srt():
    """Main-flow step: scan and insert into the source SRT, or skip without vocals."""
    if not Path(_VOCAL_AUDIO_FILE).is_file():
        print("沒有分離後的人聲（人聲分離增強未開啟），略過漏聽掃描。", flush=True)
        return []
    return recover(insert=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=float, default=0, help="Scan start, in seconds")
    parser.add_argument("--end", type=float, help="Scan end, in seconds")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--gpu-precision", choices=("int8_float16", "int8_float32", "float16"),
                        default=DEFAULT_GPU_PRECISION, help="Model precision when using CUDA")
    parser.add_argument("--insert", action="store_true",
                        help="Insert the recovered lines into output/whisper_src.srt")
    args = parser.parse_args()
    recover(args.start, args.end, args.device, args.gpu_precision, args.insert)
