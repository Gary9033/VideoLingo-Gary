"""Optional language analysis that helps place subtitle breaks.

Both parts only read the text; neither changes a character of it.

- Punctuation restoration (japan-opendata/ja-punct-restore-v1, Apache-2.0):
  Whisper often leaves Japanese unpunctuated, so sentence ends are hard to
  see. The model predicts 、。？！ after each piece of the text; we keep the
  predictions as positions in the original text.
  Needs onnxruntime, tokenizers and huggingface_hub; the model (530 MB) is
  downloaded once into the Hugging Face cache.
- GiNZA (spaCy + ja_ginza): bunsetsu spans and dependencies, to tell where a
  modifier would be cut off from the noun it modifies (普通の|ニット).

Each returns None when its packages are missing, so callers can fall back.
"""

from __future__ import annotations

from functools import lru_cache

PUNCT_REPO = "japan-opendata/ja-punct-restore-v1"
PUNCT_LABELS = ("", "、", "。", "？", "！")
EXISTING_PUNCT = set("、。，,？！?!…")
PUNCT_WINDOW = 320  # characters the model sees at once
PUNCT_CONTEXT = 64  # characters on each side whose predictions are discarded

# Dependencies that tie a word to the noun or verb right after it.
MODIFIER_DEPS = {"nmod", "amod", "acl", "det", "nummod", "compound", "advmod"}
GINZA_CHUNK = 1500  # characters per parse; Sudachi refuses very long input


@lru_cache(maxsize=1)
def _punct_model():
    try:
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer
    except ImportError:
        return None
    session = ort.InferenceSession(
        hf_hub_download(PUNCT_REPO, "onnx/model.onnx"),
        providers=["CPUExecutionProvider"],
    )
    tokenizer = Tokenizer.from_file(hf_hub_download(PUNCT_REPO, "tokenizer.json"))
    return session, tokenizer


def restore_punctuation(text: str) -> dict[int, str] | None:
    """Offset in `text` -> the mark the model would put right before it
    (so 6 -> "。" means a period after text[:6]). Marks already in the text
    are left out of the model's input and not repeated."""
    model = _punct_model()
    if model is None:
        return None
    import numpy as np

    session, tokenizer = model
    # The model was trained on text without punctuation.
    kept = [i for i, ch in enumerate(text) if ch not in EXISTING_PUNCT]
    bare = "".join(text[i] for i in kept)
    marks: dict[int, str] = {}
    step = PUNCT_WINDOW - 2 * PUNCT_CONTEXT
    for window_start in range(0, max(len(bare), 1), step):
        lo = max(0, window_start - PUNCT_CONTEXT)
        hi = min(len(bare), window_start + step + PUNCT_CONTEXT)
        chunk = bare[lo:hi]
        if not chunk:
            break
        encoding = tokenizer.encode(chunk, add_special_tokens=True)
        ids = np.array([encoding.ids], dtype=np.int64)
        logits = session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0]
        for (start, end), label in zip(encoding.offsets, logits.argmax(-1)):
            mark = PUNCT_LABELS[int(label)]
            bare_end = lo + end
            if not mark or end <= start:
                continue
            if not (window_start < bare_end <= window_start + step) and bare_end != len(bare):
                continue  # only trust predictions with context on both sides
            original_end = kept[bare_end - 1] + 1
            if original_end < len(text) and text[original_end] in EXISTING_PUNCT:
                continue  # the transcript already has a mark here
            marks[original_end] = mark
    return marks


@lru_cache(maxsize=1)
def _ginza():
    try:
        import ginza
        import spacy

        return spacy.load("ja_ginza"), ginza
    except (ImportError, OSError):
        return None


def ginza_boundaries(text: str) -> dict[str, set[int]] | None:
    """Offsets in `text` where:
    - "bunsetsu": a bunsetsu ends (a phrase boundary GiNZA agrees with);
    - "modifier": the bunsetsu before modifies the one right after it;
    - "sentence": GiNZA ends a sentence."""
    loaded = _ginza()
    if loaded is None:
        return None
    nlp, ginza = loaded
    found = {"bunsetsu": set(), "modifier": set(), "sentence": set()}
    for chunk_start in range(0, len(text), GINZA_CHUNK):
        doc = nlp(text[chunk_start : chunk_start + GINZA_CHUNK])
        for sentence in doc.sents:
            found["sentence"].add(chunk_start + sentence.end_char)
            spans = list(ginza.bunsetu_spans(sentence))
            for span, following in zip(spans, spans[1:] + [None]):
                end = chunk_start + span.end_char
                found["bunsetsu"].add(end)
                if following is None:
                    continue
                for token in span:
                    head = token.head
                    if (
                        token.dep_ in MODIFIER_DEPS
                        and head.i >= following.start
                        and head.i < following.end
                    ):
                        found["modifier"].add(end)
                        break
    return found
