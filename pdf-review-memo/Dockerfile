FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 \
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
COPY pyproject.toml requirements.lock ./
RUN pip install -r requirements.lock
COPY app ./app
COPY scripts ./scripts
COPY examples ./examples
COPY README.md THIRD_PARTY.md ./
RUN pip install --no-deps . && useradd --uid 10001 --create-home review \
    && mkdir -p /app/data && chown -R review:review /app/data
USER review
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)"
CMD ["python", "-m", "app"]
