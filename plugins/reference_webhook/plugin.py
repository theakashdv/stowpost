"""Reference outbound webhook plugin for STOWPOST v2.0."""

from __future__ import annotations

from typing import Any

from core.automation.engine import sanitize_url_for_log


class ReferenceWebhookPlugin:
    """Dispatches bounded webhook notifications using PluginContext permissions."""

    def health(self, ctx: Any) -> dict[str, object]:
        has_webhook_perm = ctx.has_permission("webhooks:send")
        return {
            "status": "healthy" if has_webhook_perm else "degraded",
            "detail": "reference-webhook ready" if has_webhook_perm else "missing webhooks:send permission",
        }

    async def run(self, ctx: Any, payload: dict[str, object]) -> dict[str, object]:
        ctx.require_permission("events:receive")
        ctx.require_permission("webhooks:send")

        target_url = str(payload.get("url") or ctx.config.get("url") or "").strip()
        if not target_url:
            raise ValueError("Webhook target 'url' is required in plugin config or payload")

        safe_url = ctx.validate_url(target_url)
        logged_url = sanitize_url_for_log(safe_url)
        dry_run = bool(payload.get("dry_run", False))
        event_payload = {
            "plugin": ctx.plugin_name,
            "workspace_id": ctx.workspace_id,
            "event": payload.get("event", "plugin.execute"),
            "data": payload.get("data", {}),
        }

        if dry_run:
            return {
                "status": "dry_run",
                "url": logged_url,
                "would_send": event_payload,
            }

        res = await ctx.http_post(safe_url, event_payload)

        if ctx.has_permission("audit:write"):
            ctx.write_audit(
                "plugin.webhook.sent",
                "plugin",
                ctx.plugin_id,
                {"url": logged_url, "status_code": res["status_code"]},
            )

        return {
            "status": "dispatched" if res["ok"] else "error",
            "url": logged_url,
            "status_code": res["status_code"],
        }
