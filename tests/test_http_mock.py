"""اختبار كامل عبر HTTP حقيقي: مزود OpenAI-compatible مزيّف على localhost."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, config  # noqa: E402
from rafiq.llm import LLMClient, LLMError  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402


class MockProvider(BaseHTTPRequestHandler):
    requests: list = []
    target_file = ""

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        MockProvider.requests.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})

        if self.path.startswith("/bad/"):
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"invalid api key"}}')
            return

        if len(MockProvider.requests) == 1:
            reply = {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_a",
                                    "type": "function",
                                    "function": {
                                        "name": "write_file",
                                        "arguments": json.dumps(
                                            {"path": MockProvider.target_file, "content": "رفيق شغال"}, ensure_ascii=False
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ]
            }
        else:
            reply = {"choices": [{"message": {"role": "assistant", "content": "كتبت الملف يا محمد."}}]}
        raw = json.dumps(reply, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):  # نخرس سيرفر الاختبار
        pass


class HttpRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), MockProvider)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        MockProvider.requests = []
        self.tmp = tempfile.TemporaryDirectory()
        self.target = str(Path(self.tmp.name) / "out.txt")
        MockProvider.target_file = self.target
        self._orig = (config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR)
        base = Path(self.tmp.name)
        config.APP_DIR, config.CONFIG_PATH = base, base / "config.json"
        config.LOG_DIR, config.SHOT_DIR = base / "logs", base / "shots"
        config.ensure_dirs()

    def tearDown(self):
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()

    def cfg(self, prefix="/v1"):
        return {
            "base_url": f"http://127.0.0.1:{self.port}{prefix}",
            "api_key": "sk-mock-123",
            "model": "mock-model",
            "temperature": 0.0,
            "request_timeout": 10,
            "max_steps": 5,
            "vision": False,
        }

    def test_agent_runs_tool_over_real_http(self):
        said, events = [], []
        a = agent_mod.Agent(
            self.cfg(),
            ActionLog(),
            on_assistant=said.append,
            on_tool=lambda n, d, s: events.append((n, s)),
            on_status=lambda _t: None,
            ask_confirm=lambda _p: True,
        )
        a.run("اكتب ملف فيه رفيق شغال")

        self.assertEqual(said[-1], "كتبت الملف يا محمد.")
        self.assertEqual(Path(self.target).read_text(encoding="utf-8"), "رفيق شغال")
        self.assertEqual(len(MockProvider.requests), 2)
        first = MockProvider.requests[0]
        self.assertEqual(first["path"], "/v1/chat/completions")
        self.assertEqual(first["auth"], "Bearer sk-mock-123")
        self.assertEqual(first["body"]["model"], "mock-model")
        self.assertTrue(first["body"]["tools"])
        # النداء التاني لازم يبعت نتيجة الأداة كرسالة tool
        second = MockProvider.requests[1]["body"]["messages"]
        self.assertEqual(second[-1]["role"], "tool")
        self.assertTrue(json.loads(second[-1]["content"])["ok"])
        self.assertIn(("write_file", "ok"), events)

    def test_401_becomes_arabic_error(self):
        with self.assertRaises(LLMError) as ctx:
            LLMClient(self.cfg("/bad/v1")).chat([{"role": "user", "content": "hi"}])
        self.assertIn("401", str(ctx.exception))
        self.assertIn("المفتاح", str(ctx.exception))

    def test_unreachable_provider(self):
        cfg = self.cfg()
        cfg["base_url"] = "http://127.0.0.1:9/v1"
        cfg["request_timeout"] = 3
        with self.assertRaises(LLMError) as ctx:
            LLMClient(cfg).chat([{"role": "user", "content": "hi"}])
        self.assertIn("مش قادر", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
