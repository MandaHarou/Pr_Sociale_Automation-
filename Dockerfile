FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PRSA_CHROMIUM_NO_SANDBOX=1 \
    PRSA_KEYS_PATH=/app/data/api_keys.json

RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir --default-timeout=300 --retries 5 requests fastapi "uvicorn[standard]" httpx
RUN pip install --no-cache-dir --default-timeout=300 --retries 5 playwright>=1.50.0
RUN python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY prsocial_client.py ig_executor.py pr_bot.py bot_service.py web_app.py accounts.example.json .env.example ./
COPY web/ ./web/

RUN mkdir -p /app/data /app/profiles

EXPOSE 8000

CMD ["python", "pr_bot.py", "web", "--host", "0.0.0.0", "--port", "8000"]
