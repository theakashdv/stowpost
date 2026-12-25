# Installation & Deployment Profiles

## Profile A — Local (Zero External Infrastructure)
- **Database:** SQLite (WAL + FTS5)
- **Storage:** Local filesystem (`STOWPOST_DATA_DIR/storage`)
- **Cache/Jobs:** Bounded in-process TTL cache + embedded asyncio worker
- **Cost:** Local electricity and disk storage only; \$0 cloud fees.

```bash
cd stowpost
python -m venv .venv
.venv\Scripts\activate   # or: source .venv/bin/activate
pip install -r requirements.txt
npm --prefix apps/console install && npm --prefix apps/console run build
python -m server.api.main
```

## Profile B — Self-Hosted (Docker Compose + Reverse Proxy)
```bash
cp .env.example .env
# Set STOWPOST_MASTER_KEY in .env before starting
docker compose up -d --build
# Optional Caddy HTTPS reverse proxy:
docker compose --profile proxy up -d
```

## Profile C — Distributed / Enterprise
Enable `postgres` + `valkey` profiles in `compose.yaml` or deploy `infrastructure/kubernetes/deployment.yaml` alongside external S3-compatible storage and `infrastructure/monitoring/prometheus.yml`.

## Uninstallation & Data Preservation
Stopping the server or container leaves all uploaded files and SQLite metadata intact under `STOWPOST_DATA_DIR` (`stowpost_data` volume). Back up `STOWPOST_DATA_DIR` and `STOWPOST_MASTER_KEY` before removing the installation.
