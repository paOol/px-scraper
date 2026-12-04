# The solver for JavaScript bot checks: one binary for the image's CPU type. From sharp-search (MIT).
FROM --platform=$BUILDPLATFORM denoland/deno:2.9.8 AS challenge
ARG TARGETARCH
WORKDIR /build
COPY challenge/package.json challenge/deno.lock challenge/challenge.mjs ./
# The binary gets no permissions except two environment variables. These permissions are the sandbox.
RUN case "$TARGETARCH" in \
      amd64) target=x86_64-unknown-linux-gnu ;; \
      arm64) target=aarch64-unknown-linux-gnu ;; \
      *) echo "unsupported architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac \
 && deno install --frozen \
 && deno compile --frozen --no-prompt --target "$target" --allow-env=WS_NO_BUFFER_UTIL,WS_NO_UTF_8_VALIDATE --output challenge challenge.mjs

# The service. The solver binary needs glibc, so the image is Debian and not Alpine.
FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN useradd --system --uid 10001 --no-create-home app
WORKDIR /srv
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps firefox \
 && rm -rf /var/lib/apt/lists/*
COPY --from=challenge /build/challenge /srv/bin/challenge
COPY app/ /srv/app/
USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health')"
# One worker process. The thread pool and MAX_CONCURRENCY give concurrency. For more load, run more containers.
ENTRYPOINT ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]

# The offline tests: `make test` builds this stage and runs it with no network.
FROM runtime AS test
USER root
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests/ /srv/tests/
USER app
ENTRYPOINT ["python", "-W", "ignore::ResourceWarning", "-m", "unittest", "discover", "-s", "tests", "-t", "."]

# `docker build .` and `docker compose build` give the service, not the tests.
FROM runtime
