# STOWPOST Production Multi-Stage Container
FROM node:22-alpine AS console-build
WORKDIR /build/console
COPY apps/console/package*.json ./
RUN npm ci
COPY apps/console/ ./
RUN npm run build

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY core/ ./core/
COPY providers/ ./providers/
COPY server/ ./server/
COPY apps/cli/ ./apps/cli/
COPY migrations/ ./migrations/
COPY --from=console-build /build/console/dist ./apps/console/dist

ENV STOWPOST_HOST=0.0.0.0 \
    STOWPOST_PORT=8080 \
    STOWPOST_DATA_DIR=/data/stowpost \
    PYTHONPATH=/app

VOLUME ["/data/stowpost"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fsS http://127.0.0.1:8080/v1/health || exit 1
CMD ["python", "-m", "server.api.main"]
