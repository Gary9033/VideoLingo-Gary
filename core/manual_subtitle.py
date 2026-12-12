from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import shutil

from core.utils.chinese_conversion import (
    should_convert_chinese_to_traditional,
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


def _choose_split_index(
    safe_indexes: set[int], start_index: int, current_index: int
) -> int:
    candidates = [
        index for index in safe_indexes if start_index <= index <= current_index
    ]
    if candidates:
        return max(candidates)
    return current_index


def _flush_block(
    blocks: list[tuple[float, float, str]], words: list[dict], joiner: str
) -> None:
    if not words:
        return
    text = joiner.join(word["text"].strip().strip('"') for word in words).strip()
    if should_convert_chinese_to_traditional():
        text = to_traditional_chinese(text)
    if text:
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
        plain = tokens[current_index]["text"].strip('"')
        should_split = (
            token_count >= max_words
            or duration >= max_duration
            or plain.endswith(sentence_end)
        )

        if should_split:
            if plain.endswith(sentence_end):
                split_index = current_index
            else:
                split_index = _choose_split_index(
                    safe_indexes, start_index, current_index
                )
            _flush_block(blocks, tokens[start_index : split_index + 1], joiner)
            start_index = split_index + 1
            current_index = start_index
            continue

        current_index += 1

    if start_index < len(tokens):
        _flush_block(blocks, tokens[start_index:], joiner)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as file:
        for index, (start, end, text) in enumerate(blocks, 1):
            file.write(f"{index}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n")

    return output_path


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
    path.parent.mkdir(parents=True, exist_ok=True)
    convert_chinese = should_convert_chinese_to_traditional()
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for block in blocks:
            text = (
                to_traditional_chinese(block.text)
                if convert_chinese
                else block.text
            )
            file.write(f"{block.index}\n{block.timestamp}\n{text}\n\n")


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
    if should_convert_chinese_to_traditional():
        source_blocks = [
            SrtBlock(block.index, block.timestamp, to_traditional_chinese(block.text))
            for block in source_blocks
        ]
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
