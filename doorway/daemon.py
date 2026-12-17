from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path
from typing import Any

from .api import serve_api
from .config import GatewayConfig
from .filter import HouseFilter, normalize_discord_message
from .gateway import GatewayClient
from .queue import WakeQueue


class Daemon:
    def __init__(self, cfg: GatewayConfig):
        self.cfg = cfg
        state_dir = Path(cfg.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = state_dir / "filter-state.json"
        self.log_path = state_dir / "daemon-log.jsonl"
        self.queue = WakeQueue(state_dir / "wakes.sqlite3")
        self.filter = HouseFilter(cfg)
        self.filter.restore_state(self.state_path)
        self._lock = threading.Lock()

    def log(self, entry: dict[str, Any]) -> None:
        # Metadata only: never log tokens, API keys, or message bodies here.
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")

    def on_dispatch(self, event_type: str, data: dict[str, Any]) -> None:
        if event_type not in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
            if event_type in ("READY", "RESUMED"):
                self.log({"event": event_type.lower()})
            return
        kind = "message_create" if event_type == "MESSAGE_CREATE" else "message_update"
        event = normalize_discord_message(data, self.cfg, kind=kind)
        with self._lock:
            result = self.filter.handle_event(event)
            if result.get("wake"):
                wake_id = self.queue.enqueue(result)
                self.log({"event": "wake_enqueued", "reason": result["reason"],
                          "channel_id": result["channel_id"], "wake_id": wake_id})
            self.filter.save_state(self.state_path)

    def on_ack(self, payload: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.filter.record_decision(
                channel_id=str(payload.get("channel_id") or ""),
                reason=str(payload.get("reason") or ""),
                spoke=bool(decision.get("spoke")),
                reacted=bool(decision.get("reacted")),
                considered=[str(x) for x in decision.get("considered") or []],
            )
            sent_result = self.filter.record_sent(
                channel_id=str(payload.get("channel_id") or ""),
                is_dm=bool(payload.get("is_dm")),
                count=int(decision.get("sent") or 0),
                trigger_author_id=str((payload.get("trigger") or {}).get("author_id") or ""),
            )
            self.filter.save_state(self.state_path)
        self.log({"event": "wake_acked", "reason": payload.get("reason"),
                  "channel_id": payload.get("channel_id"),
                  "spoke": bool(decision.get("spoke")), "reacted": bool(decision.get("reacted")),
                  "sent": int(decision.get("sent") or 0)})
        return {"sent_result": sent_result}

    def sweep_loop(self) -> None:
        while True:
            time.sleep(60)
            with self._lock:
                for result in self.filter.sweep_due_wakes():
                    wake_id = self.queue.enqueue(result)
                    self.log({"event": "wake_enqueued", "reason": result["reason"],
                              "channel_id": result["channel_id"], "wake_id": wake_id})
                self.filter.save_state(self.state_path)

    def run(self, api_only: bool = False) -> None:
        server = serve_api(self.queue, self.cfg.queue_api_key,
                           self.cfg.api_host, self.cfg.api_port, on_ack=self.on_ack)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        threading.Thread(target=self.sweep_loop, daemon=True).start()
        self.log({"event": "api_started", "host": self.cfg.api_host, "port": self.cfg.api_port})
        try:
            if api_only:
                thread.join()
            else:
                GatewayClient(self.cfg, self.on_dispatch).run_forever()
        finally:
            server.shutdown()
            self.queue.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Muse Oracle Discord gateway daemon")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("--check", action="store_true", help="validate config/env and exit")
    parser.add_argument("--api-only", action="store_true", help="serve queue API without gateway connection")
    args = parser.parse_args()
    cfg = GatewayConfig.load(args.config)
    problems = cfg.validate_for_run()
    if args.check:
        print(json.dumps({"ok": not problems, "problems": problems}, indent=2))
        raise SystemExit(0 if not problems else 1)
    if problems and not args.api_only:
        raise SystemExit("refusing to run: " + "; ".join(problems))
    if args.api_only and not cfg.queue_api_key:
        raise SystemExit("refusing api-only run: DOORWAY_QUEUE_API_KEY env is missing")
    Daemon(cfg).run(api_only=args.api_only)


if __name__ == "__main__":
    main()
