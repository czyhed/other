FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY workbench/ workbench/
USER 1000:1000
CMD ["uvicorn", "workbench.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8765", "--no-proxy-headers"]
