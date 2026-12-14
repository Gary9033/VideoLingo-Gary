import os

import streamlit as st
import requests
from translations.translations import translate as t
from core.utils import *
from core.st_utils.notify import new_ntfy_topic, ntfy_push


def config_input(label, key, help=None, placeholder=None):
    """Generic config input handler"""
    val = st.text_input(label, value=load_key(key), help=help, placeholder=placeholder)
    if val != load_key(key):
        update_key(key, val)
    return val


def _style_widget_key(key):
    """Widget key that changes after a reset, so the widget is rebuilt from
    config.yaml instead of keeping the value Streamlit remembers for it."""
    return f"{key}#{st.session_state.get('_style_generation', 0)}"


def config_number(label, key, min_value=None, max_value=None, step=1, help=None):
    val = st.number_input(
        label,
        value=load_key(key),
        min_value=min_value,
        max_value=max_value,
        step=step,
        help=help,
        key=_style_widget_key(key),
    )
    if val != load_key(key):
        update_key(key, val)
    return val


def _ass_color_to_hex(value):
    """Convert ASS &HBBGGRR or &HAABBGGRR color to Streamlit #RRGGBB."""
    raw = str(value).strip()
    if raw.upper().startswith("&H"):
        raw = raw[2:]
    raw = raw.zfill(6)
    rgb = raw[-6:]
    blue, green, red = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"#{red}{green}{blue}".upper()


def _hex_to_ass_color(hex_value, current_value):
    """Convert Streamlit #RRGGBB to ASS color, preserving existing alpha if present."""
    raw_current = str(current_value).strip()
    current_body = raw_current[2:] if raw_current.upper().startswith("&H") else raw_current
    alpha = current_body[:-6] if len(current_body) > 6 else ""

    rgb = hex_value.lstrip("#")
    red, green, blue = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"&H{alpha}{blue}{green}{red}".upper()


def config_color(label, key, help=None):
    current = load_key(key)
    picked = st.color_picker(
        label, value=_ass_color_to_hex(current), help=help, key=_style_widget_key(key)
    )
    new_value = _hex_to_ass_color(picked, current)
    if new_value != current:
        update_key(key, new_value)
    return new_value


# What the "恢復預設樣式" button writes back to subtitle_style.* in config.yaml.
DEFAULT_SUBTITLE_STYLE = {
    "source_font_size": 15,
    "source_font_name": "Arial",
    "source_font_color": "&HFFFFFF",
    "source_outline_color": "&H000000",
    "source_outline_width": 1,
    "source_shadow_color": "&H80000000",
    "translated_font_size": 17,
    "translated_font_name": "Arial",
    "translated_font_color": "&HFFFFFF",
    "translated_outline_color": "&H000000",
    "translated_outline_width": 1,
    "translated_background_color": "&H33000000",
    "translated_margin_v": 27,
}


def reset_subtitle_style_button():
    changed = {
        name: value
        for name, value in DEFAULT_SUBTITLE_STYLE.items()
        if load_key(f"subtitle_style.{name}") != value
    }
    if st.button(
        "恢復預設樣式",
        key="reset_subtitle_style",
        use_container_width=True,
        disabled=not changed,
        help="把所有字幕樣式改回預設值：Arial 字型、原文 15、翻譯 17、白字黑框。",
    ):
        for name, value in changed.items():
            update_key(f"subtitle_style.{name}", value)
        st.session_state["_style_generation"] = (
            st.session_state.get("_style_generation", 0) + 1
        )
        st.rerun()


RECOG_LANGS = {
    "🇺🇸 English": "en",
    "🇨🇳 简体中文": "zh",
    "🇪🇸 Español": "es",
    "🇷🇺 Русский": "ru",
    "🇫🇷 Français": "fr",
    "🇩🇪 Deutsch": "de",
    "🇮🇹 Italiano": "it",
    "🇯🇵 日本語": "ja",
    "🇰🇷 한국어": "ko",
}
# Shown first on the page: the languages this workflow mostly sees.
MAIN_LANGS = ["ja", "zh", "en", "ko"]


def recognition_language_picker() -> str:
    """Big language choice right above the start button. Whisper told the
    wrong language translates instead of transcribing, so it must be seen."""
    names = {code: label.split(" ", 1)[1] for label, code in RECOG_LANGS.items()}
    names["zh"] = "中文"  # Whisper's zh covers both scripts
    current = load_key("whisper.language")
    options = MAIN_LANGS + [code for code in names if code not in MAIN_LANGS]
    with st.container(key="vl_lang"):
        picked = st.segmented_control(
            "影片裡說的是哪種語言？",
            options,
            default=current if current in options else None,
            format_func=lambda code: names.get(code, code),
            key=f"vl_lang_main_{current}",
            help="選錯的話，Whisper 會把聽到的話直接翻成選的語言，而不是照原文寫下來。",
        )
    if picked and picked != current:
        update_key("whisper.language", picked)
        st.rerun()
    return names.get(current, current)


FONT_COVERAGE = 0.995  # share of the subtitle characters a font must draw


@st.cache_resource(show_spinner="正在讀取已安裝的字型…")
def _font_catalog():
    from core.subtitle_preview import font_catalog

    return font_catalog()


@st.cache_data(max_entries=8, show_spinner=False)
def _fonts_for(text):
    """Fonts that can draw (nearly) every character this track uses."""
    wanted = {ord(char) for char in text if not char.isspace() and ord(char) > 0x7F}
    if not wanted:
        return sorted(name for name in _font_catalog() if not name.startswith("@"))
    need = len(wanted) * FONT_COVERAGE
    return sorted(
        name
        for name, points in _font_catalog().items()
        if not name.startswith("@") and len(wanted & points) >= need
    )


def _track_text(track):
    from core.subtitle_preview import preview_lines

    lines = st.session_state.get("_preview_lines") or preview_lines()
    return "".join(
        line.source if track == "source" else line.translation for line in lines
    )


def config_font(label, key, track):
    """Font picker listing only installed fonts that can draw this track."""
    current = load_key(key)
    options = _fonts_for(_track_text(track))
    if current not in options:
        options = [current, *options]
    picked = st.selectbox(
        label,
        options,
        index=options.index(current),
        help="只列出能完整顯示這條字幕的字型。",
        key=_style_widget_key(key),
    )
    if picked != current:
        update_key(key, picked)
    return picked


@st.cache_data(max_entries=48, show_spinner=False)
def _render_preview(style_items, line, video_stamp):
    from core.subtitle_preview import render_preview

    return render_preview(dict(style_items), line)


def _video_stamp():
    from core.subtitle_preview import _current_video

    video = _current_video()
    return (video, os.path.getmtime(video)) if video else None


@st.dialog("字幕預覽", width="large")
def _preview_dialog(image, caption):
    st.image(image, use_container_width=True)
    st.caption(caption)


def subtitle_style_preview(slot):
    """A real video frame with the current style burned in by ffmpeg."""
    from core._7_sub_into_vid import get_subtitle_styles
    from core.subtitle_preview import preview_lines

    lines = preview_lines()
    st.session_state["_preview_lines"] = lines
    index = st.session_state.get("_preview_index", 0) % len(lines)
    line = lines[index]
    style = get_subtitle_styles()

    with slot:
        try:
            image = _render_preview(tuple(sorted(style.items())), line, _video_stamp())
        except Exception as error:
            st.warning(f"無法產生預覽：{error}")
            return
        minutes, seconds = divmod(int(line.at), 60)
        caption = (
            f"影片 {minutes}:{seconds:02d} 的畫面，套用目前樣式"
            if _video_stamp()
            else "還沒有影片，先用素色背景預覽"
        )
        st.image(image, use_container_width=True)
        st.caption(caption)

        col_next, col_zoom = st.columns(2)
        if col_next.button(
            "換一句",
            key="preview_next",
            use_container_width=True,
            disabled=len(lines) < 2,
            help="從最長的字幕開始輪流預覽，最長的句子最容易超出畫面。",
        ):
            st.session_state["_preview_index"] = index + 1
            st.rerun()
        if col_zoom.button("放大看", key="preview_zoom", use_container_width=True):
            _preview_dialog(image, caption)


def _fetch_model_list(base_url, api_key):
    """Fetch available models from OpenAI-compatible /v1/models endpoint."""
    if not api_key or not base_url:
        return []
    url = base_url.rstrip("/")
    if not url.endswith("/v1"):
        url += "/v1"
    url += "/models"
    try:
        resp = requests.get(
            url, headers={"Authorization": f"Bearer {api_key}"}, timeout=10
        )
        resp.raise_for_status()
        data = resp.json().get("data", [])
        return sorted([m["id"] for m in data if "id" in m])
    except Exception:
        return []


def _search_models(search_term, **kwargs):
    """Search function for st_searchbox — returns models matching the search term."""
    models = st.session_state.get("_model_list", [])
    if not search_term:
        return models if models else []
    term = search_term.lower()
    matched = [m for m in models if term in m.lower()]
    # Always include the raw input as an option so users can type custom model names
    if search_term not in matched:
        matched.insert(0, search_term)
    return matched


def page_setting():
    # Widen the sidebar slightly to accommodate the model searchbox
    st.markdown(
        # Only a floor, so the edge handle can still drag it wider; only when
        # open, or the collapsed sidebar pushes the expand arrow into the page.
        """<style>[data-testid="stSidebar"][aria-expanded="true"] {min-width: 340px;}</style>""",
        unsafe_allow_html=True,
    )

    # with st.expander(t("Youtube Settings"), expanded=True):
    #     config_input(t("Cookies Path"), "youtube.cookies_path")

    if False:  # LLM settings are hidden for the manual subtitle workflow.
        config_input(t("API_KEY"), "api.key", placeholder=t("Enter your API key"))
        config_input(
            t("BASE_URL"),
            "api.base_url",
            help=t("Openai format, will add /v1/chat/completions automatically"),
        )

        # Try to use searchbox for model selection, fall back to text_input
        try:
            from streamlit_searchbox import st_searchbox
            from streamlit_searchbox import _list_to_options_js, _list_to_options_py

            if st.button(
                t("Fetch Model List"), key="fetch_models", use_container_width=True
            ):
                with st.spinner(t("Fetching models...")):
                    models = _fetch_model_list(
                        load_key("api.base_url"), load_key("api.key")
                    )
                    st.session_state["_model_list"] = models
                    if models:
                        # Update searchbox internal state directly so dropdown shows options
                        sb_key = "model_searchbox"
                        if sb_key in st.session_state:
                            st.session_state[sb_key]["options_js"] = (
                                _list_to_options_js(models)
                            )
                            st.session_state[sb_key]["options_py"] = (
                                _list_to_options_py(models)
                            )
                        st.toast(
                            t("Fetched {n} models").replace("{n}", str(len(models))),
                            icon="✅",
                        )
                    else:
                        st.toast(
                            t(
                                "Failed to fetch models, please check API Key and Base URL"
                            ),
                            icon="❌",
                        )

            current_model = load_key("api.model")
            model_list = st.session_state.get("_model_list", None)

            sb_key = "model_searchbox"
            selected = st_searchbox(
                _search_models,
                placeholder=t("Search or enter model name"),
                default=current_model if current_model else None,
                default_searchterm=current_model if current_model else "",
                default_use_searchterm=True,
                default_options=model_list if model_list else None,
                key=sb_key,
                clear_on_submit=False,
            )
            if selected and selected != load_key("api.model"):
                update_key("api.model", selected)

            if st.button("📡 " + t("Check API"), key="api", use_container_width=True):
                with st.spinner(t("Check API") + "..."):
                    is_valid = check_api()
                st.toast(
                    t("API Key is valid") if is_valid else t("API Key is invalid"),
                    icon="✅" if is_valid else "❌",
                )
        except ImportError:
            c1, c2 = st.columns([4, 1])
            with c1:
                config_input(
                    t("MODEL"),
                    "api.model",
                    help=t("click to check API validity") + " 👉",
                    placeholder=t("Search or enter model name"),
                )
            with c2:
                if st.button("📡", key="api"):
                    is_valid = check_api()
                    st.toast(
                        t("API Key is valid") if is_valid else t("API Key is invalid"),
                        icon="✅" if is_valid else "❌",
                    )
        llm_support_json = st.toggle(
            t("LLM JSON Format Support"),
            value=load_key("api.llm_support_json"),
            help=t("Enable if your LLM supports JSON mode output"),
        )
        if llm_support_json != load_key("api.llm_support_json"):
            update_key("api.llm_support_json", llm_support_json)
            st.rerun()
    with st.expander(t("Subtitles Settings"), expanded=True):
        langs = RECOG_LANGS
        lang = st.selectbox(
            t("Recog Lang"),
            options=list(langs.keys()),
            index=list(langs.values()).index(load_key("whisper.language")),
        )
        if langs[lang] != load_key("whisper.language"):
            update_key("whisper.language", langs[lang])
            st.rerun()

        runtime = st.selectbox(
            t("WhisperX Runtime"),
            options=["local", "cloud", "elevenlabs"],
            index=["local", "cloud", "elevenlabs"].index(load_key("whisper.runtime")),
            help=t(
                "Local runtime requires >8GB GPU, cloud runtime requires 302ai API key, elevenlabs runtime requires ElevenLabs API key"
            ),
        )
        if runtime != load_key("whisper.runtime"):
            update_key("whisper.runtime", runtime)
            st.rerun()
        if runtime == "cloud":
            config_input(t("WhisperX 302ai API"), "whisper.whisperX_302_api_key")
        if runtime == "elevenlabs":
            config_input(("ElevenLabs API"), "whisper.elevenlabs_api_key")

        demucs = st.toggle(
            t("Vocal separation enhance"),
            value=load_key("demucs"),
            help=t(
                "Recommended for videos with loud background noise, but will increase processing time"
            ),
        )
        if demucs != load_key("demucs"):
            update_key("demucs", demucs)
            st.rerun()

        burn_subtitles = st.toggle(
            t("Burn-in Subtitles"),
            value=load_key("burn_subtitles"),
            help=t(
                "Whether to burn subtitles into the video, will increase processing time"
            ),
        )
        if burn_subtitles != load_key("burn_subtitles"):
            update_key("burn_subtitles", burn_subtitles)
            st.rerun()

    with st.expander("字幕樣式", expanded=True):
        # Reserve the top slot, fill it after the controls below have saved
        # their values, so the picture always shows the style just picked.
        preview_slot = st.container(key="vl_sub_preview")
        style_col1, style_col2 = st.columns(2)
        with style_col1:
            config_number("原文字幕大小", "subtitle_style.source_font_size", 8, 80)
            config_font("原文字幕字體", "subtitle_style.source_font_name", "source")
            config_color("原文字幕顏色", "subtitle_style.source_font_color")
            config_color("原文描邊顏色", "subtitle_style.source_outline_color")
            config_number(
                "原文描邊粗細",
                "subtitle_style.source_outline_width",
                0,
                10,
            )
            config_color("原文陰影顏色", "subtitle_style.source_shadow_color")
        with style_col2:
            config_number(
                "翻譯字幕大小", "subtitle_style.translated_font_size", 8, 80
            )
            config_font("翻譯字幕字體", "subtitle_style.translated_font_name", "translation")
            config_color("翻譯字幕顏色", "subtitle_style.translated_font_color")
            config_color(
                "翻譯描邊顏色", "subtitle_style.translated_outline_color"
            )
            config_number(
                "翻譯描邊粗細",
                "subtitle_style.translated_outline_width",
                0,
                10,
            )
            config_color(
                "翻譯背景顏色",
                "subtitle_style.translated_background_color",
            )
            config_number(
                "翻譯底部距離",
                "subtitle_style.translated_margin_v",
                0,
                300,
            )
        reset_subtitle_style_button()
        subtitle_style_preview(preview_slot)
    with st.expander(t("Dubbing Settings"), expanded=True):
        tts_methods = [
            "azure_tts",
            "openai_tts",
            "fish_tts",
            "sf_fish_tts",
            "edge_tts",
            "gpt_sovits",
            "custom_tts",
            "sf_cosyvoice2",
            "f5tts",
        ]
        select_tts = st.selectbox(
            t("TTS Method"),
            options=tts_methods,
            index=tts_methods.index(load_key("tts_method")),
        )
        if select_tts != load_key("tts_method"):
            update_key("tts_method", select_tts)
            st.rerun()

        # sub settings for each tts method
        if select_tts == "sf_fish_tts":
            config_input(t("SiliconFlow API Key"), "sf_fish_tts.api_key")

            # Add mode selection dropdown
            mode_options = {
                "preset": t("Preset"),
                "custom": t("Refer_stable"),
                "dynamic": t("Refer_dynamic"),
            }
            selected_mode = st.selectbox(
                t("Mode Selection"),
                options=list(mode_options.keys()),
                format_func=lambda x: mode_options[x],
                index=list(mode_options.keys()).index(load_key("sf_fish_tts.mode"))
                if load_key("sf_fish_tts.mode") in mode_options.keys()
                else 0,
            )
            if selected_mode != load_key("sf_fish_tts.mode"):
                update_key("sf_fish_tts.mode", selected_mode)
                st.rerun()
            if selected_mode == "preset":
                config_input("Voice", "sf_fish_tts.voice")

        elif select_tts == "openai_tts":
            config_input("302ai API", "openai_tts.api_key")
            config_input(t("OpenAI Voice"), "openai_tts.voice")

        elif select_tts == "fish_tts":
            config_input("302ai API", "fish_tts.api_key")
            fish_tts_character = st.selectbox(
                t("Fish TTS Character"),
                options=list(load_key("fish_tts.character_id_dict").keys()),
                index=list(load_key("fish_tts.character_id_dict").keys()).index(
                    load_key("fish_tts.character")
                ),
            )
            if fish_tts_character != load_key("fish_tts.character"):
                update_key("fish_tts.character", fish_tts_character)
                st.rerun()

        elif select_tts == "azure_tts":
            config_input("302ai API", "azure_tts.api_key")
            config_input(t("Azure Voice"), "azure_tts.voice")

        elif select_tts == "gpt_sovits":
            st.info(t("Please refer to Github homepage for GPT_SoVITS configuration"))
            config_input(t("SoVITS Character"), "gpt_sovits.character")

            refer_mode_options = {
                1: t("Mode 1: Use provided reference audio only"),
                2: t("Mode 2: Use first audio from video as reference"),
                3: t("Mode 3: Use each audio from video as reference"),
            }
            selected_refer_mode = st.selectbox(
                t("Refer Mode"),
                options=list(refer_mode_options.keys()),
                format_func=lambda x: refer_mode_options[x],
                index=list(refer_mode_options.keys()).index(
                    load_key("gpt_sovits.refer_mode")
                ),
                help=t("Configure reference audio mode for GPT-SoVITS"),
            )
            if selected_refer_mode != load_key("gpt_sovits.refer_mode"):
                update_key("gpt_sovits.refer_mode", selected_refer_mode)
                st.rerun()

        elif select_tts == "edge_tts":
            config_input(t("Edge TTS Voice"), "edge_tts.voice")

        elif select_tts == "sf_cosyvoice2":
            config_input(t("SiliconFlow API Key"), "sf_cosyvoice2.api_key")

        elif select_tts == "f5tts":
            config_input("302ai API", "f5tts.302_api")

    with st.expander("通知", expanded=True):
        desktop_notify = st.toggle(
            "任務結束時跳出 Windows 通知",
            value=load_key("desktop_notify"),
            help="影片下載、轉錄、字幕影片或配音結束（含出錯、停止）時，"
            "在這台電腦右下角跳出通知並發出提示音。瀏覽器在背景或最小化時也會通知。",
        )
        if desktop_notify != load_key("desktop_notify"):
            update_key("desktop_notify", desktop_notify)
            st.rerun()
        ntfy_settings()


def ntfy_settings():
    """Phone push through ntfy: topic, a generator for it and a test button."""
    # Bumped when the topic is generated, so the text box shows the new one.
    generation = st.session_state.get("_ntfy_generation", 0)
    topic = st.text_input(
        "手機通知頻道（ntfy）",
        value=load_key("ntfy_topic"),
        key=f"ntfy_topic#{generation}",
        placeholder="留空就不推播到手機",
        help="在手機的 ntfy App 訂閱同一個頻道名稱，就會收到跟 Windows 通知一樣的提醒。"
        "知道頻道名稱的人都能看到通知，請用「產生頻道」取得難猜的名稱。",
    ).strip()
    if topic != load_key("ntfy_topic"):
        update_key("ntfy_topic", topic)

    col1, col2 = st.columns(2)
    with col1:
        if st.button("產生頻道", key="ntfy_generate", use_container_width=True):
            update_key("ntfy_topic", new_ntfy_topic())
            st.session_state["_ntfy_generation"] = generation + 1
            st.rerun()
    with col2:
        if st.button(
            "傳送測試",
            key="ntfy_test",
            use_container_width=True,
            disabled=not topic,
        ):
            try:
                ntfy_push(topic, "🔔 VideoLingo 測試通知", "收到這則代表手機通知設定成功。")
            except Exception as e:
                st.error(f"傳送失敗：{e}")
            else:
                st.success("已送出，請看手機。")


def check_api():
    try:
        resp = ask_gpt(
            "This is a test, response 'message':'success' in json format.",
            resp_type="json",
            log_title="None",
        )
        return resp.get("message") == "success"
    except Exception:
        return False


if __name__ == "__main__":
    check_api()
