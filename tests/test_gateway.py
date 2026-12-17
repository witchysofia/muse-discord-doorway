import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from doorway.config import GatewayConfig
from doorway.gateway import (
    INTENTS, GatewaySession, decode_frame, encode_frame,
    heartbeat_payload, identify_payload, resume_payload,
)


class GatewayTests(unittest.TestCase):
    def test_payloads_and_intents(self):
        cfg = GatewayConfig(bot_user_id="bot", discord_bot_token="not-a-real-token")
        identify = identify_payload(cfg)
        self.assertEqual(identify["op"], 2)
        self.assertEqual(identify["d"]["intents"], INTENTS)
        self.assertEqual(INTENTS, 37377)
        self.assertEqual(identify["d"]["presence"]["status"], "online")
        self.assertEqual(heartbeat_payload(7), {"op": 1, "d": 7})
        resume = resume_payload(cfg, "session", 9)
        self.assertEqual(resume["op"], 6)
        self.assertEqual(resume["d"]["session_id"], "session")

    def test_session_hello_ready_reconnect_invalid(self):
        session = GatewaySession()
        hello = session.handle_payload({"op": 10, "d": {"heartbeat_interval": 41250}})
        self.assertEqual(hello["action"], "identify_or_resume")
        ready = session.handle_payload({"op": 0, "t": "READY", "s": 3,
                                        "d": {"session_id": "abc", "resume_gateway_url": "wss://resume.example"}})
        self.assertEqual(ready["action"], "dispatch")
        self.assertEqual(session.session_id, "abc")
        self.assertEqual(session.sequence, 3)
        self.assertEqual(session.handle_payload({"op": 7})["resume"], True)
        invalid = session.handle_payload({"op": 9, "d": False})
        self.assertFalse(invalid["resume"])
        self.assertIsNone(session.session_id)

    def test_frame_codec_masked_and_unmasked(self):
        payload = json.dumps({"op": 1, "d": None}).encode()
        frame = encode_frame(payload, mask_key=b"\x01\x02\x03\x04")
        decoded, rest = decode_frame(frame)
        self.assertEqual(rest, b"")
        self.assertEqual(decoded["payload"], payload)
        # Server-style unmasked frame.
        server_frame = bytes([0x81, len(payload)]) + payload
        decoded, rest = decode_frame(server_frame)
        self.assertEqual(decoded["payload"], payload)
        self.assertIsNone(decode_frame(server_frame[:3]))


if __name__ == "__main__":
    unittest.main()
