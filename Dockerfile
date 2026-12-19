FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    XEN_WORKSPACE=/workspace \
    XEN_DATA_DIR=/data

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends bash ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# The sandbox runs as an unprivileged user that owns only its own workspace.
RUN useradd --create-home --shell /bin/bash xen \
    && mkdir -p /workspace /data \
    && chown -R xen:xen /workspace /data /app
USER xen

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status==200 else 1)"

CMD ["sh", "-c", "uvicorn xen2.app:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
