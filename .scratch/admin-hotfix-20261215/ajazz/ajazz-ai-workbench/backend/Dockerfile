FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY backend/requirements.txt backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini .

RUN pip install --no-cache-dir -r requirements.txt .

EXPOSE 8000

CMD ["uvicorn", "ajazz_workbench.main:app", "--app-dir", "app", "--no-access-log", "--lifespan", "on", "--host", "0.0.0.0", "--port", "8000"]
