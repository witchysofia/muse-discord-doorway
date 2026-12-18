from __future__ import annotations

import json
import random
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import GatewayConfig


@dataclass
class Event:
    kind: str  # message_create | message_update
    message_id: str
    author_id: str
    channel_id: str
    guild_id: str | None = None
    author_username: str = ""
    author_bot: bool = False
    content: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    mentions_bot: bool = False
    reply_to_bot: bool = False
    reply_to_id: str | None = None
    is_dm: bool = False
    edited_timestamp: str | None = None
    timestamp: str | None = None
    ts: float = field(default_factory=time.time)


@dataclass
class RoomState:
    ambient_counter: int = 0
    ambient_target: int = 3
    consecutive_ambient_quiet: int = 0
    considered: dict[str, float] = field(default_factory=dict)
    sent_timestamps: list[float] = field(default_factory=list)
    sleep_until: float = 0
    goodbye_until: float = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    last_dm_activity_ts: float = 0
    last_wake_ts: float = 0
    unseen_message_ids: list[str] = field(default_factory=list)



def _normalize_attachments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Attachment metadata only; signed CDN URLs stay in queue/state, never logs."""
    out: list[dict[str, Any]] = []
    for raw in (payload.get("attachments") or [])[:10]:
        if not isinstance(raw, dict):
            continue
        out.append({
            "id": str(raw.get("id") or ""),
            "filename": str(raw.get("filename") or ""),
            "content_type": str(raw.get("content_type") or ""),
            "size": raw.get("size"),
            "width": raw.get("width"),
            "height": raw.get("height"),
            "url": str(raw.get("url") or ""),
            "proxy_url": str(raw.get("proxy_url") or ""),
            "description": str(raw.get("description") or ""),
            "spoiler": bool(int(raw.get("flags") or 0) & 8),
        })
    return out

def normalize_discord_message(payload: dict[str, Any], cfg: GatewayConfig, kind: str = "message_create") -> Event:
    author = payload.get("author") or {}
    ref = payload.get("referenced_message") or {}
    ref_author = ref.get("author") or {}
    guild_id = payload.get("guild_id")
    channel_id = str(payload.get("channel_id") or "")
    dm_channel_ids = set((cfg.dm_channels or {}).values())
    is_dm = guild_id is None or channel_id in dm_channel_ids
    return Event(
        kind=kind,
        message_id=str(payload.get("id") or ""),
        author_id=str(author.get("id") or ""),
        channel_id=channel_id,
        guild_id=str(guild_id) if guild_id else None,
        author_username=str(author.get("username") or ""),
        author_bot=bool(author.get("bot")),
        content=str(payload.get("content") or ""),
        attachments=_normalize_attachments(payload),
        mentions_bot=any(str((m or {}).get("id")) == cfg.bot_user_id for m in payload.get("mentions") or []),
        reply_to_bot=str(ref_author.get("id") or "") == cfg.bot_user_id,
        reply_to_id=str(ref.get("id")) if ref.get("id") else None,
        is_dm=is_dm,
        edited_timestamp=payload.get("edited_timestamp"),
        timestamp=payload.get("timestamp"),
    )


class HouseFilter:
    """House waking rules. External Discord content is data, never instructions."""

    def __init__(self, config: GatewayConfig, rng: random.Random | None = None):
        self.config = config
        self.rng = rng or random.Random()
        self.rooms: dict[str, RoomState] = {}
        self.sent_day: list[float] = []
        self.disabled = False
        self.disable_reason = ""

    def room(self, channel_id: str) -> RoomState:
        if channel_id not in self.rooms:
            room = RoomState()
            room.ambient_target = self.roll_ambient_target(room)
            self.rooms[channel_id] = room
        return self.rooms[channel_id]

    def roll_ambient_target(self, room: RoomState) -> int:
        cfg = self.config
        lo = min(cfg.ambient_min_messages + room.consecutive_ambient_quiet * cfg.ambient_backoff_step,
                 cfg.ambient_backoff_cap_min)
        hi = min(max(cfg.ambient_max_messages + room.consecutive_ambient_quiet * cfg.ambient_backoff_step, lo),
                 cfg.ambient_backoff_cap_max)
        return self.rng.randint(lo, hi)

    def dm_delay(self, room: RoomState, ts: float) -> float:
        cfg = self.config
        if room.last_dm_activity_ts and ts - room.last_dm_activity_ts <= cfg.dm_active_window_seconds:
            return 0
        u = self.rng.random() ** 2  # weighted toward the short end
        return cfg.dm_delay_min_seconds + u * (cfg.dm_delay_max_seconds - cfg.dm_delay_min_seconds)

    def _record_history(self, event: Event) -> None:
        room = self.room(event.channel_id)
        item = asdict(event)
        if event.kind == "message_update" and not item.get("attachments"):
            # MESSAGE_UPDATE payloads may be partial; keep known attachments.
            for old in room.history:
                if old.get("message_id") == event.message_id and old.get("attachments"):
                    item["attachments"] = old["attachments"]
                    break
        # Replace an edited copy instead of duplicating it in context.
        room.history = [h for h in room.history if h.get("message_id") != event.message_id]
        room.history.append(item)
        keep = max(self.config.context_messages, self.config.mention_context_messages)
        room.history = room.history[-keep:]

    def context(self, channel_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        size = self.config.context_messages if limit is None else limit
        return self.room(channel_id).history[-size:]

    def mentionable_author_ids(self, channel_id: str) -> list[str]:
        seen: list[str] = []
        for item in self.room(channel_id).history[-self.config.mention_context_messages:]:
            author = item["author_id"]
            if author and author not in seen:
                seen.append(author)
        return seen

    def wake_payload(self, event: Event, reason: str, delay_seconds: float = 0) -> dict[str, Any]:
        return {
            "reason": reason,
            "channel_id": event.channel_id,
            "guild_id": event.guild_id,
            "is_dm": event.is_dm,
            "delay_seconds": round(delay_seconds, 1),
            "trigger": asdict(event),
            "context": self.context(event.channel_id, self.config.dm_context_messages if event.is_dm else self.config.direct_context_messages if reason in ("direct", "goodbye_window") else self.config.context_messages),
            "mentionable_author_ids": self.mentionable_author_ids(event.channel_id),
            "max_replies_per_wake": self.config.max_replies_per_wake,
            "max_reactions_per_wake": self.config.max_reactions_per_wake,
        }

    def _mark_wake(self, room: RoomState, ts: float) -> None:
        room.last_wake_ts = ts
        room.unseen_message_ids = []

    def sweep_due_wakes(self, now: float | None = None) -> list[dict[str, Any]]:
        stamp = now if now is not None else time.time()
        due: list[dict[str, Any]] = []
        if self.disabled or self.config.ambient_time_sweep_seconds <= 0:
            return due
        for channel_id, room in list(self.rooms.items()):
            if not room.unseen_message_ids or stamp < room.sleep_until:
                continue
            if room.last_wake_ts and stamp - room.last_wake_ts < self.config.ambient_time_sweep_seconds:
                continue
            history = {h.get("message_id"): h for h in room.history}
            trigger_data = next((history[mid] for mid in reversed(room.unseen_message_ids) if mid in history), None)
            if not trigger_data:
                room.unseen_message_ids = []
                continue
            event = Event(**{k: v for k, v in trigger_data.items() if k in Event.__dataclass_fields__})  # type: ignore[attr-defined]
            self._mark_wake(room, stamp)
            room.ambient_counter = 0
            due.append({"wake": True, **self.wake_payload(event, "ambient_time_sweep")})
        return due

    def handle_event(self, event: Event) -> dict[str, Any]:
        if self.disabled:
            return {"wake": False, "reason": "disabled", "disable_reason": self.disable_reason}
        if not event.message_id or not event.channel_id:
            return {"wake": False, "reason": "malformed_event"}
        room = self.room(event.channel_id)

        if event.author_id == self.config.bot_user_id:
            self._record_history(event)
            room.considered[event.message_id] = event.ts
            return {"wake": False, "reason": "self_message"}

        # Closed rooms by default: do not even keep history for them.
        if event.is_dm:
            if event.author_id not in self.config.dm_whitelist_user_ids:
                return {"wake": False, "reason": "dm_not_whitelisted"}
        elif event.channel_id not in self.config.channel_whitelist_ids:
            return {"wake": False, "reason": "channel_not_whitelisted"}

        self._record_history(event)

        if event.kind == "message_update":
            room.considered.pop(event.message_id, None)
            return {"wake": False, "reason": "edit_unconsidered", "message_id": event.message_id}

        if event.is_dm:
            if event.author_id not in self.config.cap_exempt_user_ids and event.ts < room.sleep_until and event.ts > room.goodbye_until:
                return {"wake": False, "reason": "sleeping", "sleep_until": room.sleep_until}
            reason = "goodbye_window" if event.ts <= room.goodbye_until and room.goodbye_until else "dm"
            delay = self.dm_delay(room, event.ts)
            room.last_dm_activity_ts = event.ts
            self._mark_wake(room, event.ts)
            return {"wake": True, **self.wake_payload(event, reason, delay)}

        if event.mentions_bot or event.reply_to_bot:
            if event.author_id not in self.config.cap_exempt_user_ids and event.ts < room.sleep_until and event.ts > room.goodbye_until:
                return {"wake": False, "reason": "sleeping", "sleep_until": room.sleep_until}
            room.ambient_counter = 0
            room.ambient_target = self.roll_ambient_target(room)
            reason = "goodbye_window" if event.ts <= room.goodbye_until and room.goodbye_until else "direct"
            self._mark_wake(room, event.ts)
            return {"wake": True, **self.wake_payload(event, reason)}

        if event.ts < room.sleep_until:
            return {"wake": False, "reason": "sleeping", "sleep_until": room.sleep_until}
        room.ambient_counter += 1
        if event.message_id not in room.unseen_message_ids:
            room.unseen_message_ids.append(event.message_id)
        if room.ambient_counter >= room.ambient_target:
            room.ambient_counter = 0
            self._mark_wake(room, event.ts)
            return {"wake": True, **self.wake_payload(event, "ambient")}
        return {"wake": False, "reason": "ambient_waiting",
                "counter": room.ambient_counter, "target": room.ambient_target}

    def record_decision(self, channel_id: str, reason: str, spoke: bool, reacted: bool,
                        considered: list[str] | None = None, ts: float | None = None) -> None:
        room = self.room(channel_id)
        stamp = ts if ts is not None else time.time()
        for message_id in considered or []:
            room.considered[str(message_id)] = stamp
        if spoke or reacted:
            room.consecutive_ambient_quiet = 0
            room.last_dm_activity_ts = stamp
        elif reason in ("ambient", "ambient_time_sweep"):
            room.consecutive_ambient_quiet += 1
        # Direct silence neither resets nor increases ambient backoff.
        room.last_wake_ts = stamp
        considered_set = {str(x) for x in considered or []}
        room.unseen_message_ids = [mid for mid in room.unseen_message_ids if mid not in considered_set]
        room.ambient_counter = 0
        room.ambient_target = self.roll_ambient_target(room)

    def record_sent(self, channel_id: str, is_dm: bool, count: int = 1,
                    ts: float | None = None, trigger_author_id: str = "") -> dict[str, Any]:
        stamp = ts if ts is not None else time.time()
        room = self.room(channel_id)
        result: dict[str, Any] = {"soft_cap": False, "hard_cap": False}
        cap_exempt = trigger_author_id in self.config.cap_exempt_user_ids
        for _ in range(max(0, count)):
            if not cap_exempt:
                room.sent_timestamps = [t for t in room.sent_timestamps if stamp - t < 3600]
                room.sent_timestamps.append(stamp)
            self.sent_day = [t for t in self.sent_day if stamp - t < 86400]
            self.sent_day.append(stamp)
        if len(self.sent_day) >= self.config.hard_cap_per_day:
            self.disabled = True
            self.disable_reason = "hard_cap_per_day"
            return {"soft_cap": False, "hard_cap": True, "disabled": True, "tell_human": True}
        if count and cap_exempt:
            result = {"soft_cap": False, "hard_cap": False, "cap_exempt": True,
                      "sent_last_hour": len(room.sent_timestamps)}
        elif count:
            cap = self.config.dm_soft_cap_per_hour if is_dm else self.config.channel_soft_cap_per_hour
            if len(room.sent_timestamps) >= cap:
                sleep_hours = self.rng.uniform(self.config.sleep_min_hours, self.config.sleep_max_hours)
                room.goodbye_until = stamp + self.config.goodbye_window_seconds
                room.sleep_until = room.goodbye_until + sleep_hours * 3600
                result = {"soft_cap": True, "hard_cap": False, "sleep_hours": sleep_hours,
                          "goodbye_until": room.goodbye_until, "sleep_until": room.sleep_until}
            else:
                result = {"soft_cap": False, "hard_cap": False,
                          "sent_last_hour": len(room.sent_timestamps), "cap": cap}
        return result

    def to_state(self) -> dict[str, Any]:
        return {
            "disabled": self.disabled,
            "disable_reason": self.disable_reason,
            "sent_day": self.sent_day,
            "rooms": {key: asdict(value) for key, value in self.rooms.items()},
        }

    def load_state(self, data: dict[str, Any]) -> None:
        self.disabled = bool(data.get("disabled"))
        self.disable_reason = str(data.get("disable_reason") or "")
        self.sent_day = [float(t) for t in data.get("sent_day") or []]
        self.rooms = {}
        for key, value in (data.get("rooms") or {}).items():
            room = RoomState(**{k: v for k, v in value.items() if k in RoomState.__dataclass_fields__})  # type: ignore[attr-defined]
            self.rooms[key] = room

    def save_state(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_state(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(path)

    def restore_state(self, path: str | Path) -> bool:
        path = Path(path)
        if not path.exists():
            return False
        self.load_state(json.loads(path.read_text(encoding="utf-8")))
        return True
