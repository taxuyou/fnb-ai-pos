# --- UI builds -------------------------------------------------------------
# Each console is built in its own stage, so the three builds run in parallel
# and a change in one app does not rebuild the others. Only the static output
# (dist/) reaches the final image; Node and node_modules do not.
FROM node:24-slim AS ui-base
ENV NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    NPM_CONFIG_AUDIT=false
WORKDIR /ui

FROM ui-base AS ui-pos
COPY frontend/pip-pos/package.json frontend/pip-pos/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/pip-pos ./
RUN npm run build

FROM ui-base AS ui-hq
COPY frontend/hq-pos/package.json frontend/hq-pos/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/hq-pos ./
RUN npm run build

FROM ui-base AS ui-mobile
COPY frontend/pip-mobile/package.json frontend/pip-mobile/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/pip-mobile ./
RUN npm run build

# --- API -------------------------------------------------------------------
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

# The built consoles, served by the API at /pos/, /hq/ and /mobile/.
COPY --from=ui-pos /ui/dist /srv/ui/pos
COPY --from=ui-hq /ui/dist /srv/ui/hq
COPY --from=ui-mobile /ui/dist /srv/ui/mobile
ENV UI_DIST_ROOT=/srv/ui

USER app
EXPOSE 8000

# Apply migrations, load the synthetic data once, then serve. `exec` makes
# uvicorn PID 1 so it receives the stop signal and shuts down cleanly.
CMD ["sh", "-c", "alembic upgrade head && python -m app.seed --if-empty && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
