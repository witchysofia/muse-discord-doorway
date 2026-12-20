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
        # Room-context cache refresh: metadata only, whitelisted rooms and
        # their parents. GUILD_CREATE doubles as reconnect reconciliation.
        if event_type in ("READY", "RESUMED", "GUILD_CREATE", "GUILD_UPDATE",
                          "GUILD_DELETE", "CHANNEL_CREATE", "CHANNEL_UPDATE",
                          "CHANNEL_DELETE"):
            with self._lock:
                if event_type == "READY":
                    self.filter.ingest_ready(data)
                elif event_type == "GUILD_CREATE":
                    self.filter.ingest_guild(data, source="guild_create")
                elif event_type == "GUILD_UPDATE":
                    self.filter.ingest_guild_update(data)
                elif event_type == "GUILD_DELETE":
                    self.filter.ingest_guild_delete(data)
                elif event_type == "CHANNEL_DELETE":
                    self.filter.ingest_channel_delete(data)
                elif event_type in ("CHANNEL_CREATE", "CHANNEL_UPDATE"):
                    self.filter.update_room_context(data, source=event_type.lower())
                self.filter.save_state(self.state_path)
            self.log({"event": event_type.lower()})
            return
        if event_type in ("MESSAGE_REACTION_ADD", "MESSAGE_REACTION_REMOVE"):
            with self._lock:
                result=self.filter.handle_reaction(data, removed=event_type.endswith("REMOVE"))
                if result.get("wake"):
                    wake_id=self.queue.enqueue(result)
                    self.log({"event":"wake_enqueued","reason":result["reason"],"channel_id":result["channel_id"],"wake_id":wake_id})
                self.filter.save_state(self.state_path)
            return
        if event_type not in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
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
            # Optional decision fields: flag_action, expecting_reply,
            # sleep_seconds/sleep_hours, wake_early, proactive_disable_room.
            extras = self.filter.apply_ack_extras(payload, decision)
            self.filter.save_state(self.state_path)
        self.log({"event": "wake_acked", "reason": payload.get("reason"),
                  "channel_id": payload.get("channel_id"),
                  "spoke": bool(decision.get("spoke")), "reacted": bool(decision.get("reacted")),
                  "sent": int(decision.get("sent") or 0)})
        return {"sent_result": sent_result, **extras}

    def on_control(self, action: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Authenticated control surface: deliberate sleep, expecting-reply
        flags, proactive switches, room-context reconcile, state read.
        Log metadata only: never question/topic text."""
        with self._lock:
            if action == "state":
                result: dict[str, Any] = self.filter.control_state()
            elif action == "sleep":
                seconds = params.get("duration_seconds")
                if seconds is None and params.get("duration_hours") is not None:
                    seconds = float(params["duration_hours"]) * 3600
                if seconds is None:
                    result = {"ok": False, "error": "duration_seconds or duration_hours required"}
                else:
                    result = self.filter.set_deliberate_sleep(float(seconds))
            elif action == "wake":
                result = self.filter.wake_early()
            elif action == "expecting_reply_set":
                result = self.filter.set_expecting_reply(
                    person_id=str(params.get("person_id") or ""),
                    channel_id=str(params.get("channel_id") or ""),
                    question=str(params.get("question") or ""),
                    message_id=str(params.get("message_id") or ""),
                    context_tag=str(params.get("context_tag") or ""),
                    ttl_seconds=params.get("ttl_seconds"))
            elif action == "expecting_reply_action":
                result = self.filter.apply_flag_action(
                    str(params.get("channel_id") or ""),
                    str(params.get("person_id") or ""),
                    str(params.get("action") or ""))
            elif action == "expecting_reply_clear":
                result = self.filter.apply_flag_action(
                    str(params.get("channel_id") or ""),
                    str(params.get("person_id") or ""), "clear")
            elif action == "proactive":
                if "enabled" not in params:
                    result = {"ok": False, "error": "enabled is required"}
                else:
                    result = self.filter.set_proactive(
                        bool(params["enabled"]),
                        channel_id=str(params["channel_id"]) if params.get("channel_id") else None)
            elif action == "room_context_reconcile":
                # Host/helper may periodically reconcile metadata it fetched
                # itself; the same whitelist restriction applies.
                channels = params.get("channels")
                if isinstance(channels, list):
                    guild = {"id": params.get("guild_id") or "",
                             "name": params.get("guild_name") or "",
                             "channels": [c for c in channels if isinstance(c, dict)]}
                    cached = self.filter.ingest_guild(guild, source="reconcile")
                    result = {"ok": True, "cached": cached}
                else:
                    cached_one = self.filter.update_room_context(params, source="reconcile")
                    result = {"ok": True, "cached": 1 if cached_one else 0}
            else:
                result = {"ok": False, "error": "unknown_action"}
            self.filter.save_state(self.state_path)
        self.log({"event": f"control_{action}",
                  "channel_id": params.get("channel_id"),
                  "ok": bool(result.get("ok"))})
        if result.get("ok"):
            return 200, result
        return (404 if result.get("error") == "flag_not_found" else 400), result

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
                           self.cfg.api_host, self.cfg.api_port, on_ack=self.on_ack,
                           on_control=self.on_control)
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
    parser = argparse.ArgumentParser(description="Muse Discord doorway gateway daemon")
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
