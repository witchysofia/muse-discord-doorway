import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from doorway.config import GatewayConfig
from doorway.filter import Event, HouseFilter, normalize_discord_message


def cfg(**overrides):
    base = dict(
        bot_user_id="bot",
        dm_whitelist_user_ids=["human"],
        channel_whitelist_ids=["test"],
        ambient_min_messages=2,
        ambient_max_messages=2,
        channel_soft_cap_per_hour=2,
        dm_soft_cap_per_hour=2,
        hard_cap_per_day=3,
    )
    base.update(overrides)
    return GatewayConfig(**base)


def event(message_id, author="someone", channel="test", **kw):
    return Event(kind="message_create", message_id=str(message_id), author_id=author,
                 channel_id=channel, content=f"m{message_id}", ts=1000 + int(message_id), **kw)


class FilterTests(unittest.TestCase):
    def test_closed_channel_and_dm_whitelist(self):
        f = HouseFilter(cfg(), rng=random.Random(1))
        self.assertEqual(f.handle_event(event(1, channel="closed"))["reason"], "channel_not_whitelisted")
        self.assertEqual(f.handle_event(event(2, author="stranger", channel="dm", is_dm=True))["reason"],
                         "dm_not_whitelisted")
        wake = f.handle_event(event(3, author="human", channel="dm", is_dm=True))
        self.assertTrue(wake["wake"])
        self.assertEqual(wake["reason"], "dm")
        self.assertGreaterEqual(wake["delay_seconds"], 20)
        self.assertLessEqual(wake["delay_seconds"], 180)
        active = f.handle_event(event(4, author="human", channel="dm", is_dm=True))
        self.assertEqual(active["delay_seconds"], 0)

    def test_direct_resets_ambient_and_ambient_backoff(self):
        f = HouseFilter(cfg(), rng=random.Random(2))
        self.assertFalse(f.handle_event(event(1))["wake"])
        direct = f.handle_event(event(2, mentions_bot=True))
        self.assertEqual(direct["reason"], "direct")
        self.assertEqual(f.room("test").ambient_counter, 0)
        self.assertFalse(f.handle_event(event(3))["wake"])
        ambient = f.handle_event(event(4))
        self.assertEqual(ambient["reason"], "ambient")
        f.record_decision("test", "ambient", spoke=False, reacted=False, considered=["3", "4"])
        self.assertEqual(f.room("test").consecutive_ambient_quiet, 1)
        self.assertEqual(f.room("test").ambient_target, 4)  # 2 + 1*2 backoff
        self.assertIn("4", f.room("test").considered)

    def test_edit_unconsidered_and_self_ignored(self):
        f = HouseFilter(cfg(), rng=random.Random(3))
        f.room("test").considered["9"] = 1
        edited = event(9)
        edited.kind = "message_update"
        self.assertEqual(f.handle_event(edited)["reason"], "edit_unconsidered")
        self.assertNotIn("9", f.room("test").considered)
        self.assertEqual(f.handle_event(event(10, author="bot"))["reason"], "self_message")

    def test_soft_cap_goodbye_sleep_and_hard_cap(self):
        f = HouseFilter(cfg(), rng=random.Random(4))
        first = f.record_sent("test", is_dm=False, count=1, ts=2000)
        self.assertFalse(first["soft_cap"])
        second = f.record_sent("test", is_dm=False, count=1, ts=2001)
        self.assertTrue(second["soft_cap"])
        room = f.room("test")
        self.assertGreater(room.goodbye_until, 2001)
        self.assertGreater(room.sleep_until, room.goodbye_until)
        goodbye = event(20, mentions_bot=True)
        goodbye.ts = room.goodbye_until - 1
        self.assertEqual(f.handle_event(goodbye)["reason"], "goodbye_window")
        third = f.record_sent("test", is_dm=False, count=1, ts=2002)
        self.assertTrue(third["hard_cap"])
        self.assertTrue(f.disabled)

    def test_normalize_discord_payload(self):
        payload = {
            "id": "42", "channel_id": "test", "guild_id": "guild", "content": "hi <@bot>",
            "author": {"id": "human", "username": "human"},
            "mentions": [{"id": "bot"}],
            "referenced_message": {"id": "41", "author": {"id": "bot"}},
        }
        normalized = normalize_discord_message(payload, cfg())
        self.assertTrue(normalized.mentions_bot)
        self.assertTrue(normalized.reply_to_bot)
        self.assertFalse(normalized.is_dm)


    def test_normalize_attachments(self):
        payload = {
            "id": "43", "channel_id": "test", "guild_id": "guild", "content": "what is this?",
            "author": {"id": "sofia", "username": "witchysofia"},
            "attachments": [{
                "id": "99", "filename": "pic.png", "content_type": "image/png",
                "size": 1234, "width": 1600, "height": 1600,
                "url": "https://cdn.discordapp.com/attachments/1/2/pic.png?ex=a&is=b&hm=c",
                "proxy_url": "https://media.discordapp.net/attachments/1/2/pic.png?ex=a&is=b&hm=c",
                "description": "alt text", "flags": 8,
            }],
        }
        normalized = normalize_discord_message(payload, cfg())
        self.assertEqual(len(normalized.attachments), 1)
        att = normalized.attachments[0]
        self.assertEqual(att["content_type"], "image/png")
        self.assertEqual(att["width"], 1600)
        self.assertTrue(att["spoiler"])
        wake = HouseFilter(cfg(), rng=random.Random(5)).handle_event(
            Event(kind="message_create", message_id="43", author_id="sofia", channel_id="test",
                  content="what is this?", mentions_mochi=True, attachments=normalized.attachments)
            if "mentions_mochi" in Event.__dataclass_fields__ else
            Event(kind="message_create", message_id="43", author_id="sofia", channel_id="test",
                  content="what is this?", mentions_bot=True, attachments=normalized.attachments))
        self.assertEqual(wake["trigger"]["attachments"][0]["filename"], "pic.png")
        self.assertEqual(wake["context"][-1]["attachments"][0]["filename"], "pic.png")

if __name__ == "__main__":
    unittest.main()

class TimeSweepTests(unittest.TestCase):
    def test_time_sweep_only_with_unseen_after_interval(self):
        f = HouseFilter(cfg(ambient_time_sweep_seconds=3600), rng=random.Random(7))
        f.room("test").last_wake_ts = 1000
        f.handle_event(event(1))
        self.assertEqual(f.sweep_due_wakes(now=2000), [])
        due = f.sweep_due_wakes(now=4601)
        self.assertEqual(due[0]["reason"], "ambient_time_sweep")
        self.assertEqual(f.sweep_due_wakes(now=9000), [])
