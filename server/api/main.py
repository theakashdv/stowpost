"""Uvicorn server launcher for STOWPOST."""

from __future__ import annotations

import uvicorn

from core.config import StowpostConfig
from server.api.app import create_app


def run_cli() -> None:
    cfg = StowpostConfig()
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")


if __name__ == "__main__":
    run_cli()
