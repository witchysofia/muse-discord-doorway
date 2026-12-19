from __future__ import annotations

import hmac
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .queue import WakeQueue

AckCallback = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]
# Control actions (sleep, expecting-reply flags, proactive switches,
# room-context reconcile) return (http_status, payload).
ControlCallback = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]

_CONTROL_POST_ROUTES = {
    "/control/sleep": "sleep",
    "/control/wake": "wake",
    "/control/expecting-reply": "expecting_reply_set",
    "/control/expecting-reply/action": "expecting_reply_action",
    "/control/proactive": "proactive",
    "/control/room-context": "room_context_reconcile",
}


def make_handler(queue: WakeQueue, api_key: str, on_ack: AckCallback | None = None,
                 on_control: ControlCallback | None = None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MuseGateway/0.1"

        def log_message(self, format: str, *args: Any) -> None:  # keep bodies/keys out of logs
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            if not api_key:
                return False
            supplied = self.headers.get("X-Muse-Queue-Key", "") or \
                self.headers.get("X-Doorway-Queue-Key", "") or \
                self.headers.get("X-Mochi-Queue-Key", "")  # legacy lived connector header
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
            return bool(supplied) and hmac.compare_digest(supplied, api_key)

        def _read_json_body(self) -> dict[str, Any] | None:
            length = min(int(self.headers.get("Content-Length") or 0), 65536)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            return body if isinstance(body, dict) else None

        def _control(self, action: str, params: dict[str, Any]) -> None:
            if not self._authorized():
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if on_control is None:
                self._send_json(501, {"ok": False, "error": "control_not_available"})
                return
            try:
                status, payload = on_control(action, params)
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "invalid_params"})
                return
            self._send_json(status, payload)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            if parsed.path == "/wake":
                self._send_json(200, queue.wake_flag())
                return
            if parsed.path == "/healthz":
                self._send_json(200, {"ok": True})
                return
            if parsed.path == "/control/state":
                self._control("state", {})
                return
            if parsed.path == "/queue":
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                try:
                    limit = int((query.get("limit") or ["10"])[0])
                except ValueError:
                    limit = 10
                channels = None
                if "channels" in query:
                    channels = [c for c in query["channels"][0].split(",") if c]
                self._send_json(200, {"ok": True,
                                      "wakes": queue.fetch_pending(limit=limit, channel_ids=channels)})
                return
            if parsed.path == "/queue/volume":
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                try:
                    window = float((parse_qs(parsed.query).get("window") or ["3600"])[0])
                except ValueError:
                    window = 3600
                self._send_json(200, {"ok": True, **queue.volume(window)})
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            if parsed.path in _CONTROL_POST_ROUTES:
                if not self._authorized():
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                body = self._read_json_body()
                if body is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                self._control(_CONTROL_POST_ROUTES[parsed.path], body)
                return
            match = re.fullmatch(r"/queue/([0-9a-f]+)/ack", parsed.path)
            if not match:
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            if not self._authorized():
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            decision = self._read_json_body()
            if decision is None:
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return
            result = queue.ack(match.group(1), decision)
            if result is None:
                self._send_json(404, {"ok": False, "error": "wake_not_found"})
                return
            extra: dict[str, Any] = {}
            if on_ack and not result.get("already_acked"):
                extra = on_ack(result.pop("payload"), decision) or {}
            else:
                result.pop("payload", None)
            self._send_json(200, {**result, **extra})

        def do_DELETE(self) -> None:  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            if parsed.path == "/control/expecting-reply":
                query = parse_qs(parsed.query)
                self._control("expecting_reply_clear", {
                    "channel_id": (query.get("channel_id") or [""])[0],
                    "person_id": (query.get("person_id") or [""])[0],
                })
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

    return Handler


def serve_api(queue: WakeQueue, api_key: str, host: str, port: int,
              on_ack: AckCallback | None = None,
              on_control: ControlCallback | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(queue, api_key, on_ack, on_control))
    server.daemon_threads = True
    return server
