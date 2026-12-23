FROM python:3.12-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr=5.3.0-2 \
        tesseract-ocr-eng=1:4.1.0-2 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 complyr \
    && useradd --system --uid 10001 --gid complyr --no-create-home complyr

COPY requirements.txt .
# hadolint ignore=DL3013
RUN pip install --no-cache-dir --upgrade pip setuptools wheel \
    && pip install --no-cache-dir -r requirements.txt \
    && rm -rf /usr/local/lib/python3.12/site-packages/setuptools-70.3.0* /usr/local/lib/python3.12/ensurepip/_bundled/setuptools-70.3.0*
COPY --chown=complyr:complyr alembic.ini .
COPY --chown=complyr:complyr alembic ./alembic
COPY --chown=complyr:complyr app ./app
COPY --chown=complyr:complyr Applicability-Agent/compli_core ./compli_core
COPY --chown=complyr:complyr compliance ./compliance
COPY --chown=complyr:complyr regulatory ./regulatory
COPY --chown=complyr:complyr orchestration ./orchestration
COPY --chown=complyr:complyr agents ./agents
COPY --chown=complyr:complyr verifier_agent ./verifier_agent
COPY --chown=complyr:complyr team3_remediation ./team3_remediation

RUN mkdir -p /data/regulatory-documents && chown -R complyr:complyr /data
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

# Optional Presidio NER image target: docker build --target ner -t complyr-api:ner .
FROM base AS ner
USER root
COPY requirements-ner.txt .
RUN pip install --no-cache-dir -r requirements-ner.txt \
    && python -m spacy download en_core_web_sm
ENV PRAG_NER_ENABLED=true
USER 10001:10001
