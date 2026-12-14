"""J-pop inspired look for the Streamlit UI.

Palette (a series of CD singles, one colour per step):
    paper  #EEF0EA  page background, with a faint print dot grid
    card   #F8F9F4  step panels
    ink    #1C1F3A  text, outlines, hero
    obi    #FF6B2C  step 1, CD obi-strip orange, primary accent
    cobalt #2E4BF0  step 2, links, focus ring
    pink   #F2559A  step 3
"""

import html
from contextlib import contextmanager
import re

import streamlit as st

THEME_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Dela+Gothic+One&family=Noto+Sans+TC:wght@400;500;700;900&display=swap');
:root {
    --vl-paper: #EEF0EA;
    --vl-card: #F8F9F4;
    --vl-ink: #1C1F3A;
    --vl-muted: #545869;
    --vl-obi: #FF6B2C;
    --vl-cobalt: #2E4BF0;
    --vl-pink: #F2559A;
    --vl-line: #C9CEC0;
    --vl-display: 'Dela Gothic One', 'Noto Sans TC', sans-serif;
    --vl-body: 'Noto Sans TC', 'Noto Sans JP', sans-serif;
}

.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea,
.stApp button, .stApp li, .stApp h1, .stApp h2, .stApp h3, .stApp h4 {
    font-family: var(--vl-body);
}
.stApp h1, .stApp h2, .stApp h3 { font-weight: 900; color: var(--vl-ink); }
.stApp a { color: var(--vl-cobalt); }

/* ── Page: wide but capped, faint printed dot grid ── */
.stApp {
    background-color: var(--vl-paper);
    background-image: radial-gradient(#D5DACD 1px, transparent 1.3px);
    background-size: 22px 22px;
}
/* The fixed app header is 3.75rem tall: start the page below it so the
   sidebar-expand arrow sits on paper, not on top of the dark hero. */
.stMainBlockContainer {
    max-width: 1440px;
    padding-top: 4.5rem;
    padding-bottom: 4rem;
}

/* ── Sidebar open/close arrows: ink pill, obi orange on hover ── */
[data-testid="stExpandSidebarButton"],
[data-testid="stSidebarCollapseButton"] button {
    width: 2.5rem;
    height: 2.5rem;
    border-radius: 999px;
    background: var(--vl-ink);
    display: inline-flex;
    align-items: center;
    justify-content: center;
}
[data-testid="stExpandSidebarButton"] [data-testid="stIconMaterial"],
[data-testid="stSidebarCollapseButton"] [data-testid="stIconMaterial"] {
    color: var(--vl-paper);
}
[data-testid="stExpandSidebarButton"]:hover,
[data-testid="stSidebarCollapseButton"] button:hover { background: var(--vl-obi); }
/* Subtitle style preview: a framed screen, orange bar marks the subtitle zone */
.st-key-vl_sub_preview [data-testid="stImage"] img {
    border: 4px solid var(--vl-ink);
    border-bottom-width: 10px;
    border-bottom-color: var(--vl-obi);
    border-radius: 8px;
    background: var(--vl-ink);
}
[data-testid="stExpandSidebarButton"]:hover [data-testid="stIconMaterial"],
[data-testid="stSidebarCollapseButton"] button:hover [data-testid="stIconMaterial"] {
    color: var(--vl-ink);
}

/* ── Hero ─────────────────────────────────────────── */
.vl-hero {
    position: relative;
    display: flex;
    align-items: stretch;
    margin: 0 0 1rem;
    background: var(--vl-ink);
    color: var(--vl-paper);
    border-radius: 8px;
    overflow: hidden;
}
.vl-hero::before {
    content: "";
    position: absolute;
    inset: 0;
    background-image: radial-gradient(#4A50A0 1.6px, transparent 1.9px);
    background-size: 12px 12px;
    -webkit-mask-image: linear-gradient(100deg, transparent 35%, #000 95%);
    mask-image: linear-gradient(100deg, transparent 35%, #000 95%);
    pointer-events: none;
}
.vl-hero-main {
    position: relative;
    flex: 1 1 auto;
    min-width: 0;
    padding: 2rem 2.25rem;
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: 1rem 2.5rem;
}
.vl-wordmark {
    font-family: var(--vl-display);
    font-size: clamp(2.6rem, 5vw, 4.2rem);
    line-height: 1;
    letter-spacing: -0.01em;
    color: var(--vl-paper);
}
.stApp .vl-tagline {
    margin: 0;
    max-width: 30em;
    font-size: 1.05rem;
    line-height: 1.7;
    color: #FFFFFF;
}
.vl-stripes { flex: 0 0 auto; display: flex; }
.vl-stripes span { width: 10px; }
.vl-stripes span:nth-child(1) { background: var(--vl-pink); }
.vl-stripes span:nth-child(2) { background: var(--vl-cobalt); }
.vl-obi {
    flex: 0 0 64px;
    writing-mode: vertical-rl;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 1rem 0;
    background: var(--vl-obi);
    color: var(--vl-ink);
    font-weight: 900;
    font-size: 1.05rem;
    letter-spacing: 0.25em;
}

/* ── Step headers: a coloured sticker per step ──── */
.vl-step {
    --vl-step: var(--vl-obi);
    --vl-step-text: var(--vl-ink);
    display: flex;
    align-items: center;
    gap: 0.9rem;
    margin: 1.6rem 0 0.7rem;
}
.vl-step--2 { --vl-step: var(--vl-cobalt); --vl-step-text: #FFFFFF; }
.vl-step--3 { --vl-step: var(--vl-pink); --vl-step-text: var(--vl-ink); }
.vl-step-no {
    flex: 0 0 auto;
    width: 3rem;
    height: 3rem;
    border-radius: 999px;
    border: 2.5px solid var(--vl-ink);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: var(--vl-step);
    color: var(--vl-step-text);
    font-family: var(--vl-display);
    font-size: 1.35rem;
    transform: rotate(-8deg);
}
.stApp .vl-step-title {
    margin: 0;
    padding: 0;
    font-size: 1.6rem;
    line-height: 1.3;
}

/* ── Step panels: obi strip across the top in the step colour ── */
.stApp [class*="st-key-vl_card"] {
    background: var(--vl-card);
    border: 1.5px solid var(--vl-ink);
    border-top: 8px solid var(--vl-obi);
    border-radius: 10px;
}
.stApp .st-key-vl_card_text { border-top-color: var(--vl-cobalt); }
.stApp .st-key-vl_card_audio { border-top-color: var(--vl-pink); }

/* ── Buttons ──────────────────────────────────────── */
.stApp div.stButton button,
.stApp div.stDownloadButton button {
    min-height: 2.9rem;
    padding: 0.5em 1.4em;
    border-radius: 999px;
    border: 2px solid var(--vl-ink);
    background: transparent;
    color: var(--vl-ink);
    font-weight: 700;
    font-size: 1.05em;
    transition: background-color 0.15s ease, color 0.15s ease;
}
.stApp div.stButton button:hover,
.stApp div.stDownloadButton button:hover {
    background: var(--vl-ink);
    border-color: var(--vl-ink);
    color: var(--vl-paper);
}
.stApp div.stButton button:focus:not(:active),
.stApp div.stDownloadButton button:focus:not(:active) {
    border-color: var(--vl-ink);
    color: var(--vl-ink);
}
.stApp div.stButton button:focus-visible,
.stApp div.stDownloadButton button:focus-visible {
    outline: 3px solid var(--vl-cobalt);
    outline-offset: 2px;
    box-shadow: none;
}
.stApp div.stButton button[kind="primary"] {
    background: var(--vl-obi);
    border-color: var(--vl-ink);
    color: var(--vl-ink);
}
.stApp div.stButton button[kind="primary"]:hover {
    background: var(--vl-ink);
    color: var(--vl-paper);
}
.stApp div.stButton button:disabled {
    border-color: var(--vl-line);
    color: #8A8E9E;
    background: transparent;
}

/* ── Upload box ───────────────────────────────────── */
.stApp [data-testid="stFileUploaderDropzone"] {
    background: var(--vl-paper);
    border: 2px dashed var(--vl-ink);
    border-radius: 10px;
}

/* ── Notes expander under the hero ────────────────── */
.stApp .st-key-vl_notes [data-testid="stExpander"] details {
    background: var(--vl-card);
    border-color: var(--vl-line);
}

/* ── Sidebar ──────────────────────────────────────── */
[data-testid="stSidebar"][aria-expanded="true"] { border-right: 6px solid var(--vl-obi); }
/* Drag handle on the sidebar edge: show it on hover so it can be found */
[data-testid="stSidebar"] [class*="e6f82ta3"]:hover,
[data-testid="stSidebar"] [class*="e6f82ta3"]:active { background: rgba(255,107,44,0.35); }
[data-testid="stSidebar"] [data-testid="stExpander"] details {
    background: var(--vl-card);
    border: 1.5px solid var(--vl-ink);
}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {
    background: var(--vl-ink);
    color: var(--vl-paper);
    border-radius: 8px 8px 0 0;
}
[data-testid="stSidebar"] [data-testid="stExpander"] summary * { color: var(--vl-paper); }
[data-testid="stSidebar"] [data-testid="stExpander"] summary p { font-weight: 700; }
.vl-star {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 2.9rem;
    margin-top: 0.5rem;
    border-radius: 999px;
    background: var(--vl-ink);
    color: var(--vl-paper) !important;
    font-weight: 700;
    text-decoration: none !important;
}
.vl-star:hover { background: var(--vl-obi); color: var(--vl-ink) !important; }

/* ── Two-column layout: stack by the main area's own width, not the
   window's, because the sidebar eats ~420px of it ─────────────── */
.stApp .st-key-vl_layout { container-type: inline-size; }
@container (max-width: 1000px) {
    .st-key-vl_layout [data-testid="stHorizontalBlock"] {
        flex-direction: column;
        flex-wrap: nowrap;
    }
    .st-key-vl_layout [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        width: 100% !important;
        flex: 1 1 auto !important;
        min-width: 100% !important;
    }
}
@media (max-width: 640px) {
    .vl-hero { flex-direction: column; }
    .vl-stripes { height: 8px; }
    .vl-stripes span { flex: 1; width: auto; }
    .vl-obi { writing-mode: horizontal-tb; flex-basis: auto; padding: 0.6rem; }
}
@media (prefers-reduced-motion: reduce) {
    .stApp div.stButton button, .stApp div.stDownloadButton button { transition: none; }
}
/* ── Combo meter: completed steps as a rhythm-game combo ── */
.vl-combo { display: flex; align-items: center; gap: 1.1rem; margin: 0.4rem 0 0.9rem; flex-wrap: wrap; }
.vl-combo__hit { display: flex; align-items: baseline; gap: 0.45rem; min-width: 7.5rem; }
.vl-combo__count {
    font-family: var(--vl-display);
    font-size: 3.4rem;
    line-height: 1;
    color: var(--vl-ink);
    text-shadow: 4px 4px 0 var(--vl-obi);
    display: inline-block;
}
.vl-combo__word {
    font-family: var(--vl-display);
    font-size: 1.05rem;
    color: var(--vl-cobalt);
    display: inline-block;
    transform: rotate(-6deg);
}
.vl-combo--miss .vl-combo__count { color: var(--vl-pink); text-shadow: 4px 4px 0 var(--vl-ink); }
.vl-combo--miss .vl-combo__word { color: var(--vl-pink); }
/* Two identical keyframes, alternated by count parity: a new animation name
   restarts the animation, so it plays once per finished step, not per poll. */
.vl-pop-a .vl-combo__count { animation: vl-pop-a 0.5s cubic-bezier(0.2, 1.6, 0.4, 1); }
.vl-pop-b .vl-combo__count { animation: vl-pop-b 0.5s cubic-bezier(0.2, 1.6, 0.4, 1); }
@keyframes vl-pop-a { 0% { transform: scale(2) rotate(-10deg); opacity: 0.2; } 100% { transform: none; opacity: 1; } }
@keyframes vl-pop-b { 0% { transform: scale(2) rotate(-10deg); opacity: 0.2; } 100% { transform: none; opacity: 1; } }
.vl-lane { display: flex; gap: 0.4rem; flex-wrap: wrap; flex: 1 1 16rem; }
.vl-note {
    border: 2px solid var(--vl-ink);
    border-radius: 999px;
    padding: 0.2rem 0.7rem;
    font-size: 0.82rem;
    font-weight: 700;
    background: var(--vl-card);
    color: var(--vl-ink);
}
.vl-note--done { background: var(--vl-obi); }
.vl-note--now { border-color: var(--vl-cobalt); color: var(--vl-cobalt); animation: vl-beat 1s ease-in-out infinite; }
.vl-note--miss { background: var(--vl-pink); }
@keyframes vl-beat { 0%, 100% { box-shadow: 0 0 0 0 rgba(46, 75, 240, 0.45); } 50% { box-shadow: 0 0 0 6px rgba(46, 75, 240, 0); } }
/* ── Clear stamp, shown once when a whole task finishes ── */
.vl-clear {
    position: relative;
    display: grid;
    place-items: center;
    padding: 1.6rem 1rem 1.3rem;
    margin: 0.4rem 0 1rem;
    overflow: hidden;
    border: 3px solid var(--vl-ink);
    border-radius: 14px;
    background: var(--vl-ink);
    text-align: center;
}
.vl-clear::before {
    content: "";
    position: absolute;
    inset: -60%;
    background: repeating-conic-gradient(var(--vl-obi) 0deg 9deg, transparent 9deg 18deg);
    opacity: 0.5;
    animation: vl-spin 9s linear infinite;
}
.vl-clear__stamp {
    position: relative;
    font-family: var(--vl-display);
    font-size: clamp(2rem, 5vw, 3.2rem);
    line-height: 1.1;
    color: #FFFFFF;
    text-shadow: 4px 4px 0 var(--vl-pink);
    transform: rotate(-6deg);
    animation: vl-slam 0.55s cubic-bezier(0.2, 1.4, 0.4, 1) both;
}
.vl-clear__sub { position: relative; color: #FFFFFF; font-weight: 700; margin-top: 0.5rem; }
@keyframes vl-slam { 0% { transform: scale(3) rotate(-16deg); opacity: 0; } 60% { opacity: 1; } 100% { transform: scale(1) rotate(-6deg); } }
@keyframes vl-spin { to { transform: rotate(360deg); } }
/* ── Recognition language: big pills right above the start button ── */
.st-key-vl_lang [data-testid="stWidgetLabel"] p { font-size: 1.05rem; font-weight: 900; color: var(--vl-ink); }
.st-key-vl_lang [data-testid="stButtonGroup"] button {
    min-height: 2.6rem;
    padding: 0.35rem 1.05rem;
    border: 2px solid var(--vl-ink);
    font-size: 1rem;
    font-weight: 700;
}
.st-key-vl_lang [data-testid="stBaseButton-segmented_controlActive"] {
    background: var(--vl-obi);
    color: var(--vl-ink);
    box-shadow: 3px 3px 0 var(--vl-ink);
}
@media (prefers-reduced-motion: reduce) {
    .vl-combo__count, .vl-note--now, .vl-clear::before, .vl-clear__stamp { animation: none !important; }
}
/* ── Stage step list: done ticked, next one lit ── */
.stApp .vl-tracklist { list-style: none; counter-reset: vl-track; margin: 0.2rem 0 1rem; padding: 0; }
.stApp .vl-track { counter-increment: vl-track; margin: 0; display: flex; align-items: center; gap: 0.7rem; padding: 0.28rem 0; font-size: 1.1rem; color: var(--vl-ink); }
.vl-track__dot {
    flex: none; width: 1.7rem; height: 1.7rem; border-radius: 999px;
    border: 2px solid var(--vl-ink); display: grid; place-items: center;
    font-size: 0.85rem; font-weight: 900; background: var(--vl-card);
}
.vl-track__dot::before { content: counter(vl-track); }
.vl-track--done { color: var(--vl-muted); }
.vl-track--done .vl-track__dot { background: var(--vl-ink); color: var(--vl-card); }
.vl-track--done .vl-track__dot::before { content: "✓"; }
.vl-track--next { font-weight: 900; }
.vl-track--next .vl-track__dot { background: var(--vl-obi); box-shadow: 2px 2px 0 var(--vl-ink); }
.vl-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
/* ── Next step: each stage's one thing to press, as a dark arcade panel ── */
.stApp [class*="st-key-vl_next"] {
    background: var(--vl-ink);
    border-radius: 14px;
    padding: 1.2rem 1.2rem 1.3rem;
    gap: 0.9rem;
    margin: 0.3rem 0 0.6rem;
}
.vl-next__tag {
    display: inline-block; font-family: var(--vl-display); font-size: 0.85rem;
    color: var(--vl-ink); background: var(--vl-obi); padding: 0.1rem 0.55rem;
    border-radius: 4px; transform: rotate(-3deg);
}
.vl-next__title { font-family: var(--vl-display); font-size: clamp(1.5rem, 3.2vw, 2.1rem); line-height: 1.25; color: #FFFFFF; margin-top: 0.5rem; }
.vl-next__detail { color: #C9CDE6; font-weight: 500; margin-top: 0.2rem; }
.stApp [class*="st-key-vl_next"] [data-testid="stWidgetLabel"] p { color: #FFFFFF; }
.stApp [class*="st-key-vl_next"] [data-testid="stCaptionContainer"] p { color: #C9CDE6; }
.stApp [class*="st-key-vl_next"] div.stButton button[kind="primary"],
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="primary"] {
    min-height: 4rem;
    background: var(--vl-obi);
    color: var(--vl-ink);
    border: 3px solid #FFFFFF;
    box-shadow: 5px 5px 0 var(--vl-pink);
    animation: vl-ready 1.6s ease-in-out infinite;
    transition: transform 0.1s ease, box-shadow 0.1s ease;
}
.stApp [class*="st-key-vl_next"] div.stButton button[kind="primary"] p,
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="primary"] p { font-family: var(--vl-display); font-size: 1.35rem; }
.stApp [class*="st-key-vl_next"] div.stButton button[kind="primary"]:hover,
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="primary"]:hover {
    background: var(--vl-obi); color: var(--vl-ink);
    transform: translate(-2px, -2px); box-shadow: 7px 7px 0 var(--vl-pink);
}
.stApp [class*="st-key-vl_next"] div.stButton button[kind="primary"]:active,
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="primary"]:active { transform: translate(4px, 4px); box-shadow: 1px 1px 0 var(--vl-pink); }
.stApp [class*="st-key-vl_next"] button:focus-visible { outline-color: #FFFFFF; }
/* Secondary buttons inside the dark panel: white outline instead of ink. */
.stApp [class*="st-key-vl_next"] div.stButton button[kind="secondary"],
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="secondary"] { border-color: #FFFFFF; color: #FFFFFF; }
.stApp [class*="st-key-vl_next"] div.stButton button[kind="secondary"]:hover,
.stApp [class*="st-key-vl_next"] div.stDownloadButton button[kind="secondary"]:hover { background: #FFFFFF; color: var(--vl-ink); }
.stApp [class*="st-key-vl_next"] div.stButton button:disabled { border-color: #545869; color: #8A8E9E; background: transparent; box-shadow: none; animation: none; }
/* Only the step to do right now pulses; other panels stay still. */
.stApp [class*="st-key-vl_next"][class*="_still"] button { animation: none; }
@keyframes vl-ready { 0%, 100% { filter: none; } 50% { filter: brightness(1.12) saturate(1.15); } }
@media (prefers-reduced-motion: reduce) {
    .stApp [class*="st-key-vl_next"] button { animation: none !important; transition: none !important; }
}
</style>
"""

STAR_BUTTON = """
<a class="vl-star" href="https://github.com/Huanshere/VideoLingo" target="_blank">Star on GitHub</a>

"""

_STEP_PREFIX = re.compile(r"^\s*([a-zA-Z])[\.\)、．]\s*(.+)$")


def apply_theme():
    # Markdown ends an HTML block at the first blank line, which would print
    # the rest of the CSS as page text, so collapse blank lines first.
    css = re.sub(r"\n\s*\n", "\n", THEME_CSS.strip())
    st.markdown(css, unsafe_allow_html=True)


def render_hero(tagline: str):
    st.markdown(
        f"""<div class="vl-hero">
<div class="vl-hero-main">
<div class="vl-wordmark">VideoLingo</div>
<p class="vl-tagline">{html.escape(tagline)}</p>
</div>
<div class="vl-stripes" aria-hidden="true"><span></span><span></span></div>
<div class="vl-obi" aria-hidden="true">字幕づくり</div>
</div>""",
        unsafe_allow_html=True,
    )


def section_header(title: str):
    """Render 'a. Title' as a numbered step header (a→1, b→2, ...)."""
    match = _STEP_PREFIX.match(title)
    if match:
        number = str(ord(match.group(1).lower()) - ord("a") + 1)
        text = match.group(2)
    else:
        number, text = "", title
    badge = f'<span class="vl-step-no">{number}</span>' if number else ""
    st.markdown(
        f'<div class="vl-step vl-step--{number or 0}">{badge}'
        f'<h2 class="vl-step-title">{html.escape(text)}</h2></div>',
        unsafe_allow_html=True,
    )



def combo_meter(labels: list[str], done: int, current: int | None, miss: bool = False) -> str:
    """Finished steps as a combo count plus a lane of step 'notes'."""
    notes = []
    for i, label in enumerate(labels):
        if i < done:
            kind, mark = "done", "✓ "
        elif miss and i == current:
            kind, mark = "miss", "✕ "
        elif i == current:
            kind, mark = "now", ""
        else:
            kind, mark = "", ""
        notes.append(
            f'<span class="vl-note vl-note--{kind}">{mark}{html.escape(label)}</span>'
        )
    word = "COMBO 中斷" if miss else "COMBO"
    state = "vl-combo--miss" if miss else f"vl-pop-{'ab'[done % 2]}"
    return (
        f'<div class="vl-combo {state}" role="status" aria-label="已完成 {done} / {len(labels)} 步">'
        f'<div class="vl-combo__hit"><span class="vl-combo__count">{done}</span>'
        f'<span class="vl-combo__word">{word}</span></div>'
        f'<div class="vl-lane">{"".join(notes)}</div></div>'
    )


def clear_stamp(done: int, title: str = "FULL COMBO!") -> str:
    return (
        f'<div class="vl-clear" role="status"><div class="vl-clear__stamp">{html.escape(title)}</div>'
        f'<div class="vl-clear__sub">{done} 個步驟全部完成</div></div>'
    )


def step_track(labels: list[str], done: int) -> str:
    """The stage's step list, with finished steps ticked and the next one lit."""
    items = []
    for i, label in enumerate(labels):
        if i < done:
            kind, aria = "done", "（已完成）"
        elif i == done:
            kind, aria = "next", "（下一步）"
        else:
            kind, aria = "todo", ""
        items.append(
            f'<li class="vl-track vl-track--{kind}"><span class="vl-track__dot" aria-hidden="true"></span>'
            f'<span>{html.escape(label)}</span><span class="vl-sr">{aria}</span></li>'
        )
    return f'<ol class="vl-tracklist">{"".join(items)}</ol>'


def next_stage(title: str, detail: str, tag: str = "下一步") -> str:
    """Heading of the 'next stage' panel; the button itself follows in Streamlit."""
    return (
        f'<div class="vl-next__head"><span class="vl-next__tag">{html.escape(tag)}</span>'
        f'<div class="vl-next__title">{html.escape(title)}</div>'
        f'<div class="vl-next__detail">{html.escape(detail)}</div></div>'
    )


@contextmanager
def next_step_panel(key: str, title: str, detail: str, tag: str = "下一步", now: bool = True):
    """Dark panel holding a stage's next action; put its button inside.
    Only the panel for the step to do right now (now=True) pulses."""
    with st.container(key=f"vl_next_{key}" + ("" if now else "_still")):
        st.markdown(next_stage(title, detail, tag), unsafe_allow_html=True)
        yield
