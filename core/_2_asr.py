import json
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from core.utils import *
from core.asr_backend import transcription_cache
from core.asr_backend.demucs_vl import demucs_audio
from core.asr_backend.audio_preprocess import process_transcription, convert_video_to_audio, split_audio, save_results, normalize_audio_volume
from core._1_ytdlp import find_video_files
from core.utils.models import *


def _transcribe_local_segments(ts, video_file, vocal_audio, segments, settings):
    folder = transcription_cache.cache_folder(
        video_file, _RAW_AUDIO_FILE, vocal_audio, settings
    )
    results = []
    with TemporaryDirectory(prefix="videolingo-asr-") as temp_dir:
        prepared_vocal = None
        for index, (start, end) in enumerate(segments, start=1):
            label = f"{index}/{len(segments)} ({start:.2f}s–{end:.2f}s)"
            result = transcription_cache.read_segment(folder, start, end)
            if result is not None:
                rprint(f"[green]♻️ 沿用已完成的轉錄片段 {label}[/green]")
            else:
                if prepared_vocal is None:
                    prepared_vocal = vocal_audio
                    if vocal_audio != _RAW_AUDIO_FILE:
                        # Keep the input file stable across retries.
                        prepared_vocal = normalize_audio_volume(
                            vocal_audio, str(Path(temp_dir) / "vocal.mp3"), format="mp3"
                        )
                rprint(f"[cyan]🎙️ 轉錄片段 {label}[/cyan]")
                result = ts(_RAW_AUDIO_FILE, prepared_vocal, start, end)
                transcription_cache.save_segment(folder, start, end, result)
                rprint(f"[green]💾 已儲存片段 {label}，中斷後可繼續[/green]")
            results.append(result)
    return results


@check_file_exists(_2_CLEANED_CHUNKS)
def transcribe():
    runtime = load_key("whisper.runtime")
    settings = None
    if runtime == "local":
        from core.asr_backend.whisperX_local import transcribe_audio as ts
        settings = {"language": load_key("whisper.language"), "model_name": load_key("whisper.model")}
        ts = partial(ts, **settings)
        backend = "local model"
    elif runtime == "cloud":
        from core.asr_backend.whisperX_302 import transcribe_audio_302 as ts
        backend = "302 API"
    elif runtime == "elevenlabs":
        from core.asr_backend.elevenlabs_asr import transcribe_audio_elevenlabs as ts
        backend = "ElevenLabs API"
    else:
        raise ValueError(f"Unsupported transcription runtime: {runtime}")

    # 1. video to audio
    video_file = find_video_files()
    convert_video_to_audio(video_file)

    # 2. Demucs vocal separation:
    if load_key("demucs"):
        demucs_audio()
        vocal_audio = _VOCAL_AUDIO_FILE
        if runtime != "local":
            vocal_audio = normalize_audio_volume(vocal_audio, vocal_audio, format="mp3")
    else:
        vocal_audio = _RAW_AUDIO_FILE

    # 3. Extract audio
    segments = split_audio(_RAW_AUDIO_FILE)
    
    # 4. Transcribe audio by clips
    all_results = []
    rprint(f"[cyan]🎤 Transcribing audio with {backend}...[/cyan]")

    if settings is not None:
        all_results = _transcribe_local_segments(ts, video_file, vocal_audio, segments, settings)
        detected_language = next(
            (result["language"] for result in all_results if result.get("language") and result["segments"]),
            None,
        )
        if detected_language:
            update_key("whisper.detected_language", detected_language)
    else:
        for index, (start, end) in enumerate(segments, start=1):
            rprint(f"[cyan]🎙️ Transcribing segment {index}/{len(segments)} ({start:.2f}s–{end:.2f}s)[/cyan]")
            all_results.append(ts(_RAW_AUDIO_FILE, vocal_audio, start, end))
    
    # 5. Combine results
    combined_result = {'segments': []}
    for result in all_results:
        combined_result['segments'].extend(result['segments'])
    
    # Keep the alignment scores for the hallucination check after this step.
    from core.hallucination_check import WHISPER_RESULT
    WHISPER_RESULT.parent.mkdir(parents=True, exist_ok=True)
    combined_result["language"] = next(
        (r["language"] for r in all_results if r.get("language") and r["segments"]), None
    )
    WHISPER_RESULT.write_text(json.dumps(combined_result, ensure_ascii=False), encoding="utf-8")

    # 6. Process df
    df = process_transcription(combined_result)
    if df.empty:
        raise ValueError("沒有辨識到可輸出的語音。")
    save_results(df)
        
if __name__ == "__main__":
    transcribe()
