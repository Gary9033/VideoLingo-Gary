"""Persist completed local transcription segments across process restarts."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


CACHE_ROOT = Path("runtime/transcription_cache")
# Bump when local transcription or audio preparation changes its output format.
CACHE_VERSION = 2  # 2: no_repeat_ngram_size=10 loop guard


def cache_folder(video_file, raw_audio, vocal_audio, settings):
    video = Path(video_file).resolve()
    info = video.stat()
    identity = [CACHE_VERSION, str(video), info.st_size, info.st_mtime_ns, settings]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode())
    for path in dict.fromkeys((raw_audio, vocal_audio)):
        digest = hashlib.sha256()
        with open(path, "rb") as audio:
            for chunk in iter(lambda: audio.read(1024 * 1024), b""):
                digest.update(chunk)
        key.update(digest.digest())
    return CACHE_ROOT / key.hexdigest()


def _segment_path(folder, start, end):
    return folder / f"{float(start).hex()}_{float(end).hex()}.json"


def read_segment(folder, start, end):
    try:
        result = json.loads(_segment_path(folder, start, end).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(result, dict) and isinstance(result.get("segments"), list):
        return result
    return None


def save_segment(folder, start, end, result):
    folder.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False
        ) as file:
            temporary = Path(file.name)
            json.dump(result, file, ensure_ascii=False)
        os.replace(temporary, _segment_path(folder, start, end))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
