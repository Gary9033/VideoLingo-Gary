from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil

from core.utils.chinese_conversion import (
    should_convert_source_to_traditional,
    should_convert_translation_to_traditional,
    to_traditional_chinese,
)


CLEANED_CHUNKS = Path("output/log/cleaned_chunks.xlsx")
WHISPER_SRC_SRT = Path("output/whisper_src.srt")
SRC_SRT = Path("output/src.srt")
TRANS_SRT = Path("output/trans.srt")
SRC_TRANS_SRT = Path("output/src_trans.srt")
TRANS_SRC_SRT = Path("output/trans_src.srt")
AUDIO_SRC_SRT = Path("output/audio/src_subs_for_audio.srt")
AUDIO_TRANS_SRT = Path("output/audio/trans_subs_for_audio.srt")


@dataclass
class SrtBlock:
    index: int
    timestamp: str
    text: str


class SrtValidationError(ValueError):
    pass


def srt_time(seconds: float) -> str:
    milliseconds = int(round(float(seconds) * 1000))
    hours, rem = divmod(milliseconds, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def _source_joiner() -> str:
    try:
        from core.utils.config_utils import load_key

        whisper_language = load_key("whisper.language")
        language = (
            load_key("whisper.detected_language")
            if whisper_language == "auto"
            else whisper_language
        )
        if language in load_key("language_split_without_space"):
            return ""
        if language in load_key("language_split_with_space"):
            return " "
    except Exception:
        pass
    return " "


def _source_language() -> str:
    try:
        from core.utils.config_utils import load_key

        whisper_language = load_key("whisper.language")
        return (
            load_key("whisper.detected_language")
            if whisper_language == "auto"
            else whisper_language
        )
    except Exception:
        return ""


def _tokenize_text(text: str, language: str) -> list[str]:
    if language == "zh":
        try:
            import jieba
        except ImportError as exc:
            raise RuntimeError(
                "Chinese word segmentation requires jieba. Run: pip install jieba"
            ) from exc
        return [word for word in jieba.cut(text, cut_all=False) if word.strip()]

    if language == "ja":
        try:
            from sudachipy import dictionary, tokenizer
        except ImportError as exc:
            raise RuntimeError(
                "Japanese word segmentation requires SudachiPy and SudachiDict-core. "
                "Run: pip install SudachiPy SudachiDict-core"
            ) from exc
        sudachi = dictionary.Dictionary().create()
        return [
            morpheme.surface()
            for morpheme in sudachi.tokenize(text, tokenizer.Tokenizer.SplitMode.C)
            if morpheme.surface().strip()
        ]

    return []


def _safe_word_end_indexes(tokens: list[dict], language: str, joiner: str) -> set[int]:
    if joiner != "" or language not in {"ja", "zh"}:
        return set(range(len(tokens)))

    token_texts = [token["text"].strip().strip('"') for token in tokens]
    source_text = "".join(token_texts)
    words = _tokenize_text(source_text, language)
    if not words:
        return set(range(len(tokens)))

    char_to_token_index: dict[int, int] = {}
    char_pos = 0
    for token_index, token_text in enumerate(token_texts):
        for offset in range(len(token_text)):
            char_to_token_index[char_pos + offset] = token_index
        char_pos += len(token_text)

    safe_indexes: set[int] = set()
    cursor = 0
    for word in words:
        found_at = source_text.find(word, cursor)
        if found_at == -1:
            continue
        end_pos = found_at + len(word) - 1
        if end_pos in char_to_token_index:
            safe_indexes.add(char_to_token_index[end_pos])
        cursor = found_at + len(word)

    return safe_indexes or set(range(len(tokens)))


# A token's end runs on through any silence after it (WhisperX joins each
# character to the next), so a pause shows up as an over-long token as well
# as a gap. TYPICAL_TOKEN is the most a token takes when nobody pauses.
TYPICAL_TOKEN = 0.6
PAUSE_BREAK = 0.8  # a pause this long ends the subtitle on its own
MIN_PAUSE = 0.25  # shortest pause worth preferring over a later word end
LOOKAHEAD = 3  # tokens a subtitle may run over its limit to end a sentence


def _pause_after(tokens: list[dict], index: int) -> float:
    token = tokens[index]
    gap = tokens[index + 1]["start"] - token["end"] if index + 1 < len(tokens) else 0.0
    stretch = token["end"] - token["start"] - TYPICAL_TOKEN
    return max(gap, 0.0) + max(stretch, 0.0)


def _choose_split_index(
    safe_indexes: set[int],
    start_index: int,
    current_index: int,
    tokens: list[dict] | None = None,
    max_words: int = 12,
) -> int:
    """Where to cut a subtitle that hit the length or duration limit: at the
    longest pause after a word end, else at the last word end."""
    candidates = [
        index for index in safe_indexes if start_index <= index <= current_index
    ]
    if not candidates:
        return current_index
    if tokens is not None:
        shortest = start_index + max(1, max_words // 3) - 1
        paused = [
            (_pause_after(tokens, index), index)
            for index in candidates
            if index >= shortest and _pause_after(tokens, index) >= MIN_PAUSE
        ]
        if paused:
            return max(paused)[1]
    return max(candidates)


MIN_DISPLAY = 1.0  # shortest time a subtitle stays on screen
GAP_FILL = 1.0  # shorter blanks between subtitles are closed (no flicker)


def polish_timing(
    blocks: list[tuple[float, float, str]],
) -> list[tuple[float, float, str]]:
    """Keep short subtitles readable and remove flicker between neighbours,
    never letting one subtitle run into the next."""
    ordered = sorted(blocks, key=lambda block: block[0])
    polished = []
    for i, (start, end, text) in enumerate(ordered):
        following = ordered[i + 1][0] if i + 1 < len(ordered) else None
        if following is not None and end > following:
            end = following
        if end - start < MIN_DISPLAY:
            end = start + MIN_DISPLAY
            if following is not None:
                end = min(end, following)
        if following is not None and 0 < following - end < GAP_FILL:
            end = following
        polished.append((start, max(end, start), text))
    return polished


def _flush_block(
    blocks: list[tuple[float, float, str]], words: list[dict], joiner: str
) -> None:
    if not words:
        return
    text = joiner.join(word["text"].strip().strip('"') for word in words).strip()
    if should_convert_source_to_traditional():
        text = to_traditional_chinese(text)
    if text and blocks and all(not char.isalnum() for char in text):
        # A lone "?" or "。" belongs to the line before it.
        start, _, previous = blocks[-1]
        blocks[-1] = (start, words[-1]["end"], previous + text)
    elif text:
        blocks.append((words[0]["start"], words[-1]["end"], text))


def generate_whisper_src_srt(
    input_path: Path = CLEANED_CHUNKS,
    output_path: Path = WHISPER_SRC_SRT,
    max_words: int = 12,
    max_duration: float = 6.0,
) -> Path:
    import pandas as pd

    if not input_path.exists():
        raise FileNotFoundError(
            f"Missing {input_path}. Run WhisperX transcription first."
        )

    df = pd.read_excel(input_path).dropna(subset=["text", "start", "end"])
    tokens = [
        {
            "text": str(row["text"]).strip(),
            "start": float(row["start"]),
            "end": float(row["end"]),
        }
        for row in df.to_dict("records")
        if str(row["text"]).strip()
    ]
    blocks: list[tuple[float, float, str]] = []
    joiner = _source_joiner()
    language = _source_language()
    safe_indexes = _safe_word_end_indexes(tokens, language, joiner)
    sentence_end = (".", "?", "!", "。", "？", "！")
    start_index = 0
    current_index = 0

    while current_index < len(tokens):
        duration = tokens[current_index]["end"] - tokens[start_index]["start"]
        token_count = current_index - start_index + 1

        def natural_break(index: int) -> bool:
            # Whisper often leaves Japanese unpunctuated: a clear pause after
            # a word end is the sentence boundary then.
            return tokens[index]["text"].strip('"').endswith(sentence_end) or (
                index in safe_indexes and _pause_after(tokens, index) >= PAUSE_BREAK
            )

        if natural_break(current_index):
            split_index = current_index
        elif token_count >= max_words or duration >= max_duration:
            # A sentence ending a few tokens later is better than leaving its
            # last syllable ("か?") alone on screen.
            split_index = next(
                (
                    index
                    for index in range(
                        current_index + 1,
                        min(current_index + 1 + LOOKAHEAD, len(tokens)),
                    )
                    if natural_break(index)
                ),
                None,
            )
            if split_index is None:
                split_index = _choose_split_index(
                    safe_indexes, start_index, current_index, tokens, max_words
                )
        else:
            current_index += 1
            continue

        _flush_block(blocks, tokens[start_index : split_index + 1], joiner)
        start_index = split_index + 1
        current_index = start_index

    if start_index < len(tokens):
        _flush_block(blocks, tokens[start_index:], joiner)

    write_timed_srt(polish_timing(blocks), output_path)

    return output_path


def write_timed_srt(blocks: list[tuple[float, float, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for index, (start, end, text) in enumerate(blocks, 1):
            file.write(f"{index}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n")


def parse_srt(content: str) -> list[SrtBlock]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        raise SrtValidationError("Uploaded SRT is empty.")

    blocks: list[SrtBlock] = []
    for position, raw_block in enumerate(normalized.split("\n\n"), 1):
        lines = [line.strip() for line in raw_block.split("\n") if line.strip()]
        if len(lines) < 3:
            raise SrtValidationError(f"Subtitle block {position} is incomplete.")

        try:
            index = int(lines[0])
        except ValueError as exc:
            raise SrtValidationError(
                f"Subtitle block {position} has an invalid index."
            ) from exc

        timestamp = lines[1]
        if " --> " not in timestamp:
            raise SrtValidationError(f"Subtitle {index} has an invalid timestamp.")

        text = "\n".join(lines[2:]).strip()
        if not text:
            raise SrtValidationError(f"Subtitle {index} has empty text.")

        blocks.append(SrtBlock(index=index, timestamp=timestamp, text=text))

    return blocks


def read_srt(path: Path) -> list[SrtBlock]:
    return parse_srt(path.read_text(encoding="utf-8-sig"))


def write_srt(blocks: list[SrtBlock], path: Path) -> None:
    # Callers convert Chinese characters before writing, per source/translation.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for block in blocks:
            file.write(f"{block.index}\n{block.timestamp}\n{block.text}\n\n")


def validate_translated_srt(
    source_blocks: list[SrtBlock], translated_blocks: list[SrtBlock]
) -> None:
    if len(source_blocks) != len(translated_blocks):
        raise SrtValidationError(
            "Subtitle count mismatch: "
            f"source has {len(source_blocks)}, uploaded file has {len(translated_blocks)}."
        )

    for source, translated in zip(source_blocks, translated_blocks):
        if source.index != translated.index:
            raise SrtValidationError(
                f"Subtitle index mismatch at source #{source.index}: "
                f"uploaded index is #{translated.index}."
            )
        if source.timestamp != translated.timestamp:
            raise SrtValidationError(
                f"Timestamp mismatch at subtitle #{source.index}: "
                f"expected '{source.timestamp}', got '{translated.timestamp}'."
            )


def combine_srt(
    first_blocks: list[SrtBlock], second_blocks: list[SrtBlock], path: Path
) -> None:
    combined = [
        SrtBlock(
            index=first.index,
            timestamp=first.timestamp,
            text=f"{first.text}\n{second.text}",
        )
        for first, second in zip(first_blocks, second_blocks)
    ]
    write_srt(combined, path)


def import_translated_srt(uploaded_content: bytes | str) -> Path:
    if isinstance(uploaded_content, bytes):
        text = uploaded_content.decode("utf-8-sig")
    else:
        text = uploaded_content

    source_blocks = read_srt(WHISPER_SRC_SRT)
    translated_blocks = parse_srt(text)
    validate_translated_srt(source_blocks, translated_blocks)
    if should_convert_source_to_traditional():
        source_blocks = [
            SrtBlock(block.index, block.timestamp, to_traditional_chinese(block.text))
            for block in source_blocks
        ]
    if should_convert_translation_to_traditional():
        translated_blocks = [
            SrtBlock(block.index, block.timestamp, to_traditional_chinese(block.text))
            for block in translated_blocks
        ]

    write_srt(source_blocks, SRC_SRT)
    write_srt(translated_blocks, TRANS_SRT)
    combine_srt(source_blocks, translated_blocks, SRC_TRANS_SRT)
    combine_srt(translated_blocks, source_blocks, TRANS_SRC_SRT)

    AUDIO_SRC_SRT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SRC_SRT, AUDIO_SRC_SRT)
    shutil.copyfile(TRANS_SRT, AUDIO_TRANS_SRT)

    return TRANS_SRT


def merge_manual_subtitles_to_video() -> None:
    from core._7_sub_into_vid import merge_subtitles_to_video

    merge_subtitles_to_video()
