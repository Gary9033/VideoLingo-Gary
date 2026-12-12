import platform
import os
import subprocess

import cv2
import numpy as np
from rich.console import Console

from core._1_ytdlp import find_video_files
from core._7_sub_into_vid import NVENC_VIDEO_ARGS
from core.asr_backend.audio_preprocess import normalize_audio_volume
from core.utils import *
from core.utils.models import *

console = Console()

DUB_VIDEO = "output/output_dub.mp4"
DUB_VIDEO_TMP = "output/output_dub.tmp.mp4"
DUB_SUB_FILE = 'output/dub.srt'
DUB_AUDIO = 'output/dub.mp3'

TRANS_FONT_SIZE = 17
TRANS_FONT_NAME = 'Arial'
if platform.system() == 'Linux':
    TRANS_FONT_NAME = 'NotoSansCJK-Regular'
if platform.system() == 'Darwin':
    TRANS_FONT_NAME = 'Arial Unicode MS'

TRANS_FONT_COLOR = '&H00FFFF'
TRANS_OUTLINE_COLOR = '&H000000'
TRANS_OUTLINE_WIDTH = 1 
TRANS_BACK_COLOR = '&H33000000'


def subtitle_style(key, default):
    try:
        return load_key(f"subtitle_style.{key}")
    except Exception:
        return default


def get_translated_subtitle_style():
    font_name = subtitle_style("translated_font_name", TRANS_FONT_NAME)
    if platform.system() == 'Linux':
        font_name = 'NotoSansCJK-Regular'
    elif platform.system() == 'Darwin':
        font_name = 'Arial Unicode MS'

    return {
        "font_size": subtitle_style("translated_font_size", TRANS_FONT_SIZE),
        "font_name": font_name,
        "font_color": subtitle_style("translated_font_color", TRANS_FONT_COLOR),
        "outline_color": subtitle_style("translated_outline_color", TRANS_OUTLINE_COLOR),
        "outline_width": subtitle_style("translated_outline_width", TRANS_OUTLINE_WIDTH),
        "background_color": subtitle_style("translated_background_color", TRANS_BACK_COLOR),
        "margin_v": subtitle_style("translated_margin_v", 27),
    }

def merge_video_audio():
    """Merge video and audio, and reduce video volume"""
    VIDEO_FILE = find_video_files()
    background_file = _BACKGROUND_AUDIO_FILE
    if os.path.exists(DUB_VIDEO_TMP):
        os.remove(DUB_VIDEO_TMP)
    
    if not load_key("burn_subtitles"):
        rprint("[bold yellow]Warning: A 0-second black video will be generated as a placeholder as subtitles are not burned in.[/bold yellow]")

        # Create a black frame
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(DUB_VIDEO_TMP, fourcc, 1, (1920, 1080))
        out.write(frame)
        out.release()
        os.replace(DUB_VIDEO_TMP, DUB_VIDEO)

        rprint("[bold green]Placeholder video has been generated.[/bold green]")
        return

    # Normalize dub audio
    normalized_dub_audio = 'output/normalized_dub.wav'
    normalize_audio_volume(DUB_AUDIO, normalized_dub_audio)
    
    # Merge video and audio with translated subtitles
    video = cv2.VideoCapture(VIDEO_FILE)
    TARGET_WIDTH = int(video.get(cv2.CAP_PROP_FRAME_WIDTH))
    TARGET_HEIGHT = int(video.get(cv2.CAP_PROP_FRAME_HEIGHT))
    video.release()
    rprint(f"[bold green]Video resolution: {TARGET_WIDTH}x{TARGET_HEIGHT}[/bold green]")
    style = get_translated_subtitle_style()
    
    subtitle_filter = (
        f"subtitles={DUB_SUB_FILE}:force_style='FontSize={style['font_size']},"
        f"FontName={style['font_name']},PrimaryColour={style['font_color']},"
        f"OutlineColour={style['outline_color']},OutlineWidth={style['outline_width']},"
        f"BackColour={style['background_color']},Alignment=2,MarginV={style['margin_v']},BorderStyle=4'"
    )
    
    cmd = [
        'ffmpeg', '-y', '-i', VIDEO_FILE, '-i', background_file, '-i', normalized_dub_audio,
        '-filter_complex',
        f'[0:v]scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease,'
        f'pad={TARGET_WIDTH}:{TARGET_HEIGHT}:(ow-iw)/2:(oh-ih)/2,'
        f'{subtitle_filter}[v];'
        f'[1:a][2:a]amix=inputs=2:duration=first:dropout_transition=3[a]'
    ]

    if load_key("ffmpeg_gpu"):
        rprint("[bold green]Using GPU acceleration...[/bold green]")
        cmd.extend(['-map', '[v]', '-map', '[a]', *NVENC_VIDEO_ARGS])
    else:
        cmd.extend(['-map', '[v]', '-map', '[a]'])
    
    cmd.extend(['-c:a', 'aac', '-b:a', '96k', DUB_VIDEO_TMP])
    
    result = subprocess.run(cmd)
    if result.returncode != 0:
        if os.path.exists(DUB_VIDEO_TMP):
            os.remove(DUB_VIDEO_TMP)
        raise RuntimeError("FFmpeg failed to merge dubbed video.")
    os.replace(DUB_VIDEO_TMP, DUB_VIDEO)
    rprint(f"[bold green]Video and audio successfully merged into {DUB_VIDEO}[/bold green]")

if __name__ == '__main__':
    merge_video_audio()
