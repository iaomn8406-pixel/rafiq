"""اختبارات v0.3: لفة موديل واحدة، من غير تأكيد، keep-alive، وكاش قايمة البرامج."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, config, tools  # noqa: E402
from rafiq.llm import LLMClient  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402


def reply(content=None, tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


class Fast(BaseHTTPRequestHandler):
    """HTTP/1.1 عشان الاتصال يفضل مفتوح (keep-alive)."""

    protocol_version = "HTTP/1.1"
    script: list = []
    connections: set = set()
    seen: list = []

    def do_POST(self):  # noqa: N802
        Fast.connections.add(self.client_address[1])
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        Fast.seen.append(body)
        status, payload = Fast.script.pop(0) if Fast.script else (200, reply("خلصت."))
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Fast)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Fast.script = []
        Fast.seen = []
        Fast.connections = set()
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._orig = (config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR)
        config.APP_DIR, config.CONFIG_PATH = base, base / "config.json"
        config.LOG_DIR, config.SHOT_DIR = base / "logs", base / "shots"
        config.ensure_dirs()
        self.said, self.events, self.statuses = [], [], []
        self.asked = []

    def tearDown(self):
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()

    def cfg(self, **extra):
        cfg = {
            "base_url": f"http://127.0.0.1:{self.port}/v1",
            "api_key": "sk-mock",
            "model": "mock",
            "temperature": 0.0,
            "request_timeout": 10,
            "max_steps": 2,
            "max_tokens": 512,
            "vision": False,
            "max_retries": 0,
            "stream": False,
            "retry_backoff": 0,
        }
        cfg.update(extra)
        return cfg

    def make(self, **extra):
        return agent_mod.Agent(
            self.cfg(**extra),
            ActionLog(),
            on_assistant=self.said.append,
            on_tool=lambda n, d, s: self.events.append((n, d, s)),
            on_status=self.statuses.append,
            ask_confirm=lambda p: self.asked.append(p) or True,
        )


class SingleLoopTests(Base):
    def test_three_steps_in_one_model_turn(self):
        d = Path(self.tmp.name)
        Fast.script = [
            (
                200,
                reply(
                    tool_calls=[
                        call("c1", "write_file", {"path": str(d / "1.txt"), "content": "1"}),
                        call("c2", "write_file", {"path": str(d / "2.txt"), "content": "2"}),
                        call("c3", "system_info", {}),
                    ]
                ),
            ),
        ]
        a = self.make()
        a.run("اعمل تلات خطوات")
        self.assertEqual(a.model_calls, 1, "المفروض لفة موديل واحدة")
        self.assertEqual(len(Fast.seen), 1)
        self.assertTrue((d / "1.txt").exists() and (d / "2.txt").exists())
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])
        self.assertEqual(self.asked, [], "مفيش تأكيد محلي")

    def test_second_turn_only_when_something_failed(self):
        Fast.script = [
            (200, reply(tool_calls=[call("c1", "read_file", {"path": str(Path(self.tmp.name) / "nope.txt")})])),
            (200, reply(tool_calls=[call("c2", "system_info", {})])),
        ]
        a = self.make()
        a.run("اقرأ الملف")
        self.assertEqual(a.model_calls, 2, "الفشل بيفتح لفة تانية للإصلاح")
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])

    def test_status_says_working_immediately(self):
        Fast.script = [(200, reply(tool_calls=[call("c1", "system_info", {})]))]
        a = self.make()
        a.run("إيه حالة الجهاز")
        self.assertEqual(self.statuses[0], "بشتغل…")

    def test_defaults_are_fast_and_silent(self):
        cfg = config.DEFAULTS
        self.assertEqual(cfg["max_steps"], 2)
        self.assertFalse(cfg["confirm_dangerous"])
        self.assertFalse(cfg["ask_before_send"])
        self.assertLessEqual(cfg["max_tokens"], 1024)


class KeepAliveTests(Base):
    def test_connection_is_reused_between_requests(self):
        Fast.script = [(200, reply("أول"))]
        client = LLMClient(self.cfg())
        client.chat([{"role": "user", "content": "hi"}])
        Fast.script = [(200, reply("تاني"))]
        client.chat([{"role": "user", "content": "hi again"}])
        self.assertEqual(len(Fast.connections), 1, f"اتصالات: {Fast.connections}")

    def test_max_tokens_and_cached_tools_payload(self):
        Fast.script = [(200, reply("تمام"))]
        client = LLMClient(self.cfg())
        client.chat([{"role": "user", "content": "hi"}], tools=tools.SPECS)
        body = Fast.seen[-1]
        self.assertEqual(body["max_tokens"], 512)
        self.assertEqual(len(body["tools"]), len(tools.SPECS))
        self.assertEqual(body["tool_choice"], "auto")


class AppIndexCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for name in ("Google Chrome.lnk", "Notepad.lnk", "Calculator.lnk"):
            (self.dir / name).write_text("x", encoding="utf-8")
        tools._APP_INDEX = None

    def tearDown(self):
        tools._APP_INDEX = None
        self.tmp.cleanup()

    def test_index_built_once_then_reused(self):
        orig = tools._start_menu_dirs
        calls = {"n": 0}

        def fake_dirs():
            calls["n"] += 1
            return [self.dir]

        tools._start_menu_dirs = fake_dirs
        try:
            first = tools.execute("search_apps", {"query": "chrome"})
            self.assertTrue(first["ok"], first)
            # نخفي المجلد: لو الكاش شغال، البحث التاني هيلاقي برضه
            (self.dir / "Google Chrome.lnk").unlink()
            second = tools.execute("search_apps", {"query": "chrome"})
            self.assertTrue(second["ok"], second)
            self.assertEqual(second["result"][0]["name"], "Google Chrome")
            self.assertEqual(calls["n"], 1, "قايمة البرامج المفروض تتقرأ مرة واحدة")
        finally:
            tools._start_menu_dirs = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
