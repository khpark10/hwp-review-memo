FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 TZ=Asia/Seoul \
    APP_HOST=0.0.0.0 DATA_DIR=/app/data HOME=/tmp/review-home
ARG H2O_VERSION=v0.8.0
ARG H2O_SHA256=f36c19fa6b7dff1cf34114d926bdc088e6bcfa7fdc93d67eaafd3f572be1d62c
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer libreoffice-java-common default-jre-headless fonts-nanum fonts-noto-cjk \
    fontconfig curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN curl -fL --retry 3 "https://github.com/ebandal/H2Orestart/releases/download/${H2O_VERSION}/H2Orestart.oxt" -o /tmp/H2Orestart.oxt \
    && echo "${H2O_SHA256}  /tmp/H2Orestart.oxt" | sha256sum -c - \
    && HOME=/root unopkg add --shared --force --suppress-license /tmp/H2Orestart.oxt \
    && rm /tmp/H2Orestart.oxt
WORKDIR /app
# PYTHONPATH: scripts under /app/scripts must import /app/app, not an older site-packages copy.
# APP_DEFAULT_PASSWORD: initial access password when APP_PASSWORD is blank; change it in the web UI.
ENV PYTHONPATH=/app APP_DEFAULT_PASSWORD=1q2w3e4r
COPY pyproject.toml requirements.lock ./
RUN pip install -r requirements.lock
COPY app ./app
COPY scripts ./scripts
COPY examples ./examples
COPY README.md THIRD_PARTY.md .env.example ./
RUN pip install --no-deps . && useradd --uid 10001 --create-home review \
    && mkdir -p /app/data && chown -R review:review /app/data
# 화면 맨 아래 버전 표시용(커밋·커밋 시각·빌드 시각). 값이 빌드마다 바뀌므로 무거운 층 뒤에 둔다.
#   docker build --build-arg SOURCE_REVISION=$(git rev-parse --short HEAD) \
#     --build-arg SOURCE_DATE=$(git log -1 --format=%cI) --build-arg BUILD_TIME=$(date -Iseconds) .
ARG SOURCE_REVISION=unknown
ARG SOURCE_DATE=
ARG BUILD_TIME=
LABEL org.opencontainers.image.source="https://github.com/khpark10/hwp-review-memo" \
      org.opencontainers.image.title="PDF Review Memo" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.created="${BUILD_TIME}"
ENV APP_SOURCE_REVISION=${SOURCE_REVISION} APP_SOURCE_DATE=${SOURCE_DATE} APP_BUILD_TIME=${BUILD_TIME}
USER review
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)"
ENTRYPOINT ["python", "/app/scripts/container_entrypoint.py"]
CMD ["python", "-m", "app"]

FROM base AS test
COPY --chown=review:review tests ./tests
ENV REAL_CONVERTER_TEST=1
RUN pytest -p no:cacheprovider -o addopts='' -q
RUN python scripts/smoke_conversion.py

FROM base AS runtime
