# syntax=docker/dockerfile:1
ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-alpine
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
RUN apk add --no-cache ca-certificates
# uv static binaries (alpine tag provides musl-compatible build)
COPY --from=ghcr.io/astral-sh/uv:alpine /usr/local/bin/uv /usr/local/bin/uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY tikstractormf ./tikstractormf
RUN apk add --no-cache --virtual .build-deps build-base python3-dev \
    && uv sync --frozen --no-dev \
    && apk del .build-deps
ENV PATH="/app/.venv/bin:$PATH"
USER 1000
ENTRYPOINT ["tikstractormf"]
