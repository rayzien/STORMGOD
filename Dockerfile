FROM python:3.11-slim

WORKDIR /app

ENV DOCKER=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# Install minimal runtime dependencies (TLS certs + ffmpeg for media downloads)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Ensure runtime writable folders exist on fresh cloud deploys
RUN mkdir -p /app/data /app/downloads/music /app/downloads/video /app/messages

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy project source and web assets
COPY . .

# Local HTTP+WS ports & Render $PORT
EXPOSE 8085 8086 10000

# Run unbuffered worker
CMD ["python", "-u", "main.py"]
