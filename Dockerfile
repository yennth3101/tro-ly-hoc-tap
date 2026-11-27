FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# /data must be a persistent disk/volume: database, uploads and templates live there
ENV INSTANCE_DIR=/data HOST=0.0.0.0 PORT=8000 TRUST_PROXY=1 COOKIE_SECURE=1 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["python", "app.py", "run"]
