FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system --gid 10001 complyr \
    && useradd --system --uid 10001 --gid complyr --no-create-home complyr
COPY --chown=complyr:complyr . .
USER 10001:10001
EXPOSE 8001
CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8001"]
