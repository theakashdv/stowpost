"""STOWPOST CLI client (`stowpost`)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

import httpx

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_AUTH = 3
EXIT_REQUEST = 4


def _client(url: str, api_key: str | None) -> httpx.Client:
    headers = {"X-API-Key": api_key} if api_key else {}
    return httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=60.0)


def _out(data: object, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2))
    else:
        print(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stowpost", description="STOWPOST storage, media, and hosting CLI")
    parser.add_argument("--url", default=os.environ.get("STOWPOST_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--api-key", default=os.environ.get("STOWPOST_API_KEY", ""))
    parser.add_argument("--json", action="store_true", dest="as_json")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Check STOWPOST server health")
    sub.add_parser("doctor", help="Check local dependencies and server connectivity")

    p_init = sub.add_parser("init", help="Run initial admin setup")
    p_init.add_argument("--email", required=True)
    p_init.add_argument("--password", required=True)
    p_init.add_argument("--workspace", default="Default Workspace")

    p_storage = sub.add_parser("storage", help="Manage storage providers")
    s_sub = p_storage.add_subparsers(dest="storage_cmd", required=True)
    s_sub.add_parser("list")
    p_stest = s_sub.add_parser("test")
    p_stest.add_argument("provider_id")

    p_bucket = sub.add_parser("bucket", help="Manage buckets")
    b_sub = p_bucket.add_subparsers(dest="bucket_cmd", required=True)
    b_sub.add_parser("list")
    p_bcreate = b_sub.add_parser("create")
    p_bcreate.add_argument("--project-id", required=True)
    p_bcreate.add_argument("--name", required=True)
    p_bcreate.add_argument("--visibility", default="private", choices=["private", "public"])

    p_up = sub.add_parser("upload", help="Upload a file")
    p_up.add_argument("file", type=Path)
    p_up.add_argument("--bucket-id", required=True)
    p_up.add_argument("--key", default=None)
    p_up.add_argument("--ttl", type=int, default=None)

    p_dl = sub.add_parser("download", help="Download an object")
    p_dl.add_argument("object_id")
    p_dl.add_argument("dest", type=Path)
    p_dl.add_argument("--sha256", default=None)

    p_share = sub.add_parser("share", help="Create a share link")
    p_share.add_argument("object_id")
    p_share.add_argument("--ttl", type=int, default=900)

    p_site = sub.add_parser("site", help="Manage static sites")
    site_sub = p_site.add_subparsers(dest="site_cmd", required=True)
    p_sc = site_sub.add_parser("create")
    p_sc.add_argument("--project-id", required=True)
    p_sc.add_argument("--slug", required=True)
    p_sc.add_argument("--name", required=True)

    p_dep = sub.add_parser("deploy", help="Deploy a directory or zip to a static site")
    p_dep.add_argument("site_id")
    p_dep.add_argument("source", type=Path)

    p_rb = sub.add_parser("rollback", help="Rollback a site to a prior deployment")
    p_rb.add_argument("site_id")
    p_rb.add_argument("deployment_id")

    sub.add_parser("backup", help="Create a verified backup snapshot")

    p_res = sub.add_parser("restore", help="Verify and restore a backup into an isolated directory")
    p_res.add_argument("archive", type=Path)
    p_res.add_argument("target_dir", type=Path)

    args = parser.parse_args(argv)
    try:
        with _client(args.url, args.api_key or None) as client:
            if args.command == "status":
                r = client.get("/v1/health")
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "doctor":
                from core.config import StowpostConfig

                cfg = StowpostConfig()
                r = client.get("/v1/health")
                report = {
                    "server_status": r.status_code,
                    "health": r.json() if r.is_success else None,
                    "ffmpeg": cfg.ffmpeg_path,
                    "ffprobe": cfg.ffprobe_path,
                }
                _out(report, args.as_json)
                return EXIT_OK if r.is_success else EXIT_REQUEST

            if args.command == "init":
                r = client.post(
                    "/v1/auth/setup",
                    json={"email": args.email, "password": args.password, "workspace_name": args.workspace},
                )
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "storage":
                if args.storage_cmd == "list":
                    r = client.get("/v1/providers")
                else:
                    r = client.post(f"/v1/providers/{args.provider_id}/test")
                if r.status_code in (401, 403):
                    return EXIT_AUTH
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "bucket":
                if args.bucket_cmd == "list":
                    r = client.get("/v1/buckets")
                else:
                    r = client.post(
                        "/v1/buckets",
                        json={"project_id": args.project_id, "name": args.name, "visibility": args.visibility},
                    )
                if r.status_code in (401, 403):
                    return EXIT_AUTH
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "upload":
                if not args.file.is_file():
                    return EXIT_INPUT
                data = {"bucket_id": args.bucket_id}
                if args.key:
                    data["object_key"] = args.key
                if args.ttl:
                    data["ttl_seconds"] = str(args.ttl)
                with open(args.file, "rb") as fh:
                    r = client.post(
                        "/v1/temp" if args.ttl else "/v1/objects",
                        data=data,
                        files={"file": (args.file.name, fh, "application/octet-stream")},
                    )
                if r.status_code in (401, 403):
                    return EXIT_AUTH
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "download":
                if args.dest.exists():
                    print("Destination already exists; refusing overwrite", file=sys.stderr)
                    return EXIT_INPUT
                r = client.get(f"/v1/objects/{args.object_id}/download")
                if r.status_code in (401, 403):
                    return EXIT_AUTH
                r.raise_for_status()
                digest = hashlib.sha256(r.content).hexdigest()
                if args.sha256 and digest != args.sha256.lower():
                    print("SHA-256 verification failed", file=sys.stderr)
                    return EXIT_REQUEST
                args.dest.parent.mkdir(parents=True, exist_ok=True)
                args.dest.write_bytes(r.content)
                _out({"path": str(args.dest), "bytes": len(r.content), "sha256": digest}, args.as_json)
                return EXIT_OK

            if args.command == "share":
                r = client.post("/v1/shares", json={"object_id": args.object_id, "expires_in_seconds": args.ttl})
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "site":
                r = client.post(
                    "/v1/sites",
                    json={"project_id": args.project_id, "slug": args.slug, "name": args.name},
                )
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "deploy":
                if args.source.is_dir():
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                        for f in sorted(args.source.rglob("*")):
                            if f.is_file():
                                zf.write(f, arcname=f.relative_to(args.source).as_posix())
                    payload = buf.getvalue()
                elif args.source.is_file():
                    payload = args.source.read_bytes()
                else:
                    return EXIT_INPUT
                r = client.post(
                    f"/v1/sites/{args.site_id}/deployments",
                    files={"file": ("site.zip", payload, "application/zip")},
                )
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "rollback":
                r = client.post(f"/v1/sites/{args.site_id}/rollback/{args.deployment_id}")
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "backup":
                r = client.post("/v1/backups")
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK

            if args.command == "restore":
                r = client.post(
                    "/v1/backups/restore-verify",
                    json={"archive_path": str(args.archive), "target_dir": str(args.target_dir)},
                )
                r.raise_for_status()
                _out(r.json(), args.as_json)
                return EXIT_OK
    except httpx.HTTPError as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        return EXIT_REQUEST
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
