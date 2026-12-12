import os
import torch
from rich.console import Console
from rich import print as rprint
from demucs.pretrained import get_model
import lameenc
from demucs.audio import i16_pcm
from torch.cuda import is_available as is_cuda_available
from typing import Optional
from demucs.api import Separator
from demucs.apply import BagOfModels
import gc
from concurrent.futures import ThreadPoolExecutor
from core.utils.models import *

class PreloadedSeparator(Separator):
    def __init__(self, model: BagOfModels, shifts: int = 1, overlap: float = 0.25,
                 split: bool = True, segment: Optional[int] = None, jobs: int = 0):
        self._model, self._audio_channels, self._samplerate = model, model.audio_channels, model.samplerate
        device = "cuda" if is_cuda_available() else "mps" if torch.backends.mps.is_available() else "cpu"
        self.update_parameter(device=device, shifts=shifts, overlap=overlap, split=split,
                            segment=segment, jobs=jobs, progress=True, callback=None, callback_arg=None)

MP3_CHUNK_SECONDS = 30


def save_mp3(wav: torch.Tensor, path: str, samplerate: int,
             bitrate: int = 128, quality: int = 2):
    """Same output as demucs' save_audio(clip="rescale") to mp3, but streamed
    to LAME in chunks so memory stays small for long videos."""
    channels, total = wav.shape
    # prevent_clip("rescale") divides by one global factor, so it can be
    # applied chunk by chunk; this avoids full-length float/int16 copies.
    scale = max(1.01 * wav.abs().max().item(), 1)

    encoder = lameenc.Encoder()
    encoder.set_bit_rate(bitrate)
    encoder.set_in_sample_rate(samplerate)
    encoder.set_channels(channels)
    encoder.set_quality(quality)
    encoder.silence()

    step = samplerate * MP3_CHUNK_SECONDS
    with open(path, "wb") as f:
        for start in range(0, total, step):
            chunk = i16_pcm(wav[:, start:start + step] / scale)
            pcm = chunk.transpose(0, 1).contiguous().numpy()  # (T, C) interleaved
            f.write(encoder.encode(pcm.tobytes()))
        f.write(encoder.flush())


def demucs_audio():
    if os.path.exists(_VOCAL_AUDIO_FILE) and os.path.exists(_BACKGROUND_AUDIO_FILE):
        rprint(f"[yellow]⚠️ {_VOCAL_AUDIO_FILE} and {_BACKGROUND_AUDIO_FILE} already exist, skip Demucs processing.[/yellow]")
        return
    
    console = Console()
    os.makedirs(_AUDIO_DIR, exist_ok=True)
    
    console.print("🤖 Loading <htdemucs> model...")
    model = get_model('htdemucs')
    separator = PreloadedSeparator(model=model, shifts=1, overlap=0.25)
    
    console.print("🎵 Separating audio...")
    _, outputs = separator.separate_audio_file(_RAW_AUDIO_FILE)
    
    console.print("🎤🎹 Saving vocals and background tracks...")
    background = sum(audio for source, audio in outputs.items() if source != 'vocals')
    # lameenc releases the GIL, so the two MP3 encodes run in parallel. Each
    # track is fed to LAME in chunks: handing it a whole long video at once
    # makes LAME allocate one huge input buffer ("can't allocate in_buffer").
    with ThreadPoolExecutor(max_workers=2) as pool:
        saves = [
            pool.submit(save_mp3, outputs['vocals'].cpu(), _VOCAL_AUDIO_FILE, model.samplerate),
            pool.submit(save_mp3, background.cpu(), _BACKGROUND_AUDIO_FILE, model.samplerate),
        ]
        for save in saves:
            save.result()
    
    # Clean up memory
    del outputs, background, model, separator
    gc.collect()
    
    console.print("[green]✨ Audio separation completed![/green]")

if __name__ == "__main__":
    demucs_audio()
