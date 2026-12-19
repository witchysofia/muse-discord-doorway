import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from doorway.api import serve_api
from doorway.queue import WakeQueue


def request(url, method="GET", payload=None, key=None, header="X-Muse-Queue-Key"):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if key:
        req.add_header(header, key)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


class QueueApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.queue = WakeQueue(Path(self.tmp.name) / "wakes.sqlite3")
        self.acked = []
        self.server = serve_api(self.queue, "test-key", "127.0.0.1", 0,
                                on_ack=lambda payload, decision: self.acked.append((payload, decision)) or {"sent_result": {"soft_cap": False}})
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.queue.close()
        self.tmp.cleanup()

    def test_wake_flag_shape_auth_fetch_ack(self):
        wake_id = self.queue.enqueue({
            "reason": "direct", "channel_id": "test", "is_dm": False,
            "trigger": {"message_id": "1", "content": "secret body"},
            "context": [], "mentionable_author_ids": ["human"],
        }, now=1000)
        status, flag = request(self.base + "/wake")
        self.assertEqual(status, 200)
        self.assertEqual(set(flag), {"wake", "count", "version"})
        self.assertTrue(flag["wake"])
        self.assertNotIn("secret", json.dumps(flag))

        status, denied = request(self.base + "/queue")
        self.assertEqual(status, 401)
        status, denied = request(self.base + "/queue", key="wrong")
        self.assertEqual(status, 401)

        # Legacy lived connector header must keep working after generalization.
        status, fetched = request(self.base + "/queue", key="test-key",
                                  header="X-Mochi-Queue-Key")
        self.assertEqual(status, 200)
        status, fetched = request(self.base + "/queue", key="test-key")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["wakes"][0]["wake_id"], wake_id)

        status, acked = request(self.base + f"/queue/{wake_id}/ack", method="POST",
                                payload={"spoke": True, "sent": 1, "considered": ["1"]}, key="test-key")
        self.assertEqual(status, 200)
        self.assertTrue(acked["ok"])
        self.assertEqual(len(self.acked), 1)
        status, flag = request(self.base + "/wake")
        self.assertFalse(flag["wake"])
        self.assertEqual(flag["count"], 0)

    def test_delayed_dm_not_in_wake_flag_until_available(self):
        self.queue.enqueue({"reason": "dm", "channel_id": "dm", "is_dm": True,
                            "delay_seconds": 60, "trigger": {}, "context": []}, now=1000)
        self.assertFalse(self.queue.wake_flag(now=1030)["wake"])
        self.assertTrue(self.queue.wake_flag(now=1061)["wake"])

    def test_shard_filter_and_volume(self):
        for channel in ("a", "b", "a"):
            self.queue.enqueue({"reason": "direct", "channel_id": channel,
                                "is_dm": False, "trigger": {}, "context": []}, now=1000)
        status, fetched = request(self.base + "/queue?channels=b", key="test-key")
        self.assertEqual(status, 200)
        self.assertEqual([w["channel_id"] for w in fetched["wakes"]], ["b"])
        status, fetched = request(self.base + "/queue?channels=", key="test-key")
        self.assertEqual(fetched["wakes"], [])
        status, vol = request(self.base + "/queue/volume?window=3600", key="test-key")
        self.assertEqual(status, 200)
        # volume uses wall clock, so old synthetic wakes fall outside; shape only here
        self.assertIn("per_channel", vol)
        self.assertEqual(self.queue.volume(3600, now=2000)["per_channel"], {"a": 2, "b": 1})
        status, denied = request(self.base + "/queue/volume")
        self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
