FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py log_generator.py metrics_exporter.py ./

# Overridden per service in docker-compose.yml.
CMD ["python", "metrics_exporter.py"]
