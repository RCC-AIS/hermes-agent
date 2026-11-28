"""Fail-open, metadata-only inference governance ledger."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()


def _ledger_path() -> Path:
    configured = os.getenv("HERMES_INFERENCE_LEDGER")
    if configured:
        return Path(configured)
    from hermes_constants import get_hermes_home
    return get_hermes_home() / "inference-ledger.jsonl"


def _usage(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _effort(kwargs: dict[str, Any]) -> Any:
    if kwargs.get("reasoning_effort"):
        return kwargs.get("reasoning_effort")
    body = kwargs.get("request") or {}
    extra = body.get("body", {}).get("extra_body") if isinstance(body, dict) else None
    reasoning = extra.get("reasoning") if isinstance(extra, dict) else None
    return reasoning.get("effort") if isinstance(reasoning, dict) else None


def _row(hook_name: str, event: dict[str, Any]) -> dict[str, Any]:
    usage = _usage(event.get("usage"))
    provider = event.get("provider")
    model = event.get("model")
    fallback_route = event.get("fallback_route")
    fallback_used = bool(event.get("fallback_used"))
    if fallback_route:
        fallback_used = True
    requested_provider = event.get("requested_provider") or provider
    requested_model = event.get("requested_model") or model
    outcome = "failure" if event.get("error") or event.get("error_type") else "success"
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task_id": event.get("task_id"), "session_id": event.get("session_id"),
        "agent": event.get("agent") or "hermes",
        "parent_agent": event.get("parent_agent"),
        "inference_surface": "auxiliary" if hook_name.endswith("auxiliary_call") else "primary",
        "task_class": event.get("aux_task"),
        "provider_requested": requested_provider, "provider_actual": provider,
        "model_requested": requested_model, "model_actual": event.get("response_model") or model,
        "reasoning_effort": _effort(event),
        "billing_status": usage.get("cost_status") or event.get("billing_status"),
        "input_tokens": usage.get("prompt_tokens", usage.get("input_tokens")),
        "output_tokens": usage.get("completion_tokens", usage.get("output_tokens")),
        "total_tokens": usage.get("total_tokens"),
        "latency_ms": round(float(event.get("api_duration", 0)) * 1000) if event.get("api_duration") is not None else None,
        "outcome": outcome, "error_category": event.get("error_type") or event.get("reason"),
        "retry_count": event.get("retry_count"),
        "escalation_used": bool(event.get("escalation_used")),
        "escalation_from": event.get("escalation_from"), "escalation_to": event.get("escalation_to"),
        "escalation_reason": event.get("escalation_reason"),
        "escalation_requested_by": event.get("escalation_requested_by"),
        "fallback_used": fallback_used,
        "fallback_from": event.get("fallback_from"),
        "fallback_to": (fallback_route[1] if isinstance(fallback_route, (list, tuple)) and len(fallback_route) > 1 else None),
        "fallback_reason": event.get("fallback_reason"),
        "estimated_metered_cost": usage.get("estimated_cost_usd"),
    }


def record_lifecycle(hook_name: str, **event: Any) -> None:
    """Append one sanitized metadata row; observer failures never affect inference."""
    if hook_name not in {"post_api_request", "api_request_error", "post_auxiliary_call"}:
        return
    try:
        path = _ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(_row(hook_name, event), sort_keys=True, separators=(",", ":")) + "\n"
        with _LOCK, path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        logger.warning("Inference ledger write failed; continuing without telemetry", exc_info=True)
