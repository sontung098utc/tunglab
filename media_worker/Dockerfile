FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    MEDIA_DATA_DIR=/data/media \
    MAX_CONCURRENT_RENDERS=1 \
    FFMPEG_THREADS=2

# Install FFmpeg and UTF-8 Vietnamese fonts (Noto Sans + DejaVu Sans) for libass & Pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fontconfig \
    fonts-dejavu-core \
    fonts-noto-core \
    ca-certificates \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py /app/app.py

RUN mkdir -p /data/media/output /data/media/music /data/media/tmp

EXPOSE 8000

# Single uvicorn worker so asyncio.Semaphore(MAX_CONCURRENT_RENDERS) strictly caps CPU/RAM usage
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
