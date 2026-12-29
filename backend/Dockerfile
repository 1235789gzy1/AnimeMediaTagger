FROM python:3.11-slim

ARG ORT_BACKEND=cpu

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Install FFmpeg (with Intel VA-API support for i7-8700), NTFS-3G & util-linux (lsblk/mount for external NTFS HDDs)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libva-drm2 \
    intel-media-va-driver \
    ntfs-3g \
    util-linux \
    libgomp1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt \
    && if [ "$ORT_BACKEND" = "cuda" ]; then \
         pip uninstall -y onnxruntime && pip install --force-reinstall --no-deps onnxruntime-gpu && pip install "nvidia-cudnn-cu12" "nvidia-cublas-cu12"; \
       elif [ "$ORT_BACKEND" = "openvino" ]; then \
         pip uninstall -y onnxruntime && pip install --force-reinstall onnxruntime-openvino; \
       fi

COPY app /app/app
COPY static /app/static

EXPOSE 8788

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8788"]
