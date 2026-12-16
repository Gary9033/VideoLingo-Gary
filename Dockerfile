FROM python:3.10-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    XDG_CACHE_HOME=/app/_model_cache \
    HF_HOME=/app/_model_cache/huggingface \
    TORCH_HOME=/app/_model_cache/torch

WORKDIR /app
# WhisperX probes its download mirrors with ping. FFmpeg also supplies the
# shared libraries used by TorchCodec and the libass subtitle renderer.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates ffmpeg fontconfig fonts-noto-cjk iputils-ping \
        libgl1 libglib2.0-0 libgomp1 libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

# WhisperX alignment and g2p-en need these NLTK resources. Keep them in a
# trusted location, independent of the permissions on the host model cache.
# g2p-en also checks for the original ZIP archives on import.
RUN umask 022 && python - <<'PY'
import hashlib
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

base = "https://raw.githubusercontent.com/nltk/nltk_data/550b6625bcef1f2abff2ff770a5a0d272c9c6b2a/packages/"
resources = {
    "tokenizers/punkt_tab": "e57f64187974277726a3417ca6f181ec5403676c717672eef6a748a7b20e0106",
    "corpora/cmudict": "d07cca47fd72ad32ea9d8ad1219f85301eeaf4568f8b6b73747506a71fb5afd6",
    "taggers/averaged_perceptron_tagger": "e1f13cf2532daadfd6f3bc481a49859f0b8ea6432ccdcd83e6a49a5f19008de9",
    "taggers/averaged_perceptron_tagger_eng": "6025f530624335c67d6547d44757b357b4e79bae030a0383e9887a92c1718f0b",
}
for name, digest in resources.items():
    path = Path("/usr/local/share/nltk_data") / (name + ".zip")
    path.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(base + name + ".zip", timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Invalid NLTK archive for {name}")
    path.write_bytes(data)
    with ZipFile(path) as archive:
        archive.extractall(path.parent)
PY

# Select the wheels at build time, even when the builder has no GPU.
# Demucs 4.1 provides demucs.api.Separator without the old torchaudio cap.
ARG TORCH_BACKEND=cu128
COPY requirements.txt ./
# CUDA TorchCodec also links to libnppicc, which PyTorch does not install.
RUN case "$TORCH_BACKEND" in \
        cpu)   set -- ;; \
        cu126) set -- nvidia-npp-cu12==12.3.1.54 ;; \
        cu128) set -- nvidia-npp-cu12==12.3.3.100 ;; \
        cu129) set -- nvidia-npp-cu12==12.4.1.87 ;; \
        *) echo "Unsupported TORCH_BACKEND" >&2; exit 1 ;; \
    esac \
    && python -m pip install --no-cache-dir uv==0.13.9 \
    && uv pip install --system --no-cache --torch-backend "$TORCH_BACKEND" \
        -r requirements.txt torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0 \
        torchcodec==0.7.0 whisperx==3.8.6 demucs==4.1.0 ctranslate2==4.6.3 \
        'transformers<5' 'setuptools<81' rich fonttools "$@" \
    && if [ "$TORCH_BACKEND" != cpu ]; then \
        printf '%s\n' /usr/local/lib/python*/site-packages/nvidia/*/lib > /etc/ld.so.conf.d/nvidia-wheels.conf \
        && ldconfig; \
    fi \
    && python -m pip check \
    && python -c "from demucs.api import Separator; import torchcodec, whisperx.audio, cv2"

ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility,video

# Build the checked-out Gary version. Mount the writable config.yaml at runtime.
COPY . .

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"]
CMD ["python", "-m", "streamlit", "run", "st.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true", "--server.fileWatcherType=none"]
