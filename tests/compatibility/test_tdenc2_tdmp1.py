"""Compatibility tests for TDENC2 frozen envelopes, TDMP1 manifests, and Telegram constraints."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from core.storage.base import ProviderRateLimitError, UnsupportedProviderOperationError
from providers.telegram.provider import TELEGRAM_MAX_OBJECT_BYTES, TelegramStorageProvider, normalize_phone_number
from providers.telegram.tdenc2 import decrypt_tdenc2_bytes, encrypt_tdenc2_bytes, validate_tdmp1_manifest

VECTORS_DIR = Path(__file__).resolve().parents[3] / "Telegram-Drive" / "app" / "src-tauri" / "test-support" / "crypto-vectors"


def test_tdenc2_upstream_vectors_compatibility() -> None:
    if not VECTORS_DIR.is_dir():
        pytest.skip("Upstream crypto-vectors fixture directory not present")
    manifest = json.loads((VECTORS_DIR / "manifest.json").read_text(encoding="utf-8"))
    mk = bytes.fromhex(manifest["inputs"]["masterKey"])
    expected_len = manifest["inputs"]["plaintextLength"]

    cur_bytes = (VECTORS_DIR / "current-envelope.tdenc").read_bytes()
    meta, plain = decrypt_tdenc2_bytes(cur_bytes, master_key=mk)
    assert len(plain) == expected_len
    assert meta is not None
    assert meta["original_name"] == "fixed-answer.bin"
    assert meta["sync_path"] == "docs/2026/fixed-answer.bin"

    v398_bytes = (VECTORS_DIR / "v3.9.8-envelope.tdenc").read_bytes()
    meta2, plain2 = decrypt_tdenc2_bytes(v398_bytes, master_key=mk)
    assert len(plain2) == expected_len
    assert meta2 is not None
    assert meta2["original_name"] == "fixed-answer.bin"


def test_tdenc2_encrypt_decrypt_roundtrip_and_tamper_rejection() -> None:
    payload = b"STOWPOST TDENC2 verified payload " * 100
    env = encrypt_tdenc2_bytes(
        payload,
        passphrase="correct horse battery staple",
        original_name="report.pdf",
        mime_type="application/pdf",
    )
    meta, decoded = decrypt_tdenc2_bytes(env, passphrase="correct horse battery staple")
    assert decoded == payload
    assert meta == {"schema_version": 1, "original_name": "report.pdf", "mime_type": "application/pdf"}

    # Tampered byte must fail authentication
    tampered = bytearray(env)
    tampered[-10] ^= 0xFF
    with pytest.raises(Exception):
        decrypt_tdenc2_bytes(bytes(tampered), passphrase="correct horse battery staple")


def test_tdmp1_manifest_and_telegram_constraints() -> None:
    p1 = b"ab"
    p2 = b"c"
    manifest = {
        "schema": "tdmp/v1",
        "file_uuid": "d8238c04-bc0a-4846-b880-eebcf88d17c0",
        "original_name": "example.txt",
        "mime_type": "text/plain",
        "total_plaintext_size": 3,
        "full_sha256": hashlib.sha256(p1 + p2).hexdigest(),
        "part_size": 2,
        "encrypted": False,
        "parts": [
            {"index": 0, "message_id": 101, "plaintext_size": 2, "ciphertext_size": 2, "sha256": hashlib.sha256(p1).hexdigest()},
            {"index": 1, "message_id": 102, "plaintext_size": 1, "ciphertext_size": 1, "sha256": hashlib.sha256(p2).hexdigest()},
        ],
    }
    validated = validate_tdmp1_manifest(json.dumps(manifest))
    assert validated["total_plaintext_size"] == 3

    assert normalize_phone_number(" +91 (987) 654-3210 ") == "+919876543210"
    with pytest.raises(ValueError):
        normalize_phone_number("9876543210")

    tg = TelegramStorageProvider()
    assert tg.capabilities.max_object_bytes == TELEGRAM_MAX_OBJECT_BYTES
    assert tg.capabilities.supports_public_serving is False
    tg.record_flood_wait(5)
    import asyncio
    with pytest.raises(ProviderRateLimitError):
        asyncio.run(tg.put_object("x", b"data"))
    with pytest.raises(UnsupportedProviderOperationError):
        asyncio.run(tg.read_range("x", 0, 10))
