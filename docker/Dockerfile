FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data

RUN groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid appuser --create-home appuser \
    && mkdir -p /app/data /app/workspace \
    && chown -R appuser:appuser /app

COPY pyproject.toml uv.lock ./
COPY src ./src

RUN uv sync --frozen --no-dev \
    && chown -R appuser:appuser /app

ENV PATH="/app/.venv/bin:$PATH"

VOLUME ["/app/data"]
USER appuser

FROM base AS server
COPY server_resources /app/server_resources
EXPOSE 8000
CMD ["uvicorn", "openproject_chain.server.app:app", "--host", "0.0.0.0", "--port", "8000"]

FROM base AS client
EXPOSE 8080
CMD ["uvicorn", "openproject_chain.client_web.app:app", "--host", "0.0.0.0", "--port", "8080"]
