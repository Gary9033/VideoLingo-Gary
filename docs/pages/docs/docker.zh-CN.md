# 用 Docker 运行 VideoLingo-Gary

请使用支持 BuildKit 的 Docker、Compose v2 和 Linux x86-64 容器。镜像使用当前目录里的 Gary 版源码，包含手动导入翻译字幕的功能。首次构建需要下载数 GB 的依赖，语音识别和时间对齐模型会在首次使用时下载。

```bash
git clone https://github.com/Gary9033/VideoLingo-Gary.git
cd VideoLingo-Gary
```

## 使用 CPU

```bash
docker compose up -d --build
```

打开 [http://localhost:8501](http://localhost:8501)。CPU 转录速度较慢。如果端口已占用，在项目根目录的 `.env` 中加入 `VIDEOLINGO_PORT=8502`，再运行一次启动命令。所有浏览器会话共用一个工作区，都能清空文件，建议仅限本机访问。

## 使用 NVIDIA 显卡

请使用支持所选 CUDA 版本的显卡驱动。Linux 用户需要配置 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)。Windows 用户可使用支持 [WSL 2 GPU 加速](https://docs.docker.com/desktop/features/gpu/) 的 Docker Desktop。

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
docker compose exec videolingo python -c "import torch; print(torch.version.cuda, torch.cuda.get_device_name(0))"
```

默认使用 CUDA 12.8。要使用 CUDA 12.6 或 12.9，在 `.env` 中加入 `CUDA_BACKEND=cu126` 或 `CUDA_BACKEND=cu129`，然后重新运行 GPU 构建命令。镜像会安装对应的 PyTorch 2.8、cuDNN 和 NPP。构建时无需显卡。FFmpeg 视频硬件编码需要另外开启，仅在显卡支持 NVENC 时启用 `ffmpeg_gpu`。

## 文件和更新

Compose 会挂载项目目录中的以下文件和文件夹。若与本地安装共用同一目录，请先备份已有的工作。

| 主机路径 | 内容 |
| --- | --- |
| `config.yaml` | 可写设置。请保护 API 密钥，提交代码前检查改动。 |
| `output/` | 当前影片、字幕和导出文件。在界面中清空影片也会清空主机上的这些文件。 |
| `history/` | 已归档的工作 |
| `runtime/` | 转录断点和字幕预览 |
| `_model_cache/` | Whisper、Hugging Face 和 PyTorch 模型缓存 |

用 `docker compose ps` 查看状态，用 `docker compose logs -f videolingo` 查看日志。执行 `docker compose down` 后，挂载的主机文件会保留。更新代码后，重新运行带 `--build` 的 CPU 或 GPU 启动命令。

## 直接使用 Docker

在项目根目录的 POSIX 终端中运行以下命令即可启动 GPU 容器。请在运行时挂载可写的 `config.yaml`。构建时已排除该文件，避免将本地密钥写入镜像。

```bash
docker build -t videolingo-gary --build-arg TORCH_BACKEND=cu128 .
docker run --rm --init --gpus all -p 127.0.0.1:8501:8501 \
  -v "$PWD/config.yaml:/app/config.yaml" -v "$PWD/output:/app/output" \
  -v "$PWD/history:/app/history" -v "$PWD/runtime:/app/runtime" \
  -v "$PWD/_model_cache:/app/_model_cache" videolingo-gary
```

使用 CPU 时，将构建参数改为 `--build-arg TORCH_BACKEND=cpu`，运行时去掉 `--gpus all`。
