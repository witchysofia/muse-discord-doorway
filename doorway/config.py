from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class GatewayConfig:
    application_id: str = ""
    guild_id: str = ""
    bot_user_id: str = ""
    dm_whitelist_user_ids: list[str] = field(default_factory=list)
    channel_whitelist_ids: list[str] = field(default_factory=list)
    dm_channels: dict[str, str] = field(default_factory=dict)
    cap_exempt_user_ids: list[str] = field(default_factory=list)
    context_messages: int = 50
    direct_context_messages: int = 15
    dm_context_messages: int = 25
    mention_context_messages: int = 10
    ambient_min_messages: int = 2
    ambient_max_messages: int = 5
    ambient_backoff_step: int = 2
    ambient_backoff_cap_min: int = 25
    ambient_backoff_cap_max: int = 40
    ambient_time_sweep_seconds: float = 3600
    # Heat-sensitive ambient sweep: interval shrinks toward the floor in a
    # lively room and cools back toward ambient_time_sweep_seconds.
    ambient_heat_enabled: bool = True
    ambient_heat_floor_seconds: float = 180
    ambient_heat_window_seconds: float = 1800
    ambient_heat_bot_weight: float = 0.35  # bot/resident messages: lower, never zero
    ambient_heat_room_kind_weights: dict[str, float] = field(default_factory=dict)
    # Room context cache ("note on door"): metadata only, labelled as data.
    room_context_stale_seconds: float = 86400
    room_kinds: dict[str, str] = field(default_factory=dict)  # channel_id -> kind label
    # Proactive knock-first: rare, opt-in per room, off by default.
    proactive_enabled: bool = False
    proactive_channel_ids: list[str] = field(default_factory=list)
    proactive_min_interval_seconds: float = 21600  # 6h
    proactive_max_interval_seconds: float = 86400  # 24h
    proactive_silence_backoff_multiplier: float = 1.5
    proactive_channel_interval_seconds: dict[str, list[float]] = field(default_factory=dict)
    # Expecting-reply flags: one-shot, quiet age-out.
    expecting_reply_default_ttl_seconds: float = 86400
    expecting_reply_max_ttl_seconds: float = 604800  # 7d
    max_replies_per_wake: int = 2
    max_reactions_per_wake: int = 3
    reaction_visibility_enabled: bool = False
    reaction_visibility_channel_ids: list[str] = field(default_factory=list)
    name_wake_enabled: bool = False
    name_wake_channel_ids: list[str] = field(default_factory=list)
    name_wake_names: list[str] = field(default_factory=list)
    dm_delay_min_seconds: float = 20
    dm_delay_max_seconds: float = 180
    dm_active_window_seconds: float = 900
    channel_soft_cap_per_hour: int = 20
    dm_soft_cap_per_hour: int = 40
    hard_cap_per_day: int = 300
    goodbye_window_seconds: float = 300
    sleep_min_hours: float = 1
    sleep_max_hours: float = 4
    # Deliberate sleep, chosen by the resident at any time (not only caps).
    deliberate_sleep_min_hours: float = 0.25
    deliberate_sleep_max_hours: float = 12
    presence_status: str = "online"
    presence_text: str = "present, may stay silent"
    gateway_url: str = "wss://gateway.discord.gg/?v=10&encoding=json"
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    state_dir: str = "state"
    # Secrets come from environment only. Never put these in config files.
    discord_bot_token: str = field(default="", repr=False)
    queue_api_key: str = field(default="", repr=False)

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> "GatewayConfig":
        discord = dict(data.get("discord") or {})
        daemon = dict(data.get("daemon") or {})
        merged = {**discord, **daemon}
        # Room-kind labels may also live in a top-level [room_kinds] table.
        if isinstance(data.get("room_kinds"), dict):
            merged["room_kinds"] = {**dict(data["room_kinds"]), **dict(merged.get("room_kinds") or {})}
        known = {name for name in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        values = {key: value for key, value in merged.items() if key in known}
        # Tolerate the existing house config, where application_id is also bot id.
        if not values.get("bot_user_id") and values.get("application_id"):
            values["bot_user_id"] = values["application_id"]
        cfg = cls(**values)
        # Normalize id-keyed tables from TOML (keys/values may be non-str).
        cfg.room_kinds = {str(k): str(v) for k, v in dict(cfg.room_kinds or {}).items()}
        cfg.ambient_heat_room_kind_weights = {
            str(k): float(v) for k, v in dict(cfg.ambient_heat_room_kind_weights or {}).items()}
        cfg.dm_channels = {str(k): str(v) for k, v in dict(cfg.dm_channels or {}).items()}
        cfg.proactive_channel_ids = [str(x) for x in cfg.proactive_channel_ids or []]
        cfg.proactive_channel_interval_seconds = {str(k):[float(x) for x in v] for k,v in dict(cfg.proactive_channel_interval_seconds or {}).items()}
        cfg.reaction_visibility_channel_ids = [str(x) for x in cfg.reaction_visibility_channel_ids or []]
        cfg.name_wake_channel_ids = [str(x) for x in cfg.name_wake_channel_ids or []]
        cfg.name_wake_names = [str(x) for x in cfg.name_wake_names or []]
        cfg.discord_bot_token = os.environ.get("DISCORD_BOT_TOKEN", "")
        cfg.queue_api_key = os.environ.get("DOORWAY_QUEUE_API_KEY") or os.environ.get("MOCHI_QUEUE_API_KEY", "")
        def csv(name):
            return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]
        if os.environ.get("DISCORD_APPLICATION_ID"): cfg.application_id=os.environ["DISCORD_APPLICATION_ID"]; cfg.bot_user_id=cfg.bot_user_id or cfg.application_id
        if os.environ.get("DISCORD_BOT_USER_ID"): cfg.bot_user_id=os.environ["DISCORD_BOT_USER_ID"]
        if os.environ.get("DISCORD_GUILD_ID"): cfg.guild_id=os.environ["DISCORD_GUILD_ID"]
        if csv("DISCORD_CHANNEL_WHITELIST_IDS"): cfg.channel_whitelist_ids=csv("DISCORD_CHANNEL_WHITELIST_IDS")
        if csv("DISCORD_DM_WHITELIST_USER_IDS"): cfg.dm_whitelist_user_ids=csv("DISCORD_DM_WHITELIST_USER_IDS")
        if csv("DISCORD_CAP_EXEMPT_USER_IDS"): cfg.cap_exempt_user_ids=csv("DISCORD_CAP_EXEMPT_USER_IDS")
        if csv("DISCORD_PROACTIVE_CHANNEL_IDS"): cfg.proactive_channel_ids=csv("DISCORD_PROACTIVE_CHANNEL_IDS")
        if csv("DISCORD_REACTION_VISIBILITY_CHANNEL_IDS"): cfg.reaction_visibility_channel_ids=csv("DISCORD_REACTION_VISIBILITY_CHANNEL_IDS")
        if csv("DISCORD_NAME_WAKE_CHANNEL_IDS"): cfg.name_wake_channel_ids=csv("DISCORD_NAME_WAKE_CHANNEL_IDS")
        if csv("DISCORD_NAME_WAKE_NAMES"): cfg.name_wake_names=csv("DISCORD_NAME_WAKE_NAMES")
        for env,name in (("DOORWAY_REACTION_VISIBILITY_ENABLED","reaction_visibility_enabled"),("DOORWAY_NAME_WAKE_ENABLED","name_wake_enabled")):
            if os.environ.get(env): setattr(cfg,name,os.environ[env].strip().lower() in ("1","true","yes","on"))
        if os.environ.get("DOORWAY_PROACTIVE_ENABLED"):
            cfg.proactive_enabled = os.environ["DOORWAY_PROACTIVE_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
        if os.environ.get("DOORWAY_API_HOST"): cfg.api_host=os.environ["DOORWAY_API_HOST"]
        if os.environ.get("DOORWAY_API_PORT"): cfg.api_port=int(os.environ["DOORWAY_API_PORT"])
        if os.environ.get("DOORWAY_STATE_DIR"): cfg.state_dir=os.environ["DOORWAY_STATE_DIR"]
        if os.environ.get("DISCORD_PRESENCE_TEXT"): cfg.presence_text=os.environ["DISCORD_PRESENCE_TEXT"]
        return cfg

    @classmethod
    def load(cls, path: str | Path) -> "GatewayConfig":
        p=Path(path)
        if not p.exists(): return cls.from_mapping({})
        with p.open("rb") as handle:
            return cls.from_mapping(tomllib.load(handle))

    def validate_for_run(self) -> list[str]:
        problems: list[str] = []
        if not self.discord_bot_token:
            problems.append("DISCORD_BOT_TOKEN env is missing")
        if not self.queue_api_key:
            problems.append("DOORWAY_QUEUE_API_KEY env is missing")
        if not self.bot_user_id:
            problems.append("bot_user_id/application_id is missing")
        if not self.channel_whitelist_ids and not self.dm_whitelist_user_ids:
            problems.append("no whitelisted channels or DM users configured")
        if self.proactive_enabled:
            if not self.proactive_channel_ids:
                problems.append("proactive_enabled but no proactive_channel_ids opt-in rooms")
            unknown = [c for c in self.proactive_channel_ids if c not in self.channel_whitelist_ids]
            if unknown:
                problems.append("proactive_channel_ids must also be whitelisted channels")
            if self.proactive_min_interval_seconds <= 0 or \
                    self.proactive_max_interval_seconds < self.proactive_min_interval_seconds:
                problems.append("proactive interval bounds are invalid")
            for channel_id,bounds in self.proactive_channel_interval_seconds.items():
                if channel_id not in self.proactive_channel_ids or len(bounds)!=2 or bounds[0]<=0 or bounds[1]<bounds[0]:
                    problems.append("proactive_channel_interval_seconds bounds are invalid")
        for label, enabled, channels in (("reaction_visibility",self.reaction_visibility_enabled,self.reaction_visibility_channel_ids),("name_wake",self.name_wake_enabled,self.name_wake_channel_ids)):
            if enabled and not channels: problems.append(f"{label}_enabled but no {label}_channel_ids opt-in rooms")
            unknown=[c for c in channels if c not in self.channel_whitelist_ids]
            if unknown: problems.append(f"{label}_channel_ids must also be whitelisted channels")
        if self.ambient_heat_enabled and self.ambient_time_sweep_seconds > 0:
            if self.ambient_heat_floor_seconds <= 0 or \
                    self.ambient_heat_floor_seconds > self.ambient_time_sweep_seconds:
                problems.append("ambient_heat_floor_seconds must be within the sweep ceiling")
            if self.ambient_heat_window_seconds <= 0:
                problems.append("ambient_heat_window_seconds must be positive")
        if self.deliberate_sleep_min_hours <= 0 or \
                self.deliberate_sleep_max_hours < self.deliberate_sleep_min_hours:
            problems.append("deliberate sleep bounds are invalid")
        if self.expecting_reply_default_ttl_seconds <= 0 or \
                self.expecting_reply_max_ttl_seconds < self.expecting_reply_default_ttl_seconds:
            problems.append("expecting-reply TTL bounds are invalid")
        return problems
