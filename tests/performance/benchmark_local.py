"""Reproducible local benchmark for STOWPOST metadata listing, range streaming, and image cache."""

from __future__ import annotations

import io
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient
from PIL import Image

from core.config import StowpostConfig
from server.api.app import create_app


def run_benchmark(num_objects: int = 200) -> dict[str, object]:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = StowpostConfig(data_dir=Path(tmp) / "bench_data")
        app = create_app(cfg, enable_worker=False)
        with TestClient(app) as client:
            token = client.post(
                "/v1/auth/setup",
                json={"email": "bench@stowpost.local", "password": "BenchPassword123!"},
            ).json()["token"]
            h = {"Authorization": f"Bearer {token}"}
            proj = client.post("/v1/projects", headers=h, json={"name": "Bench", "slug": "bench"}).json()
            bucket = client.post(
                "/v1/buckets", headers=h, json={"project_id": proj["id"], "name": "bench-b", "visibility": "public"}
            ).json()

            # Seed objects
            t0 = time.perf_counter()
            for i in range(num_objects):
                client.post(
                    "/v1/objects",
                    headers=h,
                    data={"bucket_id": bucket["id"], "object_key": f"items/file_{i:04d}.txt"},
                    files={"file": (f"file_{i:04d}.txt", b"payload-" + str(i).encode(), "text/plain")},
                )
            seed_sec = time.perf_counter() - t0

            # Measure metadata list latencies
            list_latencies_ms: list[float] = []
            for _ in range(30):
                s = time.perf_counter()
                r = client.get(f"/v1/objects?bucket_id={bucket['id']}&limit=50", headers=h)
                assert r.status_code == 200
                list_latencies_ms.append((time.perf_counter() - s) * 1000)

            # Seed sample image and measure cached /images response
            img_buf = io.BytesIO()
            Image.new("RGB", (640, 480), (29, 78, 216)).save(img_buf, format="PNG")
            img_id = client.post(
                "/v1/objects",
                headers=h,
                data={"bucket_id": bucket["id"], "object_key": "bench.png"},
                files={"file": ("bench.png", img_buf.getvalue(), "image/png")},
            ).json()["id"]
            assert client.get(f"/images/{img_id}?w=200&format=webp").status_code == 200
            img_latencies_ms: list[float] = []
            for _ in range(30):
                s = time.perf_counter()
                r = client.get(f"/images/{img_id}?w=200&format=webp")
                assert r.status_code == 200
                img_latencies_ms.append((time.perf_counter() - s) * 1000)

            list_latencies_ms.sort()
            img_latencies_ms.sort()
            return {
                "environment": {
                    "python": platform.python_version(),
                    "os": platform.platform(),
                    "arch": platform.machine(),
                    "dataset_objects": num_objects,
                },
                "seed_seconds": round(seed_sec, 3),
                "metadata_list_p50_ms": round(statistics.median(list_latencies_ms), 2),
                "metadata_list_p95_ms": round(list_latencies_ms[int(len(list_latencies_ms) * 0.95) - 1], 2),
                "cached_image_p50_ms": round(statistics.median(img_latencies_ms), 2),
                "cached_image_p95_ms": round(img_latencies_ms[int(len(img_latencies_ms) * 0.95) - 1], 2),
            }


if __name__ == "__main__":
    import json

    print(json.dumps(run_benchmark(), indent=2))
