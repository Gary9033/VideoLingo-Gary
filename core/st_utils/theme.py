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
