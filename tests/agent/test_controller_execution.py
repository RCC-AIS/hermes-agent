from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from agent.controller_execution import ControllerExecutionClient


class _Agent:
    session_id = "session-1"
    _parent_session_id = None
    model = "test-model"
    provider = "test-provider"
    auth_mode = "test"


def test_local_fallback_redacts_and_persists(tmp_path, monkeypatch):
    """Execution delivery must never put request content in inference telemetry."""
    target = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("HERMES_INFERENCE_LEDGER", str(target))
    monkeypatch.delenv("HERMES_CONTROLLER_BASE_URL", raising=False)
    home = tmp_path / "profiles" / "hermes-chief"
    agent = _Agent()
    agent._session_db = SimpleNamespace(db_path=home / "state.db")
    monkeypatch.setenv("HERMES_CONTROLLER_BASE_URL", "http://127.0.0.1:1")
    client = ControllerExecutionClient(agent)
    client.emit("request_received", "Received", api_key="secret",
                operator_request="password=canary-value Bearer fake-credential",
                tool_call={"authorization": "secret"})
    assert not target.exists()
    pending = list((home / "logs" / "controller-pending").glob("*.json"))
    assert len(pending) == 1
    row = json.loads(pending[0].read_text())
    assert row["api_key"] == "[redacted]"
    assert row["tool_call"]["authorization"] == "[redacted]"
    assert "canary-value" not in row["operator_request"]
    assert "fake-credential" not in row["operator_request"]
    assert pending[0].stat().st_mode & 0o777 == 0o600


def test_pending_delivery_replays_once_after_lost_ack(tmp_path, monkeypatch):
    """Replay admitted events after restart without duplicate controller writes."""
    received = []
    lose_ack = [True]

    class Handler(BaseHTTPRequestHandler):
        """Serve the controller admission contract over an isolated loopback socket."""

        def log_message(self, *args):
            """Keep test payloads out of stderr."""

        def do_GET(self):
            """Return independently stored admission receipts."""
            data = json.dumps({"events": [{"metadata": r} for r in received]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            """Simulate an accepted write whose first acknowledgement is lost."""
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(payload)
            if lose_ack[0]:
                lose_ack[0] = False
                self.connection.sendall(b"NOT-HTTP\r\n\r\n")
                self.close_connection = True
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    home = tmp_path / "profiles" / "hermes-chief"
    agent = _Agent()
    agent._session_db = SimpleNamespace(db_path=home / "state.db")
    monkeypatch.setenv("HERMES_CONTROLLER_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        first = ControllerExecutionClient(agent)
        first.received("Inspect health", admitted=False)
        assert len(list((home / "logs" / "controller-pending").glob("*.json"))) == 1
        second = ControllerExecutionClient(agent)
        second.received("Inspect Plane", admitted=True)
        assert len(received) == 2
        assert received[0]["run_id"] == first.run_id
        assert received[1]["run_id"] == second.run_id
        assert received[0]["event_type"] == "execution_event"
        assert received[1]["event_type"] == "request_received"
        assert not list((home / "logs" / "controller-pending").glob("*.json"))
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_other_profile_cannot_inherit_chief_controller_identity(tmp_path, monkeypatch):
    """A process-wide endpoint must not confer Chief attribution on another profile."""
    home = tmp_path / "profiles" / "other-agent"
    agent = _Agent()
    agent._session_db = SimpleNamespace(db_path=home / "state.db")
    monkeypatch.setenv("HERMES_CONTROLLER_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("HERMES_CONTROLLER_PROFILE_NAME", "hermes-chief")
    ControllerExecutionClient(agent).emit("request_received", "Received")
    assert not home.exists()


def test_unwritable_pending_delivery_is_fail_open(tmp_path, monkeypatch, caplog):
    """Conversation telemetry errors cannot replace the underlying user outcome."""
    home = tmp_path / "profiles" / "hermes-chief"
    home.mkdir(parents=True)
    (home / "logs").touch()
    agent = _Agent()
    agent._session_db = SimpleNamespace(db_path=home / "state.db")
    monkeypatch.setenv("HERMES_CONTROLLER_BASE_URL", "http://127.0.0.1:1")
    ControllerExecutionClient(agent).emit("request_received", "Received", operator_request="private-canary")
    assert "private-canary" not in caplog.text
    assert "pending/unavailable" in caplog.text


def test_failed_event_records_exception_class_without_exception_text(tmp_path, monkeypatch):
    """Failure evidence must remain useful without persisting arbitrary exception text."""
    home = tmp_path / "profiles" / "hermes-chief"
    agent = _Agent()
    agent._session_db = SimpleNamespace(db_path=home / "state.db")
    monkeypatch.setenv("HERMES_CONTROLLER_BASE_URL", "http://127.0.0.1:1")

    ControllerExecutionClient(agent).failed(RuntimeError("signed-url-private-canary"))

    pending = list((home / "logs" / "controller-pending").glob("*.json"))
    assert len(pending) == 1
    row = json.loads(pending[0].read_text())
    assert row["event_type"] == "request_failed"
    assert row["error_type"] == "RuntimeError"
    assert "signed-url-private-canary" not in pending[0].read_text()
