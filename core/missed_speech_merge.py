"""Improve the lines heard in a subtitle gap with hearings of more audio.

The missed-speech scan first listens to the gap alone. Whisper then often
mishears sung words, or hears nothing, for want of the words around them. With
a few more seconds on both sides it does better on the whole, but not on every
line, and it cuts words at the edges of the gap. So the lines of the first
hearing stay unless there is good reason to change them:

- A line is replaced only if two hearings with different margins agree on
  another wording, by at least two characters, not merely a shortened one, and
  Whisper was at least as sure of it.
- Lines are added only where the first hearing has nothing, and only if both
  hearings have them.

Checked against the lyrics of five songs in two street-live videos, each with
two separate vocal separations: no line that was right got lost.
"""

import unicodedata
from dataclasses import dataclass, field

MARGINS = (3, 6)  # seconds of audio added on both sides of the gap
REACH = 3  # seconds a word's time may differ between hearings
SAME_PHRASE = 0.5  # errors per character up to which a place is the same phrase
MIN_LENGTH = 0.7  # a replacement has at least this share of the line's length
MIN_CHANGE = 2  # characters; smaller differences are as often wrong as right
ADD_ERRORS = 0.2  # errors per character allowed between hearings of a new line
MIN_ADD_CHARS = 3
MIN_ADD_CUT_CHARS = 5  # for a new line that the edge of the gap cuts off
MIN_ADD_SECONDS = 0.3


@dataclass
class Word:
    start: float
    end: float
    text: str
    probability: float
    segment: object  # the Whisper segment the word is from


@dataclass
class Line:
    start: float
    end: float
    text: str
    probability: float = 0.0  # mean of its words
    segment: object = None
    fixed: bool = False  # never replaced
    suspect: bool = False  # perhaps made up: what was really said may be shorter
    replaces: list = field(default_factory=list)  # lines of the first hearing


def plain(text):
    """Only letters and digits, so that spaces and punctuation do not count."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def _distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            new.append(min(row[j - 1] + (x != y), row[j] + 1, new[-1] + 1))
        row = new
    return row[-1]


def _locate(text, words):
    """(errors, first, end): the run of words most like text."""
    chars = [(c, i) for i, word in enumerate(words) for c in plain(word.text)]
    row = [(0, j) for j in range(len(chars) + 1)]
    for i, x in enumerate(text, 1):
        new = [(i, 0)]
        for j, (y, _) in enumerate(chars, 1):
            new.append(min(
                (row[j - 1][0] + (x != y), row[j - 1][1]),
                (row[j][0] + 1, row[j][1]),
                (new[-1][0] + 1, new[-1][1]),
            ))
        row = new
    end = min(range(len(row)), key=lambda j: row[j][0])
    errors, begin = row[end]
    if end <= begin:
        return len(text), 0, 0
    return errors, chars[begin][1], chars[end - 1][1] + 1


def _near(words, start, end):
    return [w for w in words if w.end > start - REACH and w.start < end + REACH]


def _middle(word):
    return (word.start + word.end) / 2


def _joined(words):
    return "".join(word.text for word in words)


def _mean_probability(words):
    return sum(word.probability for word in words) / len(words)


def _agrees(text, words, errors_per_char):
    return bool(words) and _locate(text, words)[0] <= errors_per_char * len(text)


def _without_neighbours(words, first, end, before, after):
    """Narrow words[first:end] to what the subtitle before the gap does not
    end with and the one after it does not begin with."""
    for k in range(first, end):
        head = plain(_joined(words[k:k + 12]))
        if after and len(head) >= 3 and after.startswith(head[:min(len(after), 4)]):
            end = k
            break
    for k in range(end, first, -1):
        tail = plain(_joined(words[max(0, k - 12):k]))
        if before and len(tail) >= 3 and before.endswith(tail[-min(len(tail), len(before), 4):]):
            first = k
            break
    return first, end


def merge(lines, listen, window, before, after, clean, has_speech, trusted=lambda word: True):
    """Return the lines to use for one window of a gap, in time order.

    lines: what was heard in the window alone.
    listen(margin): the Words heard with that many seconds more on both sides.
    window: its (start, end). before, after: the text of the subtitles next to
    it, or "". clean(text): the text as it goes into the SRT.
    has_speech(start, end): whether there is a voice in that time.
    trusted(word): False for words that can confirm a line but not change or
    add one, such as a closing phrase in the middle of the video.
    """
    words = [w for w in listen(MARGINS[0]) if plain(w.text)]
    if not words:
        return list(lines)
    second = None

    def confirmed(text, start, end, errors_per_char):
        nonlocal second
        if second is None:
            second = [w for w in listen(MARGINS[1]) if plain(w.text)]
        return _agrees(plain(text), _near(second, start, end), errors_per_char)

    def line_of(run, replaces=()):
        return Line(
            max(window[0], run[0].start), min(window[1], run[-1].end),
            clean(_joined(run)), _mean_probability(run), run[0].segment, replaces=list(replaces),
        )

    position = {id(word): i for i, word in enumerate(words)}
    used = set()
    result = []
    for line in lines:
        wanted = plain(line.text)
        during = [w for w in words if line.start <= _middle(w) < line.end]
        nearby = _near(words, line.start, line.end)
        errors, first, end = _locate(wanted, nearby)
        run = nearby[first:end]
        if not line.fixed and wanted and errors == 0:
            used.update(position[id(w)] for w in run)
            result.append(line)
            continue
        if not run or errors > SAME_PHRASE * len(wanted):
            run = during
        new = plain(clean(_joined(run)))
        if (
            not line.fixed
            and run
            and all(map(trusted, run))
            and len(new) >= (MIN_ADD_CHARS if line.suspect else MIN_LENGTH * len(wanted))
            and new not in wanted
            and _distance(new, wanted) >= MIN_CHANGE
            and _mean_probability(run) >= line.probability
            and confirmed(new, run[0].start, run[-1].end, 0)
        ):
            pieces = {}
            for word in run:
                pieces.setdefault(id(word.segment), []).append(word)
            result += [
                piece for piece in (line_of(p, [line]) for p in pieces.values())
                if plain(piece.text) and piece.end > piece.start
            ] or [line]
        else:
            result.append(line)
        used.update(position[id(w)] for w in [*run, *during])

    # Runs of words, one segment each, that no line of the first hearing has.
    runs = []
    for i, word in enumerate(words):
        if i in used or not trusted(word) or not window[0] <= _middle(word) < window[1]:
            continue
        if runs and runs[-1][-1] == i - 1 and words[i - 1].segment is word.segment:
            runs[-1].append(i)
        else:
            runs.append([i])
    before, after = plain(before), plain(after)
    for indexes in runs:
        first, end = _without_neighbours(words, indexes[0], indexes[-1] + 1, before, after)
        if first >= end:
            continue
        line = line_of(words[first:end])
        new = plain(line.text)
        cut = (
            first > 0 and words[first - 1].segment is words[first].segment
            and words[first - 1].start < window[0]
        ) or (
            end < len(words) and words[end].segment is words[end - 1].segment
            and words[end].end > window[1]
        )
        if len(new) < (MIN_ADD_CUT_CHARS if cut else MIN_ADD_CHARS) or len(set(new)) < 3:
            continue
        if line.end - line.start < MIN_ADD_SECONDS or not has_speech(line.start, line.end):
            continue
        if new in before or new in after or any(
            new in plain(other.text) and other.start < line.end + REACH and other.end > line.start - REACH
            for other in result
        ):
            continue
        if confirmed(new, line.start, line.end, ADD_ERRORS):
            result.append(line)
    return sorted(result, key=lambda line: (line.start, line.end))
