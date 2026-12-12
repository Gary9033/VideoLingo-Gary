"""Create subtitle suggestions from uncovered speech in the separated vocal track."""

import argparse
import csv
from pathlib import Path
from tempfile import mkdtemp

from core.manual_subtitle import WHISPER_SRC_SRT, read_srt, srt_time
from core.utils.config_utils import load_key
from core.utils.models import _VOCAL_AUDIO_FILE

DEFAULT_GPU_PRECISION = "int8_float32"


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


def recover(start=0.0, end=None, device="auto", gpu_precision=DEFAULT_GPU_PRECISION):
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
    suggestions, report = [], []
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
                        word_timestamps=True,
                    )
                    for segment in segments:
                        a = max(cursor, offset + segment.start)
                        b = min(stop, offset + segment.end)
                        text = segment.text.strip()
                        if not text or b - a < 0.15 or segment.avg_logprob < -1:
                            continue
                        if not any(min(b, y) - max(a, x) >= 0.15 for x, y in regions):
                            continue
                        suggestions.append((a, b, text))
                        count += 1
                cursor = stop
            report.append((srt_time(left), srt_time(right), count))

    history = Path("history")
    history.mkdir(exist_ok=True)
    folder = Path(mkdtemp(prefix="missed_speech_", dir=history))
    if suggestions:
        with (folder / "missed_speech.review.srt").open("w", encoding="utf-8", newline="\n") as file:
            for i, (a, b, text) in enumerate(suggestions, 1):
                file.write(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
    with (folder / "missed_speech.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("空窗開始", "空窗結束", "待確認字幕數"))
        writer.writerows(report)
    print(f"完成。找到 {len(suggestions)} 條待核對原文。\n{folder.resolve()}", flush=True)
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=float, default=0, help="Scan start, in seconds")
    parser.add_argument("--end", type=float, help="Scan end, in seconds")
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--gpu-precision", choices=("int8_float16", "int8_float32", "float16"),
                        default=DEFAULT_GPU_PRECISION, help="Model precision when using CUDA")
    args = parser.parse_args()
    recover(args.start, args.end, args.device, args.gpu_precision)
