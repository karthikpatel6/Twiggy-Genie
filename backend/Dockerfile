FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY backend /app/backend
COPY data /app/data
CMD ["sh", "-c", "python -m backend.seed && uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
