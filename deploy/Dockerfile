# Atlas — one image, the same stdlib server the reports were measured on.
#
# No build stage: the package has one dependency (numpy) and no compiled code, so a second
# stage would only hide which interpreter runs. What matters instead is that the container is
# non-root, keeps its database on a volume, and declares the liveness check the runbook uses.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# The `atlas` distribution needs numpy; nothing else in src/ imports a third party package.
RUN pip install --no-cache-dir "numpy>=1.26"

COPY pyproject.toml ./
COPY src ./src
COPY web ./web
COPY corpus ./corpus

# /data holds the SQLite database; a volume is mounted there, so it is owned by the runtime user.
RUN useradd --create-home --uid 10001 atlas \
    && mkdir -p /data \
    && chown -R atlas:atlas /app /data
USER atlas

EXPOSE 8000

# The liveness route, not /v1/ask: a container is healthy when the process answers, which is a
# different question from whether the corpus supports a query (docs/13-handover-runbook.md).
HEALTHCHECK --interval=10s --timeout=2s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/healthz', timeout=2)"

CMD ["python", "-m", "atlas.cli", "--db", "/data/atlas.db", "serve", "--host", "0.0.0.0", "--port", "8000"]
