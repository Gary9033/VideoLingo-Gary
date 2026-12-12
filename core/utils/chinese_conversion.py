from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _converter():
    try:
        from opencc import OpenCC
    except ImportError as exc:
        raise RuntimeError(
            "Traditional Chinese conversion requires OpenCC. Run: pip install OpenCC"
        ) from exc
    return OpenCC("s2twp")


def to_traditional_chinese(text: str) -> str:
    if text is None:
        return text
    return _converter().convert(str(text))


def _settings():
    from core.utils.config_utils import load_key

    return {
        "whisper_language": load_key("whisper.language"),
        "detected_language": load_key("whisper.detected_language"),
        "target_language": str(load_key("target_language")),
        "display_language": str(load_key("display_language")),
    }


def should_convert_source_to_traditional() -> bool:
    """Source (transcribed) text: convert only when the video is Chinese.

    Whisper often writes Chinese audio in Simplified characters. Japanese and
    other sources stay untouched: s2twp would rewrite kanji such as 机 → 機.
    """
    try:
        settings = _settings()
    except Exception:
        return False
    return settings["whisper_language"] == "zh" or (
        settings["whisper_language"] == "auto"
        and settings["detected_language"] == "zh"
    )


def should_convert_translation_to_traditional() -> bool:
    """Translated subtitles: convert when Traditional Chinese is wanted."""
    try:
        settings = _settings()
    except Exception:
        return False
    target = settings["target_language"]
    return (
        "繁" in target
        or "traditional" in target.lower()
        or settings["display_language"] in {"zh-HK", "zh-TW"}
    )
