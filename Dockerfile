# syntax=docker/dockerfile:1
# Cap Business: the app only. Pages, their Git history and the data live in /data, mounted from the host.
# Pinned multi-arch index; install/build-and-push.sh passes the linux/amd64 manifest (legacy builder).
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

FROM ${PYTHON_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends git tzdata \
 && rm -rf /var/lib/apt/lists/*
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
RUN pip install uv==0.13.7
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY CHANGELOG.md ./
COPY images ./images
COPY src ./src
RUN uv sync --frozen --no-dev

ARG VERSION=dev
ARG CAP_COMMIT=dev
ARG BUILD_DATE=unknown
LABEL org.opencontainers.image.title="cap-business" \
      org.opencontainers.image.description="Displays HTML pages written by an AI and keeps their versions" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${CAP_COMMIT}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.licenses="MIT"
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Europe/Paris \
    CAP_COMMIT=${CAP_COMMIT}
# /data is not created here on purpose: without a mounted folder, the app refuses to start.
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4).read()"]
CMD ["python", "-m", "cap_business"]
