"""Create subtitle suggestions from uncovered speech in the separated vocal track."""

import argparse
import csv
from pathlib import Path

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


def scan(start=0.0, end=None, device="auto", gpu_precision=DEFAULT_GPU_PRECISION, align=True):
    """Transcribe speech the source SRT does not cover.

    Returns (suggestions, report): suggestions are (start, end, text) tuples,
    report rows are (gap start, gap end, suggestion count).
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
    suggestions, report, windows = [], [], []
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
        for index, (left, right, regions) in enumerate(gaps, 1):
            print(f"補轉 {index}/{len(gaps)} · {srt_time(left)} → {srt_time(right)}", flush=True)
            count = 0
            # Keep neighbouring lines out of the prompt and bound each inference.
            cursor = left
            while cursor < right:
                stop = min(cursor + 28, right)
                if any(min(stop, b) - max(cursor, a) >= 0.6 for a, b in regions):
                    sample = round(cursor * rate)
                    offset = sample / rate
                    segments, _ = model.transcribe(
                        audio[sample:round(stop * rate)], language=language,
                        beam_size=4, vad_filter=False, condition_on_previous_text=False,
                        no_repeat_ngram_size=10,
                        word_timestamps=True,
                    )
                    for segment in segments:
                        a = max(cursor, offset + segment.start)
                        b = min(stop, offset + segment.end)
                        text = collapse_repetitions(strip_broken_chars(segment.text)).strip()
                        if not text or b - a < 0.15 or segment.avg_logprob < -1:
                            continue
                        if not any(min(b, y) - max(a, x) >= 0.15 for x, y in regions):
                            continue
                        suggestions.append((a, b, text))
                        windows.append((left, right))
                        count += 1
                cursor = stop
            report.append((srt_time(left), srt_time(right), count))
        del model
        if align and suggestions:
            suggestions = _align(
                suggestions, windows, audio,
                language or load_key("whisper.detected_language"), device,
            )
    return suggestions, report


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


def write_report(suggestions, report):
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


def insert_into_srt(suggestions, path=WHISPER_SRC_SRT):
    """Merge suggestions into the source SRT in time order and renumber it."""
    if not suggestions:
        return 0
    from core.utils.chinese_conversion import (
        should_convert_source_to_traditional,
        to_traditional_chinese,
    )

    if should_convert_source_to_traditional():
        suggestions = [(a, b, to_traditional_chinese(text)) for a, b, text in suggestions]
    blocks = [
        (*map(_seconds, block.timestamp.split(" --> ")), block.text)
        for block in read_srt(path)
    ]
    # Same timing rules as the generated SRT: no flicker, no too-short lines.
    write_timed_srt(polish_timing(blocks + list(suggestions)), path)
    return len(suggestions)


def recover(start=0.0, end=None, device="auto", gpu_precision=DEFAULT_GPU_PRECISION, insert=False):
    suggestions, report = scan(start, end, device, gpu_precision)
    write_report(suggestions, report)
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
