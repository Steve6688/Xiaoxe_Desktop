FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV WORKBENCH_DB_PATH=/app/data/workbench.db
ENV PORT=8899

EXPOSE 8899

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8899}"]
