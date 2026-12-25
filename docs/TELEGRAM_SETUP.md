# Optional Telegram Storage Connector Setup

STOWPOST does **not** require Telegram. Local filesystem and S3-compatible providers operate independently.

When you choose to attach a personal Telegram account as an optional storage tier (e.g., `COLD` or `BACKUP` archive storage):

1. Create an `api_id` and `api_hash` at [my.telegram.org](https://my.telegram.org).
2. Install optional Telegram transport dependencies:
   ```bash
   pip install "stowpost[telegram]"
   ```
3. Register the provider via the **Storage Providers** console tab or `POST /v1/providers` (`kind: "telegram"`).
   - Phone numbers must use international E.164 format (e.g., `+15551234567`).
   - `api_hash` and session strings are sealed at rest with `STOWPOST_MASTER_KEY` and never returned in API responses.
4. Keep `STOWPOST_TELEGRAM_PUBLIC_SERVING=false` (the default) unless you have verified compliance with Telegram's Terms of Service for public redistribution.

## Enforced Limits & Failure Modes
- Single objects are capped at `2,000,000,000` bytes (`TDENC2` encrypted objects have a slightly smaller plaintext limit due to envelope overhead).
- `FLOOD_WAIT_<N>` responses trigger per-provider cooldowns; STOWPOST never rotates accounts or pools credentials to evade rate limits.
- If Telegram disconnects or enters cooldown, STOWPOST degrades only Telegram-hosted replicas—local and S3 objects remain fully accessible.
