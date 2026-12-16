# Run VideoLingo-Gary with Docker

Use Docker with BuildKit, Compose v2 and Linux x86-64 containers. The image builds the files in your checkout, including Gary's manual SRT workflow. The first build downloads several GB of dependencies. Speech and alignment models download on first use.

```bash
git clone https://github.com/Gary9033/VideoLingo-Gary.git
cd VideoLingo-Gary
```

## Start on CPU

```bash
docker compose up -d --build
```

Open [http://localhost:8501](http://localhost:8501). CPU transcription can be slow. To change the host port, add `VIDEOLINGO_PORT=8502` to `.env` and run the same command again. Keep the service on localhost. All sessions share one workspace and can clear its files.

## Start with an NVIDIA GPU

Use a driver that supports the selected CUDA version. On Linux, install and configure the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html). On Windows, use Docker Desktop with [WSL 2 GPU support](https://docs.docker.com/desktop/features/gpu/).

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
docker compose exec videolingo python -c "import torch; print(torch.version.cuda, torch.cuda.get_device_name(0))"
```

The GPU build defaults to CUDA 12.8. To select CUDA 12.6 or 12.9, set `CUDA_BACKEND=cu126` or `CUDA_BACKEND=cu129` in `.env` and rerun the GPU build. The image installs PyTorch 2.8, cuDNN and NPP for the chosen backend. GPU selection works even when building on a machine without a GPU. FFmpeg hardware encoding is a separate setting. Leave `ffmpeg_gpu` off unless the GPU supports NVENC.

## Files and updates

Compose mounts these paths from the project directory. Back up any existing work before using the same directory with another installation.

| Host path | Contents |
| --- | --- |
| `config.yaml` | Writable settings. Keep your keys private and review changes before committing. |
| `output/` | Current video, subtitles and exports. Clearing a video also clears these files on the host. |
| `history/` | Archived work |
| `runtime/` | Transcription checkpoints and subtitle previews |
| `_model_cache/` | Whisper, Hugging Face and PyTorch downloads |

Check startup with `docker compose ps` and `docker compose logs -f videolingo`. Stop with `docker compose down`. Host files remain in place. After updating the source, rerun the CPU or GPU start command with `--build`.

## Without Compose

For a standalone GPU container, run the following in a POSIX shell from the checkout. Mount your writable `config.yaml` at runtime. It is excluded from the build context so local API keys stay out of the image.

```bash
docker build -t videolingo-gary --build-arg TORCH_BACKEND=cu128 .
docker run --rm --init --gpus all -p 127.0.0.1:8501:8501 \
  -v "$PWD/config.yaml:/app/config.yaml" -v "$PWD/output:/app/output" \
  -v "$PWD/history:/app/history" -v "$PWD/runtime:/app/runtime" \
  -v "$PWD/_model_cache:/app/_model_cache" videolingo-gary
```

For CPU, build with `--build-arg TORCH_BACKEND=cpu` and omit `--gpus all`.
