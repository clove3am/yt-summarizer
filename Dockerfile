# syntax=docker/dockerfile:1

FROM python:3.15-slim

ARG YTDLP_VERSION=""
ARG APP_VERSION="dev"

LABEL org.opencontainers.image.title="yt-summarizer" \
      org.opencontainers.image.description="Paste your YouTube Watch Later links and get short, sponsor-free summaries." \
      org.opencontainers.image.source="https://github.com/clove3am/yt-summarizer" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${APP_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/app \
    PORT=8080

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates tzdata tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1000 --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
 && if [ -n "${YTDLP_VERSION}" ]; then pip install --no-cache-dir "yt-dlp==${YTDLP_VERSION}"; \
    else pip install --no-cache-dir --upgrade yt-dlp; fi \
 && python -c "import yt_dlp; print('yt-dlp', yt_dlp.version.__version__)"

COPY app ./app
COPY web ./web

RUN chown -R app:app /app

USER app
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=6s --start-period=15s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT','8080'), timeout=4)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "app"]
