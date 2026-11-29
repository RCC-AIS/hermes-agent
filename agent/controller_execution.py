"""Opt-in controller execution delivery with a profile-owned pending outbox.

The controller remains the audit ledger. Pending delivery is not inference
telemetry and confers no permission to execute state-changing operations offline.
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any
from uuid import uuid4

from hermes_constants import get_hermes_home, profile_name_for_home
from utils.files import atomic_json_write, fsync_directory

logger = logging.getLogger(__name__)


def emit_event(client: Any, *args: Any, **fields: Any) -> None:
    """Balance exceptional exits even when client initialization did not finish."""
    if client is not None:
        client.emit(*args, **fields)


class ControllerExecutionClient:
    """Deliver governed Chief events without granting other profiles authority."""

    _SENSITIVE = ("key", "token", "secret", "password", "authorization", "private")

    def __init__(self, agent: Any) -> None:
        """Resolve identity and pending state from the owning session store."""
        self.agent = agent
        self.run_id = uuid4().hex
        db_path = getattr(getattr(agent, "_session_db", None), "db_path", None)
        home = Path(db_path).parent if db_path else get_hermes_home()
        self.profile = profile_name_for_home(home)
        self.base_url = str(os.getenv("HERMES_CONTROLLER_BASE_URL", "")).rstrip("/")  # health: allow HX002 -- existing operator-provisioned endpoint, not a new setting
        self.contract = os.getenv("HERMES_CONTROLLER_CONTRACT_VERSION", "hermes-governed-read-only-v1")  # health: allow HX002 -- preserve the existing operator-selected contract without permission promotion
        self.enabled = self.profile == "hermes-chief" and bool(self.base_url)
        self.pending = home / "logs" / "controller-pending"

    def received(self, message: Any, *, admitted: bool = False) -> None:
        """Audit all requests, but enable task lifecycle only after turn admission."""
        self.emit("request_received" if admitted else "execution_event", "Received",
                  operator_request=str(message), task_classification="conversation_or_actionable")

    def failed(self, exc: BaseException) -> None:
        """Record a bounded failure category without persisting exception text."""
        self.emit("request_failed", "Failed", error_type=type(exc).__name__[:200])

    def emit(self, event_type: str, status: str, **fields: Any) -> None:
        """Queue before delivery; telemetry failure never replaces a turn."""
        if not self.enabled:
            return
        try:
            payload = self._sanitize({
                "run_id": self.run_id,
                "event_id": str(uuid4()),
                "session_id": getattr(self.agent, "session_id", None),
                "parent_run_id": getattr(self.agent, "_controller_parent_run_id", None),
                "agent": "hermes",
                "runtime_profile": self.profile,
                "event_type": event_type,
                "status": status,
                "model": getattr(self.agent, "model", None),
                "provider": getattr(self.agent, "provider", None),
                "auth_mode": getattr(self.agent, "auth_mode", None),
                "created_at": datetime.now(UTC).isoformat(),
                **fields,
            })
            self.pending.mkdir(parents=True, exist_ok=True, mode=0o700)
            target = self.pending / f"{payload['created_at'].replace(':', '-')}-{payload['event_id']}.json"
            atomic_json_write(target, payload, mode=0o600, fsync_dir=True)
            self._replay()
        except (OSError, ValueError, RuntimeError, TypeError, HTTPException) as exc:
            # Never log exception text: it can contain a request or credential.
            logger.warning("Controller audit delivery pending/unavailable (%s)", type(exc).__name__)

    def _request(self, path: str, payload: dict | None = None) -> dict:
        """Use only the configured controller and bound profile contract."""
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json", "X-Hermes-Profile": self.profile,
                     "X-Hermes-Contract-Version": self.contract},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            encoded = response.read(2_000_001)
            if len(encoded) > 2_000_000:
                raise ValueError("Controller response exceeds delivery bound")
            return json.loads(encoded)

    def _replay(self) -> None:
        """Replay a bounded batch; deduplicate a crash after acknowledgement."""
        # This explicitly Linux-hosted integration grants no other profile access.
        import fcntl

        with (self.pending / ".delivery.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            for target in sorted(self.pending.glob("*.json"))[:20]:
                payload = json.loads(target.read_text(encoding="utf-8-sig"))
                run = urllib.parse.quote(payload["run_id"], safe="")
                rows = self._request(f"/hermes/executions/events?limit=200&run_id={run}")["events"]
                acknowledged = any(
                    row.get("metadata", {}).get("event_id") == payload["event_id"]
                    for row in rows
                )
                if not acknowledged and len(rows) >= 200:
                    raise RuntimeError("Audit replay needs operator reconciliation")
                if not acknowledged:
                    receipt = self._request("/hermes/executions/events", payload)
                    if receipt.get("event_id") != payload["event_id"] or receipt.get("run_id") != payload["run_id"]:
                        raise ValueError("Controller acknowledgement mismatch")
                target.unlink()
                fsync_directory(self.pending)

    def _sanitize(self, value: Any, key: str = "", depth: int = 0) -> Any:
        """Apply controller-equivalent recursive redaction before persistence."""
        if any(term in key.lower() for term in self._SENSITIVE):
            return "[redacted]"
        if depth > 12:
            return "[depth limit]"
        if isinstance(value, dict):
            return {str(k)[:200]: self._sanitize(v, str(k), depth + 1)
                    for k, v in list(value.items())[:100] if v is not None}
        if isinstance(value, list):
            return [self._sanitize(v, key, depth + 1) for v in value[:100]]
        if isinstance(value, str):
            value = re.sub(r"(?is)-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
                           "[redacted]", value)
            value = re.sub(r"(?i)\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{10,})",
                           "[redacted]", value)
            value = re.sub(r"(?i)(bearer\s+|(?:password|api[_-]?key|access[_-]?token|secret)\s*[:=]\s*)[^\s,;]+",
                           r"\1[redacted]", value)
            return value[:10000] + ("...[truncated]" if len(value) > 10000 else "")
        return value
