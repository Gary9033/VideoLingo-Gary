import os, sys, time


def _configure_utf8_console():
    """Allow Rich and task threads to print Unicode on Windows."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


_configure_utf8_console()

import streamlit as st
from core.st_utils.imports_and_utils import *
from core.st_utils.task_runner import TaskRunner
from core.st_utils.isolated_step import isolated
from core.st_utils.theme import STAR_BUTTON, apply_theme, render_hero, section_header
from core.manual_subtitle import (
    SrtValidationError,
    generate_whisper_src_srt,
    import_translated_srt,
    merge_manual_subtitles_to_video,
)
from core.recover_missed_speech import REVIEW_SRT, recover_into_source_srt
from core import *

# SET PATH
current_dir = os.path.dirname(os.path.abspath(__file__))
os.environ["PATH"] += os.pathsep + current_dir
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

st.set_page_config(page_title="VideoLingo", page_icon="docs/logo.svg", layout="wide")

SUB_VIDEO = "output/output_sub.mp4"
DUB_VIDEO = "output/output_dub.mp4"
SUB_VIDEO_TMP = "output/output_sub.tmp.mp4"
DUB_VIDEO_TMP = "output/output_dub.tmp.mp4"
WHISPER_SRC_SRT = "output/whisper_src.srt"
SRC_SRT = "output/src.srt"
TRANS_SRT = "output/trans.srt"
SRC_TRANS_SRT = "output/src_trans.srt"
TRANS_SRC_SRT = "output/trans_src.srt"
AUDIO_SRC_SRT = "output/audio/src_subs_for_audio.srt"
AUDIO_TRANS_SRT = "output/audio/trans_subs_for_audio.srt"
TASK_PANEL_REFRESH_SECONDS = 1


def _file_size_mb(path: str) -> float:
    return os.path.getsize(path) / (1024 * 1024)


def _download_file_button(path: str, label: str, mime: str, file_name: str | None = None):
    if not os.path.exists(path):
        return
    with open(path, "rb") as file:
        data = file.read()
    st.download_button(
        label=label,
        data=data,
        file_name=file_name or os.path.basename(path),
        mime=mime,
        use_container_width=True,
    )


def _archive_current_output(section_key: str):
    with st.expander("危險操作：清空目前輸出並歸檔到 history", expanded=False):
        st.warning(
            "這會把目前 output 裡的影片、字幕和中間檔搬到 history，"
            "然後清空目前工作區。不是一般下載，也不是下一步。"
        )
        confirm = st.checkbox(
            "我確認要搬走目前 output，並開始下一個影片",
            key=f"{section_key}_archive_confirm",
        )
        if st.button(
            "確認歸檔並清空目前輸出",
            key=f"{section_key}_archive_button",
            disabled=not confirm,
            use_container_width=True,
        ):
            cleanup()
            st.rerun()


def _remove_existing_files(paths: list[str]):
    for path in paths:
        if os.path.exists(path):
            os.remove(path)


def _reset_manual_subtitle_outputs():
    _remove_existing_files(
        [
            SUB_VIDEO,
            SUB_VIDEO_TMP,
            DUB_VIDEO,
            DUB_VIDEO_TMP,
            SRC_SRT,
            TRANS_SRT,
            SRC_TRANS_SRT,
            TRANS_SRC_SRT,
            AUDIO_SRC_SRT,
            AUDIO_TRANS_SRT,
            "output/dub.srt",
            "output/dub.mp3",
            "output/normalized_dub.wav",
        ]
    )


def _download_whisper_source_srt():
    if not os.path.exists(WHISPER_SRC_SRT):
        return
    with open(WHISPER_SRC_SRT, "rb") as file:
        whisper_src_data = file.read()
    st.download_button(
        label="下載原文 Whisper SRT",
        data=whisper_src_data,
        file_name="whisper_src.srt",
        mime="application/x-subrip",
        use_container_width=True,
    )


def _show_temp_video_size():
    temp_outputs = [
        ("字幕影片", SUB_VIDEO_TMP),
        ("配音影片", DUB_VIDEO_TMP),
    ]
    for label, path in temp_outputs:
        if os.path.exists(path):
            st.caption(f"{label}正在輸出：暫存檔 {_file_size_mb(path):.1f} MB")


# ─── Task control UI (auto-refreshes every 1s while task is active) ───


@st.fragment(run_every=TASK_PANEL_REFRESH_SECONDS)
def _task_control_panel(runner_key: str):
    """Renders progress bar + pause/stop buttons. Auto-refreshes every 1s."""
    runner = TaskRunner.get(runner_key)

    state = runner.state
    if state == "idle":
        # A different session may have acknowledged the shared result.
        st.rerun(scope="app")
        return

    # Progress
    step_text = (
        f"({runner.current_step + 1}/{runner.total_steps}) {runner.current_label}"
        if runner.current_step >= 0
        else ""
    )

    if state == "stopping":
        st.warning(f"⏹️ {t('Stopping after the current step')} {step_text}")
        return

    if state in ("running", "paused"):
        progress_percent = int(runner.progress * 100)
        if state == "paused":
            st.warning(f"⏸️ {t('Paused')} {step_text} - {progress_percent}%")
        else:
            st.info(f"⏳ {t('Running...')} {step_text} - {progress_percent}%")
        st.progress(runner.progress)
        _show_temp_video_size()

        # Control buttons
        col1, col2 = st.columns(2)
        with col1:
            if state == "paused":
                if st.button(
                    f"▶️ {t('Resume')}",
                    key=f"{runner_key}_resume",
                    use_container_width=True,
                ):
                    runner.resume()
                    st.rerun()
            else:
                if st.button(
                    f"⏸️ {t('Pause')}",
                    key=f"{runner_key}_pause",
                    use_container_width=True,
                ):
                    runner.pause()
                    st.rerun()
        with col2:
            if st.button(
                f"⏹️ {t('Stop')}",
                key=f"{runner_key}_stop",
                use_container_width=True,
                type="primary",
            ):
                runner.stop()
                st.rerun()

    elif state == "completed":
        st.success(t("Task completed!"))
        st.progress(1.0)
        runner.reset()
        time.sleep(0.5)
        st.rerun(scope="app")

    elif state == "stopped":
        st.warning(f"⏹️ {t('Task stopped')} {step_text}")
        if st.button(t("OK"), key=f"{runner_key}_ack_stop", use_container_width=True):
            runner.reset()
            st.rerun(scope="app")

    elif state == "error":
        st.error(f"❌ {t('Task error')}: {runner.error_msg}")
        if st.button(t("OK"), key=f"{runner_key}_ack_error", use_container_width=True):
            runner.reset()
            st.rerun(scope="app")


# ─── Text processing ───


def _get_whisper_srt_steps():
    """Return steps that generate the source SRT without calling the LLM."""
    steps = [
        (t("WhisperX word-level transcription"), isolated(_2_asr.transcribe)),
        (
            t("Generate Whisper source SRT"),
            generate_whisper_src_srt,
        ),
        ("掃描漏聽的段落並補進原文 SRT", isolated(recover_into_source_srt)),
    ]
    return steps


def _get_missed_speech_steps():
    return [("掃描漏聽的段落並補進原文 SRT", isolated(recover_into_source_srt))]


def _missed_speech_result():
    """Show what the last scan inserted, with the inserted lines to review."""
    if not REVIEW_SRT.exists():
        return
    inserted = REVIEW_SRT.read_text(encoding="utf-8").count(" --> ")
    with st.expander(f"漏聽掃描已補進 {inserted} 句到原文 SRT", expanded=False):
        st.caption("原文 SRT 已經包含這些句子。想檢查有沒有聽錯，可以下載這份只有補進句子的檔案。")
        _download_file_button(
            str(REVIEW_SRT),
            "下載補進的句子（核對用）",
            "application/x-subrip",
            "missed_speech.review.srt",
        )


def _get_manual_subtitle_video_steps():
    """Return steps that merge already imported manual subtitles into video."""
    return [(t("Merging subtitles into the video"), merge_manual_subtitles_to_video)]


def text_processing_section():
    section_header(t("b. Translate and Generate Subtitles"))
    runner = TaskRunner.get("_text_runner")

    with st.container(border=True, key="vl_card_text"):
        st.markdown(
            f"""
        <p style='font-size: 20px;'>
        {t("This stage includes the following steps:")}
        <p style='font-size: 20px;'>
            1. {t("WhisperX word-level transcription")}<br>
            2. 掃描漏聽的段落並補進原文 SRT<br>
            3. {t("Download the source SRT and translate it manually")}<br>
            4. {t("Upload the translated SRT with the same indexes and timestamps")}<br>
            5. {t("Merging subtitles into the video")}
        """,
            unsafe_allow_html=True,
        )

        if runner.is_active or runner.is_done:
            _task_control_panel("_text_runner")
            return

        if os.path.exists(SUB_VIDEO_TMP):
            st.info(
                f"字幕影片正在輸出中，暫存檔大小：{_file_size_mb(SUB_VIDEO_TMP):.1f} MB"
            )
            return

        if os.path.exists(SUB_VIDEO):
            st.success(f"字幕影片已完成：{SUB_VIDEO} ({_file_size_mb(SUB_VIDEO):.1f} MB)")
            if load_key("burn_subtitles"):
                st.video(SUB_VIDEO)
            _download_file_button(
                SUB_VIDEO,
                "下載字幕影片 MP4",
                "video/mp4",
                "output_sub.mp4",
            )
            download_subtitle_zip_button(text="下載全部字幕檔 ZIP")
            with st.expander("重新修改字幕", expanded=False):
                st.info(
                    "如果翻譯字幕要重做，可以先下載原文 SRT，"
                    "再回到上傳翻譯 SRT 的步驟。這不會刪除 Whisper 原文 SRT。"
                )
                _download_whisper_source_srt()
                if st.button(
                    "回到上傳翻譯 SRT 步驟",
                    key="reset_manual_subtitle_outputs_from_done",
                    use_container_width=True,
                ):
                    _reset_manual_subtitle_outputs()
                    st.rerun()
            _archive_current_output("text_processing")
            return True

        if not os.path.exists(WHISPER_SRC_SRT):
            if st.button(
                t("Start Whisper Transcription"),
                key="whisper_srt_button",
                use_container_width=True,
            ):
                runner.start(_get_whisper_srt_steps())
                st.rerun()
            return

        _download_whisper_source_srt()

        if not os.path.exists(TRANS_SRT):
            _missed_speech_result()
            if st.button(
                "掃描漏聽的段落",
                key="missed_speech_button",
                use_container_width=True,
                help="再掃一次分離後的人聲，把原文 SRT 沒涵蓋到的說話段落補進去。"
                "掃描後原文 SRT 會變，請重新下載再翻譯。",
            ):
                runner.start(_get_missed_speech_steps())
                st.rerun()
            st.info("請下載原文 SRT，翻譯完成後上傳同時間軸的翻譯 SRT。")
            uploaded_srt = st.file_uploader(
                "上傳翻譯好的 SRT",
                type=["srt"],
                key="translated_srt_uploader",
            )
            if uploaded_srt:
                try:
                    import_translated_srt(uploaded_srt.getvalue())
                    st.success("翻譯字幕已上傳成功，接下來可以產生字幕影片。")
                    st.rerun()
                except SrtValidationError as exc:
                    st.error(str(exc))
                except UnicodeDecodeError:
                    st.error("上傳的 SRT 必須是 UTF-8 編碼。")
            return

        st.success("翻譯字幕已上傳，尚未產生字幕影片。")
        if st.button(
            "重新上傳翻譯 SRT",
            key="reset_uploaded_translation_before_video",
            use_container_width=True,
        ):
            _reset_manual_subtitle_outputs()
            st.rerun()
        if st.button(
            "產生字幕影片",
            key="manual_subtitle_video_button",
            use_container_width=True,
        ):
            runner.start(_get_manual_subtitle_video_steps())
            st.rerun()


# ─── Audio processing ───


def _get_audio_steps():
    """Return the audio/dubbing processing steps as (label, callable) list."""
    steps = [
        (
            t("Generate audio tasks and chunks"),
            lambda: (
                _8_1_audio_task.gen_audio_task_main(),
                _8_2_dub_chunks.gen_dub_chunks(),
            ),
        ),
        (t("Extract reference audio"), _9_refer_audio.extract_refer_audio_main),
        (t("Generate and merge audio files"), _10_gen_audio.gen_audio),
        (t("Merge full audio"), _11_merge_audio.merge_full_audio),
        (t("Merge final audio into video"), _12_dub_to_vid.merge_video_audio),
    ]
    return steps


def audio_processing_section():
    section_header(t("c. Dubbing"))
    runner = TaskRunner.get("_audio_runner")

    with st.container(border=True, key="vl_card_audio"):
        st.markdown(
            f"""
        <p style='font-size: 20px;'>
        {t("This stage includes the following steps:")}
        <p style='font-size: 20px;'>
            1. {t("Generate audio tasks and chunks")}<br>
            2. {t("Extract reference audio")}<br>
            3. {t("Generate and merge audio files")}<br>
            4. {t("Merge final audio into video")}
        """,
            unsafe_allow_html=True,
        )

        if runner.is_active or runner.is_done:
            _task_control_panel("_audio_runner")
            return

        if os.path.exists(DUB_VIDEO_TMP):
            st.info(
                f"配音影片正在輸出中，暫存檔大小：{_file_size_mb(DUB_VIDEO_TMP):.1f} MB"
            )
            return

        if os.path.exists(DUB_VIDEO):
            st.success(
                f"配音影片已完成：{DUB_VIDEO} ({_file_size_mb(DUB_VIDEO):.1f} MB)"
            )
            if load_key("burn_subtitles"):
                st.video(DUB_VIDEO)
            _download_file_button(
                DUB_VIDEO,
                "下載配音影片 MP4",
                "video/mp4",
                "output_dub.mp4",
            )
            if st.button(t("Delete dubbing files"), key="delete_dubbing_files"):
                delete_dubbing_files()
                st.rerun()
            _archive_current_output("audio_processing")
        else:
            if st.button(
                t("Start Audio Processing"), key="audio_processing_button"
            ):
                steps = _get_audio_steps()
                runner.start(steps)
                st.rerun()


# ─── Main ───


def main():
    apply_theme()
    welcome_text = t(
        'Hello, welcome to VideoLingo. If you encounter any issues, feel free to get instant answers with our Free QA Agent <a href="https://share.fastgpt.in/chat/share?shareId=066w11n3r9aq6879r4z0v9rh" target="_blank">here</a>! You can also try out our SaaS website at <a href="https://videolingo.io" target="_blank">videolingo.io</a> for free!'
    )
    render_hero(
        "下載或上傳影片，用 Whisper 聽寫成原文字幕，換上你翻譯好的 SRT，就能輸出字幕影片。"
    )
    with st.container(key="vl_notes"):
        with st.expander("使用提示", expanded=False):
            st.markdown(welcome_text, unsafe_allow_html=True)
    # add settings
    with st.sidebar:
        page_setting()
        st.markdown(STAR_BUTTON, unsafe_allow_html=True)
    with st.container(key="vl_layout"):
        video_col, steps_col = st.columns([11, 10], gap="large")
        with video_col:
            download_video_section()
        with steps_col:
            text_processing_section()
            audio_processing_section()


if __name__ == "__main__":
    main()
