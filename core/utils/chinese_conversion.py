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


def should_convert_chinese_to_traditional() -> bool:
    try:
        from core.utils.config_utils import load_key

        whisper_language = load_key("whisper.language")
        detected_language = load_key("whisper.detected_language")
        target_language = str(load_key("target_language"))
        display_language = str(load_key("display_language"))
    except Exception:
        return False

    source_is_chinese = whisper_language == "zh" or (
        whisper_language == "auto" and detected_language == "zh"
    )
    wants_traditional = (
        "繁" in target_language
        or "traditional" in target_language.lower()
        or display_language in {"zh-HK", "zh-TW"}
    )
    return source_is_chinese or wants_traditional
