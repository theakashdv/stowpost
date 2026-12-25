"""FastAPI modular monolith entrypoint wiring API, Gateway, S3, WebDAV, Metrics, and Console."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from core.config import StowpostConfig
from server.api.s3_routes import router as s3_router
from server.api.state import HTTP_LATENCY, HTTP_REQUESTS, AppContainer, compute_request_id
from server.api.tus_routes import router as tus_router
from server.api.v1_routes import router as v1_router
from server.api.v2_platform_routes import router as v2_platform_router
from server.api.v2_storage_routes import router as v2_storage_router
from server.api.v5_console_routes import router as v5_console_router
from server.api.webdav_routes import router as webdav_router
from server.gateway.routes import router as gateway_router


def create_app(config: StowpostConfig | None = None, *, enable_worker: bool | None = None) -> FastAPI:
    container = AppContainer(config)
    run_worker = container.config.enable_worker if enable_worker is None else enable_worker

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker_task = None
        if run_worker:
            worker_task = asyncio.create_task(container.worker.run_forever())
        try:
            yield
        finally:
            container.worker.stop()
            if worker_task:
                worker_task.cancel()
                try:
                    await worker_task
                except asyncio.CancelledError:
                    pass
            container.close()

    app = FastAPI(
        title="STOWPOST API",
        version="2.1.0",
        description="Open-source self-hostable storage, media delivery, and static web hosting infrastructure.",
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=container.config.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "Location",
            "Upload-Offset",
            "Upload-Length",
            "Tus-Resumable",
            "Tus-Version",
            "Tus-Extension",
            "Tus-Max-Size",
            "Upload-Expires",
            "X-Stowpost-Object-Id",
            "X-Stowpost-Upload-Id",
            "X-Stowpost-Upload-Status",
            "X-Request-Id",
            "ETag",
            "Content-Range",
            "Accept-Ranges",
        ],
    )

    @app.middleware("http")
    async def observability_and_host_gateway(request: Request, call_next):
        req_id = compute_request_id(request.url.path)
        started = time.perf_counter()

        # Host-based static site routing for custom domains or <slug>.sites.<base_domain>
        host_header = request.headers.get("host", "").split(":")[0].lower()
        sites_suffix = "." + container.config.sites_base_domain.split(":")[0].lower()
        base_host = container.config.base_domain.split(":")[0].lower()
        if (
            host_header
            and not request.url.path.startswith(("/v1", "/s3", "/dav", "/images", "/i/", "/videos", "/s/", "/metrics", "/sites/"))
            and (host_header.endswith(sites_suffix) or host_header not in ("localhost", "127.0.0.1", base_host))
        ):
            try:
                if host_header.endswith(sites_suffix):
                    slug = host_header[: -len(sites_suffix)]
                    asset, mime, custom_headers, status_code = container.sites.resolve_site_file(
                        slug, request.url.path, by_host=False
                    )
                else:
                    asset, mime, custom_headers, status_code = container.sites.resolve_site_file(
                        host_header, request.url.path, by_host=True
                    )
                resp = FileResponse(asset, status_code=status_code, media_type=mime)
                resp.headers["X-Request-Id"] = req_id
                for k, v in custom_headers.items():
                    resp.headers[str(k)] = str(v)
                return resp
            except (FileNotFoundError, Exception) as exc:
                from core.deployments.sites import DeploymentError
                import logging

                if not isinstance(exc, (FileNotFoundError, DeploymentError)):
                    logging.getLogger("stowpost.gateway").exception("Unexpected error in host-based site router")

        response = await call_next(request)
        elapsed = time.perf_counter() - started
        group = "/" + (request.url.path.strip("/").split("/")[0] or "root")
        HTTP_REQUESTS.labels(request.method, group, str(response.status_code)).inc()
        HTTP_LATENCY.labels(group).observe(elapsed)
        response.headers["X-Request-Id"] = req_id
        return response

    app.include_router(v1_router)
    app.include_router(tus_router)
    app.include_router(v2_storage_router)
    app.include_router(v2_platform_router)
    app.include_router(v5_console_router)
    app.include_router(s3_router)
    app.include_router(webdav_router)
    app.include_router(gateway_router)

    @app.get("/metrics")
    async def prometheus_metrics():
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    console_dist = Path(__file__).resolve().parents[2] / "apps" / "console" / "dist"
    if console_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(console_dist), html=True), name="console")

    return app
