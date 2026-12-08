FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=tender_intel.web.settings \
    PYTHONPATH=/app/src

WORKDIR /app

# psycopg[binary] ships wheels, but libpq is still needed by some builds.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY src ./src

RUN pip install --upgrade pip && pip install "." "gunicorn>=21.2"

COPY migrations ./migrations
COPY alembic.ini ./

# Run as a non-root user; the app never writes inside /app at runtime.
RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

CMD ["gunicorn", "tender_intel.web.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60"]
