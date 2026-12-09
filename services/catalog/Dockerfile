# Build from the repository root:  docker build -f services/catalog/Dockerfile -t shop-catalog .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app

# dependencies first for better layer caching
COPY services/catalog/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY common /app/common
COPY services/catalog/catalog_service /app/catalog_service

# run as an unprivileged user; /data is writable for the optional SQLite fallback
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir /data && chown app:app /data
USER app
WORKDIR /data

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"

CMD ["uvicorn", "catalog_service.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
