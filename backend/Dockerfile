FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system app \
    && useradd --system --gid app --no-create-home app

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini

USER app
EXPOSE 8000

# Migrations are run as a separate deployment step before this process starts.
# Proxy headers are disabled by default; configure trusted proxy IPs explicitly
# in the deployment command if the application needs forwarded request details.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --no-proxy-headers"]
