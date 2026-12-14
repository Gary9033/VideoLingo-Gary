import os, shutil, sys, time
from pathlib import Path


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
from core.st_utils.theme import (
    STAR_BUTTON,
    apply_theme,
    clear_stamp,
    combo_meter,
    next_step_panel,
    render_hero,
    section_header,
    step_track,
)
from core.manual_subtitle import (
    SrtValidationError,
    generate_whisper_src_srt,
    import_translated_srt,
    merge_manual_subtitles_to_video,
    srt_time,
)
from core._1_ytdlp import find_video_files
from core import hallucination_check
from core.recover_missed_speech import REPORT_DIR, REVIEW_SRT, recover_into_source_srt
from core.utils.models import _2_CLEANED_CHUNKS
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


def _download_file_button(
    path: str, label: str, mime: str, file_name: str | None = None, primary: bool = False
):
    if not os.path.exists(path):
        return
    with open(path, "rb") as file:
        data = file.read()
    st.download_button(
        label=label,
        data=data,
        file_name=file_name or os.path.basename(path),
        mime=mime,
        type="primary" if primary else "secondary",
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


def _back_to_transcription(section_key: str):
    """Drop the transcription so it can be redone, e.g. in another language.
    The extracted and separated audio stays: it does not depend on the language."""
    with st.expander("選錯識別語言？回到聽寫前", expanded=False):
        st.warning(
            "這會刪除原文 Whisper SRT、漏聽掃描結果，以及已上傳的翻譯 SRT 和字幕影片，"
            "回到「開始聽寫」之前。已分離的音訊會保留，重新聽寫時不用再分離一次。"
        )
        st.caption(f"目前的識別語言：{load_key('whisper.language')}。請先在左側設定改成正確的語言，再按下面的按鈕。")
        if st.button(
            "回到聽寫前",
            key=f"{section_key}_back_to_transcription",
            use_container_width=True,
        ):
            _reset_manual_subtitle_outputs()
            _remove_existing_files([WHISPER_SRC_SRT, _2_CLEANED_CHUNKS])
            shutil.rmtree(REPORT_DIR, ignore_errors=True)
            _remove_existing_files(
                [
                    str(hallucination_check.REPORT_JSON),
                    str(hallucination_check.REVIEW_SRT),
                    str(hallucination_check.WHISPER_RESULT),
                ]
            )
            st.rerun()


def _download_whisper_source_srt(primary: bool = False):
    _download_file_button(
        WHISPER_SRC_SRT,
        "下載原文 Whisper SRT",
        "application/x-subrip",
        "whisper_src.srt",
        primary=primary,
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


def _show_clear_stamp(runner_key: str):
    """FULL COMBO stamp, once, right after a task of this section finished."""
    done = st.session_state.pop(f"{runner_key}_cleared", None)
    if done:
        st.markdown(clear_stamp(done), unsafe_allow_html=True)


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

    labels = runner.step_labels
    current = max(runner.current_step, 0)

    if state in ("running", "paused"):
        st.markdown(combo_meter(labels, current, current), unsafe_allow_html=True)
        if state == "paused":
            st.warning(f"⏸️ {t('Paused')} {step_text}")
        else:
            st.caption(f"⏳ {t('Running...')} {step_text}")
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
        st.markdown(combo_meter(labels, len(labels), None), unsafe_allow_html=True)
        # The section shows the clear stamp once on its next render.
        st.session_state[f"{runner_key}_cleared"] = len(labels)
        runner.reset()
        time.sleep(0.5)
        st.rerun(scope="app")

    elif state == "stopped":
        st.markdown(combo_meter(labels, current, None), unsafe_allow_html=True)
        st.warning(f"⏹️ {t('Task stopped')} {step_text}")
        if st.button(t("OK"), key=f"{runner_key}_ack_stop", use_container_width=True):
            runner.reset()
            st.rerun(scope="app")

    elif state == "error":
        st.markdown(combo_meter(labels, current, current, miss=True), unsafe_allow_html=True)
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
        (HALLUCINATION_STEP, isolated(hallucination_check.check_source_srt)),
    ]
    return steps


HALLUCINATION_STEP = "檢查可能是幻聽的句子"
SRT_READY_MESSAGE = ("轉錄完成，原文 SRT 可以下載了", "回到網頁下載原文 SRT，翻譯後再上傳。")


def _get_missed_speech_steps():
    # The scan changes the source SRT, so check it again afterwards.
    return [
        ("掃描漏聽的段落並補進原文 SRT", isolated(recover_into_source_srt)),
        (HALLUCINATION_STEP, isolated(hallucination_check.check_source_srt)),
    ]


def _hallucination_result():
    """Lines the check marked as probably made up by Whisper. Marks only."""
    marked = hallucination_check.read_report()
    if not marked:
        return
    with st.expander(f"⚠ 可能是幻聽：{len(marked)} 句", expanded=False):
        st.caption(
            "Whisper 有時會寫出沒人說的字，例如一直重複同一個詞，或在沒聲音的地方冒出字。"
            "這些句子沒有被改動，翻譯時請對照影片看一下，該刪的刪、該改的改。"
        )
        st.dataframe(
            [
                {
                    "時間": srt_time(item["start"])[:8],
                    "第幾句": item["index"],
                    "字幕": item["text"],
                    "原因": "；".join(item["reasons"]),
                }
                for item in marked
            ],
            hide_index=True,
            use_container_width=True,
        )
        _download_file_button(
            str(hallucination_check.REVIEW_SRT),
            "下載這些句子（SRT，可在播放器裡跳到那幾個時間點）",
            "application/x-subrip",
            "hallucination.review.srt",
        )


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
        _show_clear_stamp("_text_runner")
        st.markdown(
            step_track(
                [
                    t("WhisperX word-level transcription"),
                    "掃描漏聽的段落並補進原文 SRT",
                    t("Download the source SRT and translate it manually"),
                    t("Upload the translated SRT with the same indexes and timestamps"),
                    t("Merging subtitles into the video"),
                ],
                _text_steps_done(),
            ),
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
            _subtitle_video_done()
            return True

        if not os.path.exists(WHISPER_SRC_SRT):
            _transcribe_stage(runner)
            return

        if os.path.exists(TRANS_SRT):
            _burn_subtitles_stage(runner)
            return

        _translate_stage()
        _hallucination_result()
        _missed_speech_result()
        if st.button(
            "重新掃描漏聽的段落",
            key="missed_speech_button",
            use_container_width=True,
            help="再掃一次分離後的人聲，把原文 SRT 沒涵蓋到的說話段落補進去。"
            "掃描後原文 SRT 會變，請重新下載再翻譯。",
        ):
            runner.start(_get_missed_speech_steps(), SRT_READY_MESSAGE)
            st.rerun()
        _back_to_transcription("text_transcribed")


def _has_video() -> bool:
    try:
        find_video_files()
        return True
    except Exception:
        return False


def _transcribe_stage(runner):
    if not _has_video():
        # The video panel on the left is the step to do; keep this one quiet.
        recognition_language_picker()
        st.button(
            "放入影片後才能開始轉錄",
            key="whisper_srt_button",
            disabled=True,
            use_container_width=True,
        )
        return
    with next_step_panel(
        "transcribe",
        "聽寫原文字幕",
        "Whisper 會照影片裡說的語言，一句一句寫下來。",
    ):
        language = recognition_language_picker()
        if st.button(
            f"用{language}開始轉錄",
            key="whisper_srt_button",
            type="primary",
            use_container_width=True,
        ):
            runner.start(_get_whisper_srt_steps(), SRT_READY_MESSAGE)
            st.rerun()


def _translate_stage():
    with next_step_panel(
        "translate",
        "翻譯原文字幕",
        f"原文 {_srt_count(WHISPER_SRC_SRT)} 句。下載後照編號翻好，"
        "再把時間軸不變的翻譯 SRT 傳回來。",
    ):
        _download_whisper_source_srt(primary=True)
        uploaded_srt = st.file_uploader(
            "上傳翻譯好的 SRT",
            type=["srt"],
            key="translated_srt_uploader",
        )
        if uploaded_srt:
            try:
                import_translated_srt(uploaded_srt.getvalue())
                st.rerun()
            except SrtValidationError as exc:
                st.error(str(exc))
            except UnicodeDecodeError:
                st.error("上傳的 SRT 必須是 UTF-8 編碼。")


def _subtitle_video_done():
    if load_key("burn_subtitles"):
        st.video(SUB_VIDEO)
    with next_step_panel(
        "sub_done",
        "字幕影片完成",
        f"{os.path.basename(SUB_VIDEO)}，{_file_size_mb(SUB_VIDEO):.1f} MB。",
        tag="破關",
    ):
        _download_file_button(
            SUB_VIDEO, "下載字幕影片 MP4", "video/mp4", "output_sub.mp4", primary=True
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
    _back_to_transcription("text_done")
    _archive_current_output("text_processing")

def _srt_count(path) -> int:
    return Path(path).read_text(encoding="utf-8-sig").count(" --> ")


def _text_steps_done() -> int:
    """How many of the five subtitle steps the files on disk show as done."""
    if os.path.exists(SUB_VIDEO):
        return 5
    if os.path.exists(TRANS_SRT):
        return 4
    if os.path.exists(WHISPER_SRC_SRT):
        return 2
    return 0


def _burn_subtitles_stage(runner):
    """Translation is in: burning it into the video is the only thing left."""
    with next_step_panel(
        "burn",
        "把字幕燒進影片",
        f"翻譯 {_srt_count(TRANS_SRT)} 句已對上原文的時間軸，按下去就開始輸出。",
        tag="最後一關",
    ):
        if st.button(
            "產生字幕影片",
            key="manual_subtitle_video_button",
            type="primary",
            use_container_width=True,
        ):
            runner.start(
                _get_manual_subtitle_video_steps(),
                ("字幕影片產生完成", "可以回到網頁預覽或下載字幕影片了。"),
            )
            st.rerun()
    with st.expander("翻譯要改？重新上傳或回到前面的步驟", expanded=False):
        _download_whisper_source_srt()
        if st.button(
            "重新上傳翻譯 SRT",
            key="reset_uploaded_translation_before_video",
            use_container_width=True,
        ):
            _reset_manual_subtitle_outputs()
            st.rerun()
    _back_to_transcription("text_transcribed")


# ─── Audio processing ───


DUB_DONE_MESSAGE = ("配音影片產生完成", "可以回到網頁預覽或下載配音影片了。")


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
        _show_clear_stamp("_audio_runner")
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
            if load_key("burn_subtitles"):
                st.video(DUB_VIDEO)
            with next_step_panel(
                "dub_done",
                "配音影片完成",
                f"{os.path.basename(DUB_VIDEO)}，{_file_size_mb(DUB_VIDEO):.1f} MB。",
                tag="破關",
            ):
                _download_file_button(
                    DUB_VIDEO, "下載配音影片 MP4", "video/mp4", "output_dub.mp4", primary=True
                )
            if st.button(t("Delete dubbing files"), key="delete_dubbing_files"):
                delete_dubbing_files()
                st.rerun()
            _archive_current_output("audio_processing")
            return

        # Dubbing is optional: it gets a (still) panel only once the subtitle
        # video is out, so it never competes with the main path.
        if not os.path.exists(SUB_VIDEO):
            if st.button(t("Start Audio Processing"), key="audio_processing_button"):
                runner.start(_get_audio_steps(), DUB_DONE_MESSAGE)
                st.rerun()
            return
        with next_step_panel(
            "dub",
            "幫影片配音",
            "用翻譯字幕產生配音，再合成到影片裡。不需要配音可以略過。",
            tag="加分關",
            now=False,
        ):
            if st.button(
                t("Start Audio Processing"),
                key="audio_processing_button",
                type="primary",
                use_container_width=True,
            ):
                runner.start(_get_audio_steps(), DUB_DONE_MESSAGE)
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
