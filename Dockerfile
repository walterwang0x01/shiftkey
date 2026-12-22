FROM python:3.12.11-slim-bookworm

RUN pip install --no-cache-dir cryptography==44.0.3

WORKDIR /app
COPY poolsvc /app/poolsvc
COPY backend /app/backend
COPY app.json /app/app.json
COPY loopprobe /app/loopprobe

ENV POOL_DATA_DIR=/data \
    POOL_PORT=8443 \
    POOL_CERT_FILE=/data/tls/server.crt \
    POOL_KEY_FILE=/data/tls/server.key \
    PYTHONUNBUFFERED=1

EXPOSE 8443 8080
CMD ["python3", "-m", "loopprobe.entry"]
LABEL probe.rev="2"
