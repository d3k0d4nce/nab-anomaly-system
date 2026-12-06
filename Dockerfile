FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libgomp1 git ca-certificates default-jre-headless fonts-dejavu-core \
        libharfbuzz0b libfontconfig1 libfreetype6 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY pyproject.toml README.md config.yaml ./
COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
RUN pip install -e . --no-build-isolation

RUN mkdir -p data/raw data/processed artifacts/detectors artifacts/models \
    reports/figures logs

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
