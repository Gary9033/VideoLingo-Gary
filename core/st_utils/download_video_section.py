import os
import re
import shutil
import subprocess
import threading
import time
from time import sleep

import streamlit as st
from core._1_ytdlp import download_video_ytdlp, list_video_files
from core.utils import *
from core.st_utils.notify import notify
from core.st_utils.task_runner import active_task_label
from core.st_utils.theme import next_step_panel, section_header
from translations.translations import translate as t

OUTPUT_DIR = "output"
PENDING_DOWNLOAD = "_vl_pending_download"
DOWNLOAD_ERROR = "_vl_download_error"

# Every browser tab on this server shares output/, so only one of them may
# put a video there at a time. Module state outlives Streamlit reruns.
_source_lock = threading.Lock()
_source_job: dict = {}


def _busy_message() -> str | None:
    """Why the video can't be changed right now, or None."""
    if _source_lock.locked():
        job = dict(_source_job)
        seconds = int(time.monotonic() - job.get("since", time.monotonic()))
        return f"另一個分頁正在{job.get('kind', '放入')}影片（已經 {seconds} 秒），完成後這裡會自動更新。"
    label = active_task_label()
    if label:
        return f"背景還在處理「{label}」，等它完成或停止後才能換影片。"
    return None


def _run_exclusive(kind: str, work) -> bool:
    """Run work() while holding the video lock. False if someone else holds it."""
    if not _source_lock.acquire(blocking=False):
        return False
    _source_job.update(kind=kind, since=time.monotonic())
    try:
        work()
    finally:
        _source_job.clear()
        _source_lock.release()
    return True


@st.fragment(run_every=2)
def _wait_for_other_job():
    message = _busy_message()
    if message is None:
        st.rerun()
    st.info(message)


def download_video_section():
    section_header(t("a. Download or Upload Video"))
    with st.container(border=True, key="vl_card_download"):
        videos = list_video_files()
        if len(videos) == 1:
            st.video(videos[0])
            busy = _busy_message()
            if busy:
                st.caption(busy)
            if st.button(t("Delete and Reselect"), key="delete_video_button", disabled=bool(busy)):
                _clear_output()
            return True
        if len(videos) > 1:
            _too_many_videos(videos)
            return False
        with next_step_panel(
            "video",
            "放入要上字幕的影片",
            "貼上 YouTube 連結下載，或直接上傳影片檔。",
        ):
            _video_source_inputs()
        return False


def _empty_output_dir():
    """Keep the directory itself, which can be a Docker bind mount."""
    if os.path.islink(OUTPUT_DIR):
        raise OSError("Refusing to clear a symlinked output directory")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with os.scandir(OUTPUT_DIR) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)


def _clear_output():
    if not _run_exclusive("清除", _empty_output_dir):
        st.warning(_busy_message() or "另一個分頁正在處理影片，請稍後再試。")
        return
    sleep(1)
    st.rerun()


def _too_many_videos(videos):
    with next_step_panel(
        "video_conflict",
        "output 資料夾裡有好幾部影片",
        "一次只能處理一部。通常是兩個分頁同時下載或上傳造成的。清除後再重新放入一部。",
        tag="需要處理",
    ):
        st.markdown("\n".join(f"- `{os.path.basename(v)}`" for v in videos))
        busy = _busy_message()
        if busy:
            _wait_for_other_job()
        if st.button(
            "清除這些影片，重新選擇",
            key="clear_videos_button",
            type="primary",
            width="stretch",
            disabled=bool(busy),
        ):
            _clear_output()


def _video_source_inputs():
    pending = st.session_state.get(PENDING_DOWNLOAD)
    busy = None if pending else _busy_message()
    if busy:
        _wait_for_other_job()
    error = st.session_state.pop(DOWNLOAD_ERROR, None)
    if error:
        st.error(f"下載失敗：{error}")

    col1, col2 = st.columns([3, 1])
    with col1:
        url = st.text_input(t("Enter YouTube link:"), disabled=bool(pending or busy))
    with col2:
        res_dict = {
            "360p": "360",
            "1080p": "1080",
            "Best": "best"
        }
        target_res = load_key("ytb_resolution")
        res_options = list(res_dict.keys())
        default_idx = list(res_dict.values()).index(target_res) if target_res in res_dict.values() else 0
        res_display = st.selectbox(t("Resolution"), options=res_options, index=default_idx, disabled=bool(pending or busy))
        res = res_dict[res_display]

    clicked = st.button(
        "下載中…請稍候" if pending else t("Download Video"),
        key="download_button",
        type="primary",
        width="stretch",
        disabled=bool(pending or busy),
    )
    if clicked:
        if url.strip():
            # Rerun first so the button is drawn disabled while yt-dlp works.
            st.session_state[PENDING_DOWNLOAD] = (url.strip(), res)
            st.rerun()
        st.warning("先貼上 YouTube 連結。")

    uploaded_file = st.file_uploader(
        t("Or upload video"),
        type=load_key("allowed_video_formats") + load_key("allowed_audio_formats"),
        disabled=bool(pending or busy),
    )

    if pending:
        del st.session_state[PENDING_DOWNLOAD]
        _start_download(*pending)
    elif uploaded_file and not busy:
        _save_upload(uploaded_file)


def _start_download(url, res):
    error = None

    def work():
        nonlocal error
        if list_video_files():
            return  # another tab got there first; keep its video
        try:
            with st.spinner("下載影片中…（會先更新 yt-dlp，開始前停頓幾秒是正常的）"):
                download_video_ytdlp(url, resolution=res)
        except Exception as e:
            error = e
            notify("❌ 影片下載失敗", str(e))
        else:
            names = ", ".join(os.path.basename(v) for v in list_video_files())
            notify("✅ 影片下載完成", names or url)

    if not _run_exclusive("下載", work):
        st.warning(_busy_message() or "另一個分頁正在處理影片，請稍後再試。")
        return
    if error is not None:
        # Rerun so the button is drawn enabled again under the message.
        st.session_state[DOWNLOAD_ERROR] = str(error)
    st.rerun()


def _save_upload(uploaded_file):
    def work():
        if list_video_files():
            return  # another tab got there first; keep its video
        _empty_output_dir()

        raw_name = uploaded_file.name.replace(' ', '_')
        name, ext = os.path.splitext(raw_name)
        clean_name = re.sub(r'[^\w\-_\.]', '', name) + ext.lower()

        with open(os.path.join(OUTPUT_DIR, clean_name), "wb") as f:
            f.write(uploaded_file.getbuffer())

        if ext.lower().lstrip('.') in load_key("allowed_audio_formats"):
            convert_audio_to_video(os.path.join(OUTPUT_DIR, clean_name))

    if not _run_exclusive("上傳", work):
        st.warning(_busy_message() or "另一個分頁正在處理影片，請稍後再試。")
        return
    st.rerun()


def convert_audio_to_video(audio_file: str) -> str:
    output_video = os.path.join(OUTPUT_DIR, 'black_screen.mp4')
    if not os.path.exists(output_video):
        print(f"🎵➡️🎬 Converting audio to video with FFmpeg ......")
        ffmpeg_cmd = ['ffmpeg', '-y', '-f', 'lavfi', '-i', 'color=c=black:s=640x360', '-i', audio_file, '-shortest', '-c:v', 'libx264', '-c:a', 'aac', '-pix_fmt', 'yuv420p', output_video]
        subprocess.run(ffmpeg_cmd, check=True, capture_output=True, text=True, encoding='utf-8')
        print(f"🎵➡️🎬 Converted <{audio_file}> to <{output_video}> with FFmpeg\n")
        # delete audio file
        os.remove(audio_file)
    return output_video
