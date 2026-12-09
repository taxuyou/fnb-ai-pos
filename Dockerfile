FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

# The service runs as an unprivileged user; the code stays owned by root.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /srv/app

# Dependencies and the package itself, as declared in pyproject.toml.
# The build leftovers are removed so the working directory holds source only.
COPY pyproject.toml ./
COPY app ./app
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install . && rm -rf build ./*.egg-info

COPY alembic.ini ./
COPY alembic ./alembic

USER app
EXPOSE 8000

# Apply migrations, load the synthetic data once, then serve. `exec` makes
# uvicorn PID 1 so it receives the stop signal and shuts down cleanly.
CMD ["sh", "-c", "alembic upgrade head && python -m app.seed --if-empty && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
