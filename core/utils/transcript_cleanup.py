"""Clean up Whisper repetition loops and broken characters.

Whisper sometimes gets stuck on a phrase over music, noise or cheering and
writes it dozens of times ("妖怪妖怪妖怪..."). It can also emit U+FFFD when a
multi-byte character is split across tokens.

Thresholds keep ordinary repetition (はいはい, ははは, "no no no") intact:
- a unit of 2+ tokens repeated 5+ times in a row is cut back to 2
  (どんどんどんどん, 4 times, is real emphasis),
- a single token repeated 8+ times in a row is cut back to 3.
"""

from __future__ import annotations

import re
import zlib

BROKEN_CHAR = "\ufffd"
MULTI_UNIT_MIN_REPEATS, MULTI_UNIT_KEEP = 5, 2
SINGLE_UNIT_MIN_REPEATS, SINGLE_UNIT_KEEP = 8, 3
MAX_UNIT = 10

_MULTI_RE = re.compile(r"(.{2,%d}?)\1{%d,}" % (MAX_UNIT, MULTI_UNIT_MIN_REPEATS - 1), re.S)
_SINGLE_RE = re.compile(r"(.)\1{%d,}" % (SINGLE_UNIT_MIN_REPEATS - 1), re.S)


def strip_broken_chars(text: str) -> str:
    return str(text).replace(BROKEN_CHAR, "")


def collapse_repetitions(text: str) -> str:
    """String version, for whole segment or subtitle text."""
    text = _SINGLE_RE.sub(lambda m: m.group(1) * SINGLE_UNIT_KEEP, str(text))
    return _MULTI_RE.sub(lambda m: m.group(1) * MULTI_UNIT_KEEP, text)


def compression_ratio(text: str) -> float:
    """Whisper's own loop signal: repeated text compresses very well."""
    data = str(text).encode("utf-8")
    return len(data) / len(zlib.compress(data)) if data else 0.0


def looks_like_loop(text: str, threshold: float = 2.4) -> bool:
    return compression_ratio(text) > threshold or collapse_repetitions(text) != text


def _norm(token: str) -> str:
    return str(token).strip().strip('"').strip()


def repeated_token_indexes(tokens: list[str]) -> set[int]:
    """Token version (one row per word or character): indexes to drop."""
    words = [_norm(token) for token in tokens]
    drop: set[int] = set()
    i = 0
    while i < len(words):
        step = 1
        for unit in range(1, MAX_UNIT + 1):
            pattern = words[i : i + unit]
            if len(pattern) < unit or not all(pattern):
                break
            repeats = 1
            while words[i + repeats * unit : i + (repeats + 1) * unit] == pattern:
                repeats += 1
            min_repeats, keep = (
                (SINGLE_UNIT_MIN_REPEATS, SINGLE_UNIT_KEEP)
                if unit == 1
                else (MULTI_UNIT_MIN_REPEATS, MULTI_UNIT_KEEP)
            )
            if repeats >= min_repeats:
                drop.update(range(i + keep * unit, i + repeats * unit))
                step = repeats * unit
                break
        i += step
    return drop
