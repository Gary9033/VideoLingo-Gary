import os, subprocess, time
from core._1_ytdlp import find_video_files
import cv2
import numpy as np
import platform
from core.utils import *

SRC_FONT_SIZE = 15
TRANS_FONT_SIZE = 17
FONT_NAME = 'Arial'
TRANS_FONT_NAME = 'Arial'

# Linux need to install google noto fonts: apt-get install fonts-noto
if platform.system() == 'Linux':
    FONT_NAME = 'NotoSansCJK-Regular'
    TRANS_FONT_NAME = 'NotoSansCJK-Regular'
# Mac OS has different font names
elif platform.system() == 'Darwin':
    FONT_NAME = 'Arial Unicode MS'
    TRANS_FONT_NAME = 'Arial Unicode MS'

SRC_FONT_COLOR = '&HFFFFFF'
SRC_OUTLINE_COLOR = '&H000000'
SRC_OUTLINE_WIDTH = 1
SRC_SHADOW_COLOR = '&H80000000'
TRANS_FONT_COLOR = '&H00FFFF'
TRANS_OUTLINE_COLOR = '&H000000'
TRANS_OUTLINE_WIDTH = 1 
TRANS_BACK_COLOR = '&H33000000'

OUTPUT_DIR = "output"
OUTPUT_VIDEO = f"{OUTPUT_DIR}/output_sub.mp4"
TEMP_OUTPUT_VIDEO = f"{OUTPUT_DIR}/output_sub.tmp.mp4"
SRC_SRT = f"{OUTPUT_DIR}/src.srt"
TRANS_SRT = f"{OUTPUT_DIR}/trans.srt"

# Constant-quality NVENC. On a 1080p test clip this matched libx264's default
# output in SSIM (0.9784 vs 0.9777) at about 3.4x the speed; NVENC's own
# default bitrate gave visibly lower quality.
NVENC_VIDEO_ARGS = ['-c:v', 'h264_nvenc', '-preset', 'p4', '-tune', 'hq',
                    '-rc', 'vbr', '-cq', '25', '-b:v', '0']


def subtitle_style(key, default):
    try:
        return load_key(f"subtitle_style.{key}")
    except Exception:
        return default


def get_subtitle_styles():
    source_font_name = subtitle_style("source_font_name", FONT_NAME)
    translated_font_name = subtitle_style("translated_font_name", TRANS_FONT_NAME)
    if platform.system() == 'Linux':
        source_font_name = 'NotoSansCJK-Regular'
        translated_font_name = 'NotoSansCJK-Regular'
    elif platform.system() == 'Darwin':
        source_font_name = 'Arial Unicode MS'
        translated_font_name = 'Arial Unicode MS'

    return {
        "source_font_size": subtitle_style("source_font_size", SRC_FONT_SIZE),
        "source_font_name": source_font_name,
        "source_font_color": subtitle_style("source_font_color", SRC_FONT_COLOR),
        "source_outline_color": subtitle_style("source_outline_color", SRC_OUTLINE_COLOR),
        "source_outline_width": subtitle_style("source_outline_width", SRC_OUTLINE_WIDTH),
        "source_shadow_color": subtitle_style("source_shadow_color", SRC_SHADOW_COLOR),
        "translated_font_size": subtitle_style("translated_font_size", TRANS_FONT_SIZE),
        "translated_font_name": translated_font_name,
        "translated_font_color": subtitle_style("translated_font_color", TRANS_FONT_COLOR),
        "translated_outline_color": subtitle_style("translated_outline_color", TRANS_OUTLINE_COLOR),
        "translated_outline_width": subtitle_style("translated_outline_width", TRANS_OUTLINE_WIDTH),
        "translated_background_color": subtitle_style("translated_background_color", TRANS_BACK_COLOR),
        "translated_margin_v": subtitle_style("translated_margin_v", 27),
    }
    
def build_subtitle_filter(src_srt, trans_srt, width, height, style):
    """The ffmpeg -vf chain that burns both subtitle tracks. Shared with the
    style preview so the preview is rendered exactly like the final video."""
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        f"subtitles={src_srt}:force_style='FontSize={style['source_font_size']},FontName={style['source_font_name']},"
        f"PrimaryColour={style['source_font_color']},OutlineColour={style['source_outline_color']},Outline={style['source_outline_width']},"
        f"ShadowColour={style['source_shadow_color']},BorderStyle=1',"
        f"subtitles={trans_srt}:force_style='FontSize={style['translated_font_size']},FontName={style['translated_font_name']},"
        f"PrimaryColour={style['translated_font_color']},OutlineColour={style['translated_outline_color']},Outline={style['translated_outline_width']},"
        f"BackColour={style['translated_background_color']},Alignment=2,MarginV={style['translated_margin_v']},BorderStyle=4'"
    )


def check_gpu_available():
    try:
        result = subprocess.run(['ffmpeg', '-encoders'], capture_output=True, text=True)
        return 'h264_nvenc' in result.stdout
    except:
        return False

def merge_subtitles_to_video():
    video_file = find_video_files()
    os.makedirs(os.path.dirname(OUTPUT_VIDEO), exist_ok=True)
    if os.path.exists(TEMP_OUTPUT_VIDEO):
        os.remove(TEMP_OUTPUT_VIDEO)

    # Check resolution
    if not load_key("burn_subtitles"):
        rprint("[bold yellow]Warning: A 0-second black video will be generated as a placeholder as subtitles are not burned in.[/bold yellow]")

        # Create a black frame
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        out = cv2.VideoWriter(TEMP_OUTPUT_VIDEO, fourcc, 1, (1920, 1080))
        out.write(frame)
        out.release()
        os.replace(TEMP_OUTPUT_VIDEO, OUTPUT_VIDEO)

        rprint("[bold green]Placeholder video has been generated.[/bold green]")
        return

    if not os.path.exists(SRC_SRT) or not os.path.exists(TRANS_SRT):
        rprint("Subtitle files not found in the 'output' directory.")
        exit(1)

    video = cv2.VideoCapture(video_file)
    TARGET_WIDTH = int(video.get(cv2.CAP_PROP_FRAME_WIDTH))
    TARGET_HEIGHT = int(video.get(cv2.CAP_PROP_FRAME_HEIGHT))
    video.release()
    rprint(f"[bold green]Video resolution: {TARGET_WIDTH}x{TARGET_HEIGHT}[/bold green]")
    # The source line follows the Japanese subtitle convention on screen;
    # src.srt itself stays as it is.
    from core.manual_subtitle import write_burn_source_srt
    burn_src_srt = write_burn_source_srt().as_posix()
    ffmpeg_cmd = [
        'ffmpeg', '-i', video_file,
        '-vf', build_subtitle_filter(
            burn_src_srt, TRANS_SRT, TARGET_WIDTH, TARGET_HEIGHT, get_subtitle_styles()
        ).encode('utf-8'),
    ]

    ffmpeg_gpu = load_key("ffmpeg_gpu")
    if ffmpeg_gpu:
        rprint("[bold green]will use GPU acceleration.[/bold green]")
        ffmpeg_cmd.extend(NVENC_VIDEO_ARGS)
    ffmpeg_cmd.extend(['-y', TEMP_OUTPUT_VIDEO])

    rprint("🎬 Start merging subtitles to video...")
    start_time = time.time()
    process = subprocess.Popen(ffmpeg_cmd)

    try:
        process.wait()
        if process.returncode == 0:
            os.replace(TEMP_OUTPUT_VIDEO, OUTPUT_VIDEO)
            rprint(f"\n✅ Done! Time taken: {time.time() - start_time:.2f} seconds")
        else:
            if os.path.exists(TEMP_OUTPUT_VIDEO):
                os.remove(TEMP_OUTPUT_VIDEO)
            rprint("\n❌ FFmpeg execution error")
    except Exception as e:
        rprint(f"\n❌ Error occurred: {e}")
        if process.poll() is None:
            process.kill()
        if os.path.exists(TEMP_OUTPUT_VIDEO):
            os.remove(TEMP_OUTPUT_VIDEO)

if __name__ == "__main__":
    merge_subtitles_to_video()
