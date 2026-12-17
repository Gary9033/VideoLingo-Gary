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
BURN_SRC_SRT = Path("output/log/src_burn.srt")  # the source line as burned in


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


# Subtitle segmentation, following the professional rules used by Netflix's
# Timed Text Style Guides and subtitle editors (Subtitle Edit, Aegisub).
#
# Every place between two tokens gets a score for ending a subtitle there:
# high for a sentence end, a clause end or a pause, low or negative for a
# cut that splits a word, a set phrase (かもしれない, と思う) or a particle
# from its word. Dynamic programming then picks the cuts with the best total
# over the whole transcript, so fixing one line never quietly breaks the
# next. Each subtitle also pays for its length: ideally 18-26 characters and
# 2-5 s on screen (Japanese), never more than 30 characters or 6 s.

SENTENCE_PUNCT = ("。", "？", "！", "…", ".", "?", "!")
CLAUSE_PUNCT = ("、", "，", ",", "；", ";", "：", ":")

# What a cut is worth, by the place it falls.
SCORE_SENTENCE = 10.0  # ね, ます, でした, 。
SCORE_CLAUSE = 6.0  # て, けど, から, 、
SCORE_PHRASE = 3.0  # any other bunsetsu end
SCORE_MODIFIER = 0.0  # ブルーの|デニム: a modifier left without its noun
SCORE_PARTICLE = -6.0  # a particle, auxiliary or suffix split from its word
SCORE_SET_PHRASE = -10.0  # かも|しれない, 厳選|して, と|思う
SCORE_COMPOUND = -15.0  # 開き|具合, 襟付き|バージョン
SCORE_IN_WORD = -15.0  # inside a word
BONUS_PAUSE = 5.0  # the speaker paused here
# Optional language analysis (core.subtitle_nlp), each switched on its own.
# Restored 。？！ mark sentence ends, 、 clause ends. On three videos (solo
# talk, interview, live show) it cut wrong cuts on held-out stretches from
# 35% to 23% (F1 0.63 -> 0.75). Falls back to the rules alone when
# onnxruntime or the model is missing.
NLP_PUNCTUATION = True
NLP_PUNCT_DEMOTE = False  # a rule-guessed sentence end without a restored mark
#                           counts as a phrase end only
# GiNZA bunsetsu and modifier relations: no gain over punctuation on the
# held-out stretches (16 wrong cuts vs 15), and it needs spaCy 3.8.21 /
# thinc 10, so it stays off.
NLP_GINZA = False
SCORE_GINZA_MODIFIER = -8.0  # the bunsetsu before modifies the one after
BONUS_LONG_PAUSE = 8.0

# What each subtitle costs, by its size.
# Makes the cutter keep lines together unless a cut earns it. Tuned on two
# hand-segmented stretches: 7 gave the fewest wrong cuts and the fewest lines
# under 2 s (5: 19.5% under 2 s; 7: 11%).
PIECE_COST = 7.0
BONUS_IDEAL = 2.0  # inside the ideal characters and seconds
PENALTY_LONG = -1.0  # past the ideal size, inside the hard limits
PENALTY_FEW_CHARS = -3.0  # under MIN_CHARS
PENALTY_UNDER_1S = -5.0
PENALTY_UNDER_2S = -1.0

# (ideal shortest, ideal longest, hard limit) in characters.
LINE_CHARS = {"ja": (18, 26, 30), "zh": (16, 28, 32)}
LINE_CHARS_SPACED = (40, 70, 84)
IDEAL_SECONDS = (2.0, 5.0)
MAX_DURATION = 6.0
# A line may run past MAX_DURATION only when it holds no proper cut at all:
# every place inside it falls within a word or before a particle, suffix or
# auxiliary (神様がいるな…ら, 6.2 s, sung), or is a weak cut (no mark, no gap)
# leaving a head under MIN_CHARS shown under MIN_DISPLAY
# (もしも|思い出せなくなっても). Such a line
# cannot be split well, so it stays whole; any line with a proper cut keeps
# the 6 s limit as before. MAX_DURATION_HARD bounds even an unbreakable line.
MAX_DURATION_HARD = 12.0
HELD_NOTE_MAX = 3.0  # longest held note before a particle; longer is silence
MIN_CHARS = 6
READING_CPS = {"ja": 4.0, "zh": 5.0}
READING_CPS_SPACED = 17.0
LINGER = 1.0  # most a subtitle stays past its speech so it can be read

# Nouns that only finish the clause before them (着ること, 合わせるため).
FORMAL_NOUNS = (
    "こと", "事", "もの", "物", "ため", "為", "わけ", "訳", "はず", "ところ", "所",
    "よう", "様", "ほう", "方", "とき", "時", "つもり", "まま",
)
# と思う, という; について, によって, に対して.
QUOTE_VERBS = ("思う", "言う", "いう", "考える", "感じる")
CASE_VERBS = ("つく", "とる", "よる", "対する", "関する", "おく")
# Words that open a new sentence after a plain ending (かっこいい|何この);
# a conjunction (かつ, また) only opens a clause.
SENTENCE_OPENERS = ("感動詞", "代名詞", "連体詞")
# Spoken adjectives that only intensify the next one (すごい細かい).
INTENSIFIERS = ("すごい", "凄い", "すっごい", "ものすごい", "物凄い")

# A token's end runs on through any silence after it (WhisperX joins each
# character to the next), so a pause shows up as an over-long token as well
# as a gap. TYPICAL_TOKEN is the most a token takes when nobody pauses.
TYPICAL_TOKEN = 0.6
PAUSE_BREAK = 0.8  # a long pause
MIN_PAUSE = 0.25  # a pause; it also confirms a plain sentence end


def _pause_after(tokens: list[dict], index: int) -> float:
    token = tokens[index]
    gap = tokens[index + 1]["start"] - token["end"] if index + 1 < len(tokens) else 0.0
    stretch = token["end"] - token["start"] - TYPICAL_TOKEN
    return max(gap, 0.0) + max(stretch, 0.0)


def _set_phrase(morpheme, following_morpheme) -> bool:
    """True when the two morphemes belong to one set phrase."""
    pos = morpheme.part_of_speech()
    following = following_morpheme.part_of_speech()
    surface = morpheme.surface()
    next_surface = following_morpheme.surface()
    next_base = following_morpheme.dictionary_form()
    if following[0] in ("動詞", "形容詞") and following[1] == "非自立可能":
        return True  # 厳選|して, 見て|ください, しても|いい, こと が|できる
    if next_surface in FORMAL_NOUNS and (
        pos[0] in ("動詞", "形容詞", "助動詞") or surface == "の"
    ):
        return True  # 着る|こと, 合わせる|ため, デニムの|方が
    if surface in ("と", "って") and next_base in QUOTE_VERBS:
        return True  # と|思います, と|いう
    if surface == "に" and next_base in CASE_VERBS:
        return True  # に|ついて
    if surface == "も" and next_surface.startswith(("しれ", "知れ")):
        return True  # かも|しれない
    return False


def _compound(morpheme, following_morpheme) -> bool:
    """True when the two morphemes make one word (開き具合, 襟付きバージョン)."""
    pos = morpheme.part_of_speech()
    following = following_morpheme.part_of_speech()
    if pos[0] == "接頭辞":
        return True  # ご|紹介
    if following[0] != "名詞":
        return False
    if pos[0] == "名詞" and pos[1] != "数詞":
        return True  # 襟付き|バージョン, ネイビー|清潔感 (unless a pause)
    return pos[0] == "動詞" and pos[5].startswith("連用形")  # 開き|具合


def _ja_cut_scores(
    text: str, inflections: set[int] | None = None
) -> dict[int, tuple[float, bool]]:
    """Character offset after each morpheme -> (score, needs a pause).

    inflections, when given, collects the offsets followed by an auxiliary
    (はじめ|まして, 楽しかっ|た).
    """
    try:
        from sudachipy import dictionary, tokenizer
    except ImportError as exc:
        raise RuntimeError(
            "Japanese word segmentation requires SudachiPy and SudachiDict-core. "
            "Run: pip install SudachiPy SudachiDict-core"
        ) from exc
    morphemes = list(
        dictionary.Dictionary().create().tokenize(text, tokenizer.Tokenizer.SplitMode.C)
    )

    def polite_end(k: int) -> bool:
        pos = morphemes[k].part_of_speech()
        base = morphemes[k].dictionary_form()
        previous = morphemes[k - 1].dictionary_form() if k else ""
        return pos[0] == "助動詞" and not pos[5].startswith(("連用形", "仮定形")) and (
            base in ("ます", "です") or (base == "た" and previous in ("ます", "です"))
        )  # します, しましょう, でした

    scores: dict[int, tuple[float, bool]] = {}
    for k, morpheme in enumerate(morphemes):
        end = morpheme.end()
        if k + 1 == len(morphemes):
            scores[end] = (SCORE_SENTENCE, False)
            break
        pos = morpheme.part_of_speech()
        following_morpheme = morphemes[k + 1]
        following = following_morpheme.part_of_speech()
        if inflections is not None and following[0] == "助動詞":
            inflections.add(end)
        surface = morpheme.surface()
        # ね, よ, か, ます, ください
        sentence_end = pos[1] == "終助詞" or polite_end(k) or pos[5].startswith("命令形")
        plain_end = pos[0] in ("助動詞", "動詞", "形容詞") and pos[5].startswith(
            ("終止形", "連体形")
        )
        if surface.endswith(SENTENCE_PUNCT):
            scores[end] = (SCORE_SENTENCE, False)
        elif surface.endswith(CLAUSE_PUNCT):
            scores[end] = (SCORE_CLAUSE, False)
        elif following[0] == "補助記号" or following[1] == "終助詞":
            scores[end] = (SCORE_PARTICLE, False)  # 。 or よね stays attached
        elif following[0] == "助詞" and following_morpheme.surface().startswith(("って", "と")):
            scores[end] = (SCORE_SET_PHRASE, False)  # かっこいいな|って思う
        elif following[1] == "接続助詞" or following[0] == "接尾辞" or (
            following[1] == "助動詞語幹"
            and following_morpheme.surface() == "そう"
            and pos[5].startswith(("語幹", "連用形"))
        ):
            scores[end] = (SCORE_PARTICLE, False)  # ます|けど, 一|つ, 弱|そう, 消え|そう
        elif sentence_end:
            scores[end] = (SCORE_SENTENCE, False)  # ね|では: a new sentence
        elif plain_end and following_morpheme.surface() == "で" and k + 2 < len(
            morphemes
        ) and morphemes[k + 2].surface() == "は":
            scores[end] = (SCORE_SENTENCE, False)  # 思う|では次
        elif following[0] in ("助詞", "助動詞"):
            scores[end] = (SCORE_PARTICLE, False)
        elif _set_phrase(morpheme, following_morpheme):
            scores[end] = (SCORE_SET_PHRASE, False)
        elif plain_end and (
            following[0] in SENTENCE_OPENERS
            or (
                pos[0] == "形容詞"
                and following[0] == "形容詞"
                and morpheme.dictionary_form() not in INTENSIFIERS
            )
        ):
            scores[end] = (SCORE_SENTENCE, False)  # かっこいい|何この, かっこいい|おしゃれ
        elif plain_end and following[0] == "名詞":
            # 一番暗い|色 modifies the noun; 絶妙すぎる|今まで ends a sentence,
            # but without punctuation or a pause the two look the same, and
            # cutting a modifier from its noun is the worse mistake.
            scores[end] = (SCORE_MODIFIER, False)
        elif plain_end and following[0] != "接続詞":
            # Plain endings also open noun clauses (見つけたニット): only a
            # pause after them makes them a sentence end.
            scores[end] = (SCORE_SENTENCE, True)
        elif pos[1] == "接続助詞" or following[0] == "接続詞":  # て, けど, から; |かつ
            scores[end] = (SCORE_CLAUSE, False)
        elif pos[0] == "助動詞" and surface == "で" and pos[5].startswith("連用形"):
            scores[end] = (SCORE_CLAUSE, False)  # おすすめで|もう一つ
        elif pos[0] in ("名詞", "代名詞") and following[0] in SENTENCE_OPENERS:
            scores[end] = (SCORE_CLAUSE, False)  # 見える感じ|これが
        elif _compound(morpheme, following_morpheme):
            scores[end] = (SCORE_COMPOUND, True)
        elif surface == "の" and pos[1] == "格助詞":
            scores[end] = (SCORE_MODIFIER, False)
        else:
            scores[end] = (SCORE_PHRASE, False)
    return scores


def _zh_cut_scores(text: str) -> dict[int, tuple[float, bool]]:
    try:
        import jieba.posseg as pseg
    except ImportError as exc:
        raise RuntimeError(
            "Chinese word segmentation requires jieba. Run: pip install jieba"
        ) from exc
    words = [(pair.word, pair.flag) for pair in pseg.cut(text)]
    scores: dict[int, tuple[float, bool]] = {}
    position = 0
    for k, (word, flag) in enumerate(words):
        position += len(word)
        following_word, following_flag = words[k + 1] if k + 1 < len(words) else ("", "")
        if not following_word or word.endswith(SENTENCE_PUNCT):
            scores[position] = (SCORE_SENTENCE, False)
        elif word.endswith(CLAUSE_PUNCT):
            scores[position] = (SCORE_CLAUSE, False)
        elif following_flag.startswith("u") or following_flag == "y" or not following_word[0].isalnum():
            scores[position] = (SCORE_PARTICLE, False)  # 的, 了, 嗎 and punctuation stay
        elif flag == "y":  # 嗎, 呢, 吧 end a sentence; 啊 may sit mid-sentence
            scores[position] = (SCORE_SENTENCE, word not in ("吗", "嗎", "呢", "吧", "嘛"))
        else:
            scores[position] = (SCORE_PHRASE, False)
    return scores


def _nlp_features(text: str, punctuation: bool, ginza: bool) -> dict:
    features = {}
    if punctuation or ginza:
        from core import subtitle_nlp

        if punctuation:
            features["punct"] = subtitle_nlp.restore_punctuation(text)
        if ginza:
            features["ginza"] = subtitle_nlp.ginza_boundaries(text)
    return {key: value for key, value in features.items() if value is not None}


def _apply_nlp(score: float, position: int, features: dict, rule_sentence: bool) -> float:
    if score <= SCORE_IN_WORD:
        return score
    mark = features["punct"].get(position) if "punct" in features else None
    if mark in ("。", "？", "！"):
        score = max(score, SCORE_SENTENCE)
    elif mark == "、":
        score = max(score, SCORE_CLAUSE)
    elif "punct" in features and NLP_PUNCT_DEMOTE and rule_sentence:
        score = SCORE_PHRASE
    if "ginza" in features and score < SCORE_SENTENCE:
        ginza = features["ginza"]
        if position not in ginza["bunsetsu"]:
            score = min(score, SCORE_PARTICLE)
        elif position in ginza["modifier"]:
            score = min(score, SCORE_GINZA_MODIFIER)
    return score


def _cut_scores(
    tokens: list[dict],
    language: str,
    joiner: str,
    punctuation: bool | None = None,
    ginza: bool | None = None,
) -> list[float]:
    """Score for ending a subtitle after each token."""
    texts = [token["text"].strip().strip('"') for token in tokens]
    inflections: set[int] = set()  # offsets before an auxiliary (ja)
    ends: list[int] = []  # character offset after each token
    if joiner != "" or language not in ("ja", "zh"):
        scores = [
            SCORE_SENTENCE if text.endswith(SENTENCE_PUNCT)
            else SCORE_CLAUSE if text.endswith(CLAUSE_PUNCT)
            else SCORE_PHRASE
            for text in texts
        ]
    else:
        full_text = "".join(texts)
        by_end = (
            _ja_cut_scores(full_text, inflections)
            if language == "ja"
            else _zh_cut_scores(full_text)
        )
        features = (
            _nlp_features(
                full_text,
                NLP_PUNCTUATION if punctuation is None else punctuation,
                NLP_GINZA if ginza is None else ginza,
            )
            if language == "ja"
            else {}
        )
        scores, position = [], 0
        for index, text in enumerate(texts):
            position += len(text)
            ends.append(position)
            score, needs_pause = by_end.get(position, (SCORE_IN_WORD, False))
            if needs_pause and _pause_after(tokens, index) < MIN_PAUSE:
                score = SCORE_PHRASE if score == SCORE_SENTENCE else score
            elif needs_pause and score == SCORE_COMPOUND:
                score = SCORE_PHRASE  # a pause between two nouns: ネイビー|清潔感
            if features:
                rule_sentence = score == SCORE_SENTENCE and not text.endswith(SENTENCE_PUNCT)
                score = _apply_nlp(score, position, features, rule_sentence)
            scores.append(score)
    for index in range(len(tokens) - 1):
        if scores[index] > SCORE_IN_WORD:
            # Before a particle, suffix or auxiliary (神|様, 微笑ま|ない,
            # なくなっ|て) a stretched token is a held note, not a pause: only
            # a real gap to the next token counts there. A set phrase (-10)
            # joins two words and may hold a real pause (挟んで|忘れない),
            # so it keeps the stretch as before. A note is held for at most
            # HELD_NOTE_MAX: a longer stretch is silence, and what follows
            # may be said apart (下下 ... 6 s ... 下!), unless it is a mark or
            # an inflection, which cannot stand alone (楽しかっ ... 8 s ... た).
            pause = _pause_after(tokens, index)
            gap = max(tokens[index + 1]["start"] - tokens[index]["end"], 0.0)
            if scores[index] == SCORE_PARTICLE and (
                pause - gap < HELD_NOTE_MAX
                or not any(char.isalnum() for char in texts[index + 1])
                or (ends and ends[index] in inflections)
            ):
                pause = gap
            if pause >= PAUSE_BREAK:
                scores[index] += BONUS_LONG_PAUSE
            elif pause >= MIN_PAUSE:
                scores[index] += BONUS_PAUSE
    if scores:
        scores[-1] = max(scores[-1], SCORE_SENTENCE)
    return scores


def _segment(
    tokens: list[dict],
    scores: list[float],
    joiner: str,
    line_chars: tuple[int, int, int],
) -> list[tuple[int, int]]:
    """Cuts with the best total score over the whole transcript."""
    texts = [token["text"].strip().strip('"') for token in tokens]
    ideal_short, ideal_long, hard_limit = line_chars
    sep = len(joiner)

    def piece_score(first: int, last: int, chars: int) -> float:
        seconds = tokens[last]["end"] - tokens[first]["start"]
        score = scores[last] - PIECE_COST
        if ideal_short <= chars <= ideal_long and IDEAL_SECONDS[0] <= seconds <= IDEAL_SECONDS[1]:
            score += BONUS_IDEAL
        elif chars > ideal_long or seconds > IDEAL_SECONDS[1]:
            score += PENALTY_LONG
        if chars < MIN_CHARS:
            score += PENALTY_FEW_CHARS
        # A short line may stay up into the silence after it (polish_timing).
        on_screen = seconds + min(_pause_after(tokens, last), LINGER)
        if on_screen < 1.0:
            score += PENALTY_UNDER_1S
        elif on_screen < IDEAL_SECONDS[0]:
            score += PENALTY_UNDER_2S
        return score

    def fragment(first: int, last: int) -> bool:
        """Too small to stand as a line (もしも, 0.9 s): no proper cut leaves one."""
        chars = sum(len(text) for text in texts[first : last + 1]) + sep * (last - first)
        return chars < MIN_CHARS and tokens[last]["end"] - tokens[first]["start"] < MIN_DISPLAY

    count = len(tokens)
    best = [float("-inf")] * (count + 1)  # best[i]: tokens[:i] cut into subtitles
    back = [0] * (count + 1)
    best[0] = 0.0
    for last in range(count):
        chars = -sep
        # A proper cut inside tokens[first:last + 1] makes the line breakable,
        # unless it is a weak one (no mark, no gap) leaving only a fragment at
        # the head (もしも|思い出せなくなっても). Heads grow as first falls, so
        # the rightmost weak cut decides.
        strong = False
        weak = None
        for first in range(last, -1, -1):
            chars += len(texts[first]) + sep
            if first < last and scores[first] > SCORE_PARTICLE:
                gap = tokens[first + 1]["start"] - tokens[first]["end"]
                if scores[first] >= SCORE_CLAUSE or gap >= MIN_PAUSE:
                    strong = True
                elif weak is None:
                    weak = first
            breakable = strong or (weak is not None and not fragment(first, weak))
            seconds = tokens[last]["end"] - tokens[first]["start"]
            # A short line (under 2 s) over the limit only through a held
            # closing particle or auxiliary (寒くて手が動かないんだ, 1.2 s, then
            # よ held 6.3 s) stays whole rather than leave the particle alone.
            held_tail = (
                first < last
                and scores[last - 1] <= SCORE_PARTICLE
                and tokens[last - 1]["end"] - tokens[first]["start"] <= IDEAL_SECONDS[0]
            )
            too_big = chars > hard_limit or seconds > MAX_DURATION_HARD or (
                seconds > MAX_DURATION and breakable and not held_tail
            )
            if too_big and first < last:
                break
            if best[first] == float("-inf"):
                continue
            if seconds > MAX_DURATION and first < last and (
                # A line kept whole past the limit must be a whole unit
                # itself, not begin or end inside a word (撮っ|ていいですか?).
                (first > 0 and scores[first - 1] <= SCORE_PARTICLE)
                or (last + 1 < count and scores[last] <= SCORE_PARTICLE)
                # Over the limit only through a closing mark that absorbed
                # the silence after it (嘘ですか + an 8.6 s "?"): cut the mark
                # off as before; _flush_block puts it back on this line.
                or (
                    not any(char.isalnum() for char in texts[last])
                    and tokens[last - 1]["end"] - tokens[first]["start"] <= MAX_DURATION
                )
            ):
                continue
            total = best[first] + piece_score(first, last, chars)
            if total > best[last + 1]:
                best[last + 1], back[last + 1] = total, first

    pieces: list[tuple[int, int]] = []
    end = count
    while end > 0:
        first = back[end]
        pieces.append((first, end - 1))
        end = first
    return pieces[::-1]


MIN_DISPLAY = 1.0  # shortest time a subtitle stays on screen
GAP_FILL = 1.0  # shorter blanks between subtitles are closed (no flicker)


def _reading_cps() -> float:
    language = _source_language()
    if _source_joiner() == "" and language in READING_CPS:
        return READING_CPS[language]
    return READING_CPS_SPACED


def polish_timing(
    blocks: list[tuple[float, float, str]],
) -> list[tuple[float, float, str]]:
    """Keep each subtitle up long enough to read and remove flicker between
    neighbours, never letting one subtitle run into the next."""
    cps = _reading_cps()
    ordered = sorted(blocks, key=lambda block: block[0])
    polished = []
    for i, (start, end, text) in enumerate(ordered):
        following = ordered[i + 1][0] if i + 1 < len(ordered) else None
        if following is not None and end > following:
            end = following
        wanted = min(max(IDEAL_SECONDS[0], len(text) / cps), MAX_DURATION)
        if end - start < wanted:
            end = min(start + wanted, max(end + LINGER, start + MIN_DISPLAY))
            if following is not None:
                end = min(end, following)
        if following is not None and 0 < following - end < GAP_FILL and following - start <= MAX_DURATION:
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
    joiner = _source_joiner()
    language = _source_language()
    line_chars = LINE_CHARS.get(language, LINE_CHARS_SPACED) if joiner == "" else LINE_CHARS_SPACED
    scores = _cut_scores(tokens, language, joiner)

    blocks: list[tuple[float, float, str]] = []
    for first, last in _segment(tokens, scores, joiner, line_chars):
        _flush_block(blocks, tokens[first : last + 1], joiner)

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


# Japanese subtitle convention for the source line burned into the video:
# no 。 or 、 at the end of a line, a 。 inside a line becomes a full-width
# space, ？ and ！ stay (full-width). Marks Whisper left out are restored
# first. src.srt itself, used for downloads and dubbing, is not changed.
BURN_STYLE = True
LINE_END_MARKS = "。、，,."


def _subtitle_convention(line: str) -> str:
    styled = line.replace("?", "？").replace("!", "！").strip()
    while styled and styled[-1] in LINE_END_MARKS:
        styled = styled[:-1]
    styled = styled.replace("。", "\u3000")
    while "\u3000\u3000" in styled:
        styled = styled.replace("\u3000\u3000", "\u3000")
    return styled.strip(" \u3000") or line


def burn_style_texts(texts: list[str]) -> list[str]:
    """The source lines as they should look burned into the video."""
    if not BURN_STYLE or _source_language() != "ja":
        return list(texts)
    from core import subtitle_nlp

    marks = subtitle_nlp.restore_punctuation("".join(texts)) or {}
    styled, offset = [], 0
    for text in texts:
        with_marks = "".join(
            char + marks.get(offset + i + 1, "") for i, char in enumerate(text)
        )
        offset += len(text)
        styled.append("\n".join(_subtitle_convention(line) for line in with_marks.split("\n")))
    return styled


def write_burn_source_srt(source: Path = SRC_SRT, path: Path = BURN_SRC_SRT) -> Path:
    blocks = read_srt(source)
    texts = burn_style_texts([block.text for block in blocks])
    write_srt(
        [SrtBlock(block.index, block.timestamp, text) for block, text in zip(blocks, texts)],
        path,
    )
    return path


def merge_manual_subtitles_to_video() -> None:
    from core._7_sub_into_vid import merge_subtitles_to_video

    merge_subtitles_to_video()
