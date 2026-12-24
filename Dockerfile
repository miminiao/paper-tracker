FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --create-home app \
    && mkdir -p /data \
    && chown -R app:app /app /data

COPY --chown=app:app src/ ./src/

USER app
EXPOSE 8000

CMD ["uvicorn", "paper_tracker.main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
