FROM mirror.gcr.io/library/python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY migrations ./migrations
COPY contracts ./contracts

RUN useradd --system --uid 10001 brain
USER brain

EXPOSE 8390
HEALTHCHECK --interval=15s --timeout=5s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8390/v1/health', timeout=4).status == 200 else 1)"

# Açılışta bekleyen migrasyonlar uygulanır (Backend'in `prisma migrate deploy` deseni).
CMD ["sh", "-c", "python -m brain.migrate && uvicorn brain.api.app:app --host 0.0.0.0 --port 8390"]
