# Local development and verification image. Install from the committed lockfile.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /uvx /bin/

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    UV_FROZEN=1 \
    UV_NO_SYNC=1 \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
COPY . .
RUN uv sync --frozen

# Each local backend process gets its own application key.
ENTRYPOINT ["sh", "-ec", "SECRET_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(32))'); export SECRET_KEY; exec \"$@\"", "changeguard-local"]
CMD ["sh", "-c", "alembic upgrade head && ruff check . && pytest -v"]
