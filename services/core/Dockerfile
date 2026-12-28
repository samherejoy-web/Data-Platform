FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13.18-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock ./
# The libraries of one cloud: --extra aws or --extra azure. One server needs none.
ARG EXTRAS=""
RUN uv sync --locked --no-dev --no-install-project $EXTRAS
COPY src ./src
RUN uv sync --locked --no-dev --no-editable $EXTRAS

FROM python:3.13.18-slim-trixie
RUN useradd --system --uid 10001 --no-create-home prooflead
COPY --from=build /app/.venv /app/.venv
# The migrate service runs Alembic from this image.
WORKDIR /app
# COPY keeps the file modes of the host, and these can refuse other users.
# So the user of the container owns these files.
COPY --chown=10001 alembic.ini ./
COPY --chown=10001 migrations ./migrations
USER 10001
EXPOSE 8000
# No access log: it would record query strings, which can hold personal data.
CMD ["/app/.venv/bin/uvicorn", "prooflead.app:app_from_env", "--factory", \
     "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
