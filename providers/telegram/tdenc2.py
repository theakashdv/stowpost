"""TDENC2 frozen-format v2 envelope and TDMP1 v1 manifest compatibility."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import struct
import uuid
from dataclasses import dataclass

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

TDENC2_MAGIC = b"TDENC2"
TDENC2_VERSION = 2
CIPHER_XCHACHA20_POLY1305 = 1
HEADER_PREFIX_LEN = 66
HEADER_LEN_MIN = 98
MAX_HEADER_BYTES = 65536
DEFAULT_CHUNK_SIZE = 1_048_576
SLOT_LEN = 104
TDMP1_PART_SIZE = 1_900_000_000
TDMP1_MAX_PARTS = 128

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _rotl32(v: int, c: int) -> int:
    return ((v << c) | (v >> (32 - c))) & 0xFFFFFFFF


def _quarter_round(s: list[int], a: int, b: int, c: int, d: int) -> None:
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF
    s[d] = _rotl32(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF
    s[b] = _rotl32(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b]) & 0xFFFFFFFF
    s[d] = _rotl32(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & 0xFFFFFFFF
    s[b] = _rotl32(s[b] ^ s[c], 7)


def _hchacha20(key: bytes, nonce16: bytes) -> bytes:
    if len(key) != 32 or len(nonce16) != 16:
        raise ValueError("HChaCha20 requires 32-byte key and 16-byte nonce")
    state = list(struct.unpack("<4I8I4I", b"expand 32-byte k" + key + nonce16))
    for _ in range(10):
        _quarter_round(state, 0, 4, 8, 12)
        _quarter_round(state, 1, 5, 9, 13)
        _quarter_round(state, 2, 6, 10, 14)
        _quarter_round(state, 3, 7, 11, 15)
        _quarter_round(state, 0, 5, 10, 15)
        _quarter_round(state, 1, 6, 11, 12)
        _quarter_round(state, 2, 7, 8, 13)
        _quarter_round(state, 3, 4, 9, 14)
    return struct.pack("<8I", *(state[0:4] + state[12:16]))


def xchacha20poly1305_encrypt(key: bytes, nonce24: bytes, plaintext: bytes, aad: bytes) -> bytes:
    subkey = _hchacha20(key, nonce24[:16])
    subnonce = b"\x00\x00\x00\x00" + nonce24[16:24]
    return ChaCha20Poly1305(subkey).encrypt(subnonce, plaintext, aad)


def xchacha20poly1305_decrypt(key: bytes, nonce24: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    subkey = _hchacha20(key, nonce24[:16])
    subnonce = b"\x00\x00\x00\x00" + nonce24[16:24]
    return ChaCha20Poly1305(subkey).decrypt(subnonce, ciphertext, aad)


def _hkdf_sha256(ikm: bytes, salt: bytes | None, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(ikm)


@dataclass(frozen=True, slots=True)
class KeySlot:
    kind: int  # 1=vault, 2=passphrase, 3=recovery
    slot_id: int
    kdf: int  # 1=Argon2id, 2=HKDF
    memory_kib: int
    iterations: int
    parallelism: int
    salt: bytes
    wrap_nonce: bytes
    wrapped_dek: bytes

    def encode(self) -> bytes:
        return (
            struct.pack(
                "<BBHIII",
                self.kind,
                self.slot_id,
                self.kdf,
                self.memory_kib,
                self.iterations,
                self.parallelism,
            )
            + self.salt
            + self.wrap_nonce
            + self.wrapped_dek
        )

    @classmethod
    def decode(cls, buf: bytes) -> "KeySlot":
        if len(buf) != SLOT_LEN:
            raise ValueError("Invalid key slot length")
        kind, slot_id, kdf, mem, iters, par = struct.unpack("<BBHIII", buf[:16])
        return cls(
            kind=kind,
            slot_id=slot_id,
            kdf=kdf,
            memory_kib=mem,
            iterations=iters,
            parallelism=par,
            salt=buf[16:32],
            wrap_nonce=buf[32:56],
            wrapped_dek=buf[56:104],
        )


def _slot_aad(file_uuid: bytes, slot: KeySlot) -> bytes:
    return (
        b"telegram-drive:tdenc2:key-slot"
        + struct.pack("<H", TDENC2_VERSION)
        + file_uuid
        + struct.pack(
            "<BBHIII",
            slot.kind,
            slot.slot_id,
            slot.kdf,
            slot.memory_kib,
            slot.iterations,
            slot.parallelism,
        )
        + slot.salt
    )


def unwrap_dek_with_master_key(file_uuid: bytes, slot: KeySlot, master_key: bytes) -> bytes:
    if slot.kdf != 2 or len(master_key) != 32:
        raise ValueError("Slot is not an HKDF master-key slot")
    info = b"telegram-drive:file-wrap:v2" + file_uuid + struct.pack("<BB", slot.kind, slot.slot_id)
    kek = _hkdf_sha256(master_key, slot.salt, info)
    return xchacha20poly1305_decrypt(kek, slot.wrap_nonce, slot.wrapped_dek, _slot_aad(file_uuid, slot))


def unwrap_dek_with_passphrase(file_uuid: bytes, slot: KeySlot, passphrase: str) -> bytes:
    if slot.kdf != 1:
        raise ValueError("Slot is not an Argon2id passphrase slot")
    if not (65536 <= slot.memory_kib <= 262144 and 3 <= slot.iterations <= 100 and 1 <= slot.parallelism <= 8):
        raise ValueError("Slot Argon2id parameters outside policy")
    kek = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=slot.salt,
        time_cost=slot.iterations,
        memory_cost=slot.memory_kib,
        parallelism=slot.parallelism,
        hash_len=32,
        type=Type.ID,
    )
    return xchacha20poly1305_decrypt(kek, slot.wrap_nonce, slot.wrapped_dek, _slot_aad(file_uuid, slot))


def decrypt_tdenc2_bytes(
    data: bytes, *, master_key: bytes | None = None, passphrase: str | None = None
) -> tuple[dict[str, object] | None, bytes]:
    """Authenticate and decrypt a frozen-format TDENC2 envelope."""
    if len(data) < HEADER_LEN_MIN or data[:6] != TDENC2_MAGIC:
        raise ValueError("Not a valid TDENC2 envelope")
    version = struct.unpack("<H", data[6:8])[0]
    if version != TDENC2_VERSION:
        raise ValueError(f"Unsupported TDENC2 version: {version}")
    file_uuid = data[8:24]
    cipher_suite, header_len, chunk_size, slots_len, meta_len, total_plaintext_len = struct.unpack(
        "<HIIIIQ", data[24:50]
    )
    if cipher_suite != CIPHER_XCHACHA20_POLY1305:
        raise ValueError(f"Unsupported cipher suite: {cipher_suite}")
    if not (65536 <= chunk_size <= 16_777_216):
        raise ValueError("TDENC2 chunk size outside policy")
    if header_len > MAX_HEADER_BYTES or header_len > len(data):
        raise ValueError("TDENC2 header length invalid")
    if slots_len == 0 or slots_len % SLOT_LEN != 0 or HEADER_LEN_MIN + slots_len + meta_len != header_len:
        raise ValueError("TDENC2 header layout mismatch")

    nonce_prefix = data[50:66]
    header_mac = data[66:98]
    prefix = data[:66]
    slots_bytes = data[98 : 98 + slots_len]
    meta_bytes = data[98 + slots_len : header_len]

    slots = [KeySlot.decode(slots_bytes[i : i + SLOT_LEN]) for i in range(0, slots_len, SLOT_LEN)]
    dek: bytes | None = None
    for slot in slots:
        try:
            if slot.kdf == 2 and master_key is not None:
                dek = unwrap_dek_with_master_key(file_uuid, slot, master_key)
                break
            if slot.kdf == 1 and passphrase is not None:
                dek = unwrap_dek_with_passphrase(file_uuid, slot, passphrase)
                break
        except Exception:
            continue
    if dek is None:
        raise PermissionError("No matching credential unlocked a TDENC2 key slot")

    header_auth_key = _hkdf_sha256(dek, None, b"telegram-drive:header-auth:v2")
    expected_mac = hmac.new(
        header_auth_key,
        b"telegram-drive:tdenc2:header-mac" + prefix + slots_bytes + meta_bytes,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(header_mac, expected_mac):
        raise ValueError("TDENC2 header authenticator mismatch")

    metadata: dict[str, object] | None = None
    if meta_len > 0:
        meta_key = _hkdf_sha256(dek, None, b"telegram-drive:metadata-enc:v2")
        meta_nonce = nonce_prefix + struct.pack("<Q", 0xFFFFFFFFFFFFFFFF)
        meta_aad = b"telegram-drive:tdenc2:metadata" + prefix + slots_bytes
        meta_plain = xchacha20poly1305_decrypt(meta_key, meta_nonce, meta_bytes, meta_aad)
        metadata = json.loads(meta_plain.decode("utf-8"))

    content_key = _hkdf_sha256(dek, None, b"telegram-drive:content-enc:v2")
    pos = header_len
    chunk_count = 0 if total_plaintext_len == 0 else (total_plaintext_len + chunk_size - 1) // chunk_size
    out = bytearray()
    offset = 0
    for i in range(chunk_count):
        plain_len = min(chunk_size, total_plaintext_len - offset)
        cipher_len = plain_len + 16
        chunk_ct = data[pos : pos + cipher_len]
        if len(chunk_ct) != cipher_len:
            raise ValueError("Truncated TDENC2 content chunk")
        pos += cipher_len
        nonce = nonce_prefix + struct.pack("<Q", i)
        aad = (
            b"telegram-drive:tdenc2:chunk"
            + struct.pack("<H", TDENC2_VERSION)
            + file_uuid
            + header_mac
            + struct.pack("<QQIQ", i, offset, plain_len, total_plaintext_len)
        )
        out.extend(xchacha20poly1305_decrypt(content_key, nonce, chunk_ct, aad))
        offset += plain_len

    final_ct = data[pos : pos + 68]
    if len(final_ct) != 68 or pos + 68 != len(data):
        raise ValueError("Invalid TDENC2 final record or trailing bytes")
    final_nonce = nonce_prefix + struct.pack("<Q", 0xFFFFFFFFFFFFFFFE)
    final_aad = (
        b"telegram-drive:tdenc2:final"
        + struct.pack("<H", TDENC2_VERSION)
        + file_uuid
        + header_mac
        + struct.pack("<IQ", chunk_count, total_plaintext_len)
    )
    final_plain = xchacha20poly1305_decrypt(content_key, final_nonce, final_ct, final_aad)
    f_chunks, f_len, f_sha, f_reserved = struct.unpack("<IQ32s8s", final_plain)
    if f_chunks != chunk_count or f_len != total_plaintext_len or f_reserved != b"\x00" * 8:
        raise ValueError("TDENC2 final record validation failed")
    plaintext = bytes(out)
    if hashlib.sha256(plaintext).digest() != f_sha:
        raise ValueError("TDENC2 final SHA-256 digest mismatch")
    return metadata, plaintext


def encrypt_tdenc2_bytes(
    plaintext: bytes,
    *,
    passphrase: str | None = None,
    master_key: bytes | None = None,
    original_name: str | None = None,
    mime_type: str | None = None,
    sync_path: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> bytes:
    """Encrypt bytes into a valid TDENC2 v2 envelope."""
    if passphrase is None and master_key is None:
        raise ValueError("At least one key slot credential (passphrase or master_key) is required")
    file_uuid = uuid.uuid4().bytes
    dek = os.urandom(32)
    nonce_prefix = os.urandom(16)

    slots: list[KeySlot] = []
    slot_id = 0
    if master_key is not None:
        if len(master_key) != 32:
            raise ValueError("master_key must be 32 bytes")
        salt = os.urandom(16)
        wrap_nonce = os.urandom(24)
        slot = KeySlot(1, slot_id, 2, 0, 0, 0, salt, wrap_nonce, b"\x00" * 48)
        info = b"telegram-drive:file-wrap:v2" + file_uuid + struct.pack("<BB", 1, slot_id)
        kek = _hkdf_sha256(master_key, salt, info)
        wrapped = xchacha20poly1305_encrypt(kek, wrap_nonce, dek, _slot_aad(file_uuid, slot))
        slots.append(KeySlot(1, slot_id, 2, 0, 0, 0, salt, wrap_nonce, wrapped))
        slot_id += 1
    if passphrase is not None:
        salt = os.urandom(16)
        wrap_nonce = os.urandom(24)
        slot = KeySlot(2, slot_id, 1, 65536, 3, 1, salt, wrap_nonce, b"\x00" * 48)
        kek = hash_secret_raw(
            secret=passphrase.encode("utf-8"),
            salt=salt,
            time_cost=3,
            memory_cost=65536,
            parallelism=1,
            hash_len=32,
            type=Type.ID,
        )
        wrapped = xchacha20poly1305_encrypt(kek, wrap_nonce, dek, _slot_aad(file_uuid, slot))
        slots.append(KeySlot(2, slot_id, 1, 65536, 3, 1, salt, wrap_nonce, wrapped))

    slots_bytes = b"".join(s.encode() for s in slots)
    meta_bytes = b""
    if original_name is not None:
        meta_obj: dict[str, object] = {
            "schema_version": 1,
            "original_name": original_name,
            "mime_type": mime_type or "application/octet-stream",
        }
        if sync_path:
            meta_obj["sync_path"] = sync_path
        meta_plain = json.dumps(meta_obj, separators=(",", ":")).encode("utf-8")
        meta_key = _hkdf_sha256(dek, None, b"telegram-drive:metadata-enc:v2")
        meta_nonce = nonce_prefix + struct.pack("<Q", 0xFFFFFFFFFFFFFFFF)
        total_len = len(plaintext)
        meta_est_len = len(meta_plain) + 16
        header_len = HEADER_LEN_MIN + len(slots_bytes) + meta_est_len
        prefix_for_meta = (
            TDENC2_MAGIC
            + struct.pack("<H", TDENC2_VERSION)
            + file_uuid
            + struct.pack("<HIIIIQ", CIPHER_XCHACHA20_POLY1305, header_len, chunk_size, len(slots_bytes), meta_est_len, total_len)
            + nonce_prefix
        )
        meta_bytes = xchacha20poly1305_encrypt(
            meta_key, meta_nonce, meta_plain, b"telegram-drive:tdenc2:metadata" + prefix_for_meta + slots_bytes
        )

    total_len = len(plaintext)
    header_len = HEADER_LEN_MIN + len(slots_bytes) + len(meta_bytes)
    prefix = (
        TDENC2_MAGIC
        + struct.pack("<H", TDENC2_VERSION)
        + file_uuid
        + struct.pack("<HIIIIQ", CIPHER_XCHACHA20_POLY1305, header_len, chunk_size, len(slots_bytes), len(meta_bytes), total_len)
        + nonce_prefix
    )
    header_auth_key = _hkdf_sha256(dek, None, b"telegram-drive:header-auth:v2")
    header_mac = hmac.new(
        header_auth_key,
        b"telegram-drive:tdenc2:header-mac" + prefix + slots_bytes + meta_bytes,
        hashlib.sha256,
    ).digest()

    content_key = _hkdf_sha256(dek, None, b"telegram-drive:content-enc:v2")
    chunks = bytearray(prefix + header_mac + slots_bytes + meta_bytes)
    chunk_count = 0 if total_len == 0 else (total_len + chunk_size - 1) // chunk_size
    offset = 0
    for i in range(chunk_count):
        slice_bytes = plaintext[offset : offset + chunk_size]
        nonce = nonce_prefix + struct.pack("<Q", i)
        aad = (
            b"telegram-drive:tdenc2:chunk"
            + struct.pack("<H", TDENC2_VERSION)
            + file_uuid
            + header_mac
            + struct.pack("<QQIQ", i, offset, len(slice_bytes), total_len)
        )
        chunks.extend(xchacha20poly1305_encrypt(content_key, nonce, slice_bytes, aad))
        offset += len(slice_bytes)

    final_nonce = nonce_prefix + struct.pack("<Q", 0xFFFFFFFFFFFFFFFE)
    final_aad = (
        b"telegram-drive:tdenc2:final"
        + struct.pack("<H", TDENC2_VERSION)
        + file_uuid
        + header_mac
        + struct.pack("<IQ", chunk_count, total_len)
    )
    final_plain = struct.pack("<IQ32s8s", chunk_count, total_len, hashlib.sha256(plaintext).digest(), b"\x00" * 8)
    chunks.extend(xchacha20poly1305_encrypt(content_key, final_nonce, final_plain, final_aad))
    return bytes(chunks)


def validate_tdmp1_manifest(raw_json: bytes | str) -> dict[str, object]:
    """Strictly validate a frozen TDMP1 v1 manifest payload."""
    text = raw_json.decode("utf-8") if isinstance(raw_json, (bytes, bytearray)) else raw_json
    if len(text.encode("utf-8")) > 65536:
        raise ValueError("TDMP1 manifest exceeds 65536 bytes")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("TDMP1 manifest must be a JSON object")
    required = {
        "schema",
        "file_uuid",
        "original_name",
        "mime_type",
        "total_plaintext_size",
        "full_sha256",
        "part_size",
        "encrypted",
        "parts",
    }
    if set(data.keys()) != required:
        raise ValueError("TDMP1 manifest fields mismatch")
    if data["schema"] != "tdmp/v1":
        raise ValueError("Unsupported TDMP1 schema")
    if not isinstance(data["file_uuid"], str) or not _UUID_RE.match(data["file_uuid"]):
        raise ValueError("Invalid TDMP1 file_uuid")
    if not isinstance(data["full_sha256"], str) or not _SHA256_RE.match(data["full_sha256"]):
        raise ValueError("Invalid TDMP1 full_sha256")
    parts = data["parts"]
    if not isinstance(parts, list) or not (2 <= len(parts) <= TDMP1_MAX_PARTS):
        raise ValueError("TDMP1 parts must contain 2..128 entries")
    total = 0
    seen_msg_ids: set[int] = set()
    for idx, part in enumerate(parts):
        if not isinstance(part, dict) or part.get("index") != idx:
            raise ValueError(f"TDMP1 part index mismatch at {idx}")
        msg_id = part.get("message_id")
        if not isinstance(msg_id, int) or msg_id <= 0 or msg_id in seen_msg_ids:
            raise ValueError(f"TDMP1 invalid duplicate message_id at {idx}")
        seen_msg_ids.add(msg_id)
        if not isinstance(part.get("sha256"), str) or not _SHA256_RE.match(part["sha256"]):
            raise ValueError(f"TDMP1 invalid part sha256 at {idx}")
        total += int(part["plaintext_size"])
    if total != data["total_plaintext_size"]:
        raise ValueError("TDMP1 total_plaintext_size does not equal sum of parts")
    return data
