from __future__ import annotations

import hmac
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .queue import WakeQueue

AckCallback = Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]


def make_handler(queue: WakeQueue, api_key: str, on_ack: AckCallback | None = None):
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
            supplied = self.headers.get("X-Muse-Queue-Key", "")
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
            return bool(supplied) and hmac.compare_digest(supplied, api_key)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            parsed = urlparse(self.path)
            if parsed.path == "/wake":
                self._send_json(200, queue.wake_flag())
                return
            if parsed.path == "/healthz":
                self._send_json(200, {"ok": True})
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
            match = re.fullmatch(r"/queue/([0-9a-f]+)/ack", parsed.path)
            if not match:
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            if not self._authorized():
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            length = min(int(self.headers.get("Content-Length") or 0), 65536)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                decision = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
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

    return Handler


def serve_api(queue: WakeQueue, api_key: str, host: str, port: int,
              on_ack: AckCallback | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(queue, api_key, on_ack))
    server.daemon_threads = True
    return server
