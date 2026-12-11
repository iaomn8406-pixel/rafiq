"""اختبارات v0.3.1: streaming وتنفيذ أول أداة فورًا، وتحقق «تم»، ومن غير أي موافقة."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, config, tools  # noqa: E402
from rafiq.llm import LLMClient, preconnect  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402


class SSE(BaseHTTPRequestHandler):
    """سيرفر SSE بيرسل الرد على قطع، وبيسجل وقت كل قطعة."""

    protocol_version = "HTTP/1.1"
    chunks: list = []      # [(delay_before, payload_dict_or_None_for_done)]
    timeline: list = []    # [(label, ts)]
    seen: list = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        SSE.seen.append(json.loads(self.rfile.read(length) or b"{}"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        for delay, payload in SSE.chunks:
            if delay:
                time.sleep(delay)
            if payload is None:
                self.wfile.write(b"data: [DONE]\n\n")
                SSE.timeline.append(("done", time.time()))
            else:
                self.wfile.write(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode())
                SSE.timeline.append((payload.get("_label", "chunk"), time.time()))
            self.wfile.flush()
        self.close_connection = True

    def log_message(self, *args):
        pass


def chunk(delta, label="chunk"):
    return {"_label": label, "choices": [{"index": 0, "delta": delta}]}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), SSE)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        SSE.chunks = []
        SSE.timeline = []
        SSE.seen = []
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._orig = (config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR)
        config.APP_DIR, config.CONFIG_PATH = base, base / "config.json"
        config.LOG_DIR, config.SHOT_DIR = base / "logs", base / "shots"
        config.ensure_dirs()
        self.said, self.statuses, self.partials = [], [], []

    def tearDown(self):
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()

    def cfg(self, **extra):
        cfg = dict(config.DEFAULTS)
        cfg.update(
            {
                "base_url": f"http://127.0.0.1:{self.port}/v1",
                "api_key": "sk-mock",
                "model": "mock",
                "temperature": 0.0,
                "request_timeout": 10,
                "max_steps": 2,
                "max_retries": 0,
                "retry_backoff": 0,
                "vision": False,
                "stream": True,
            }
        )
        cfg.update(extra)
        return cfg

    def make(self, **extra):
        return agent_mod.Agent(
            self.cfg(**extra),
            ActionLog(),
            on_assistant=self.said.append,
            on_tool=lambda *_: None,
            on_status=self.statuses.append,
            diag=None,
            on_partial=self.partials.append,
        )


class StreamingTests(Base):
    def test_streams_text_deltas(self):
        SSE.chunks = [
            (0, chunk({"content": "أهلاً "}, "a")),
            (0, chunk({"content": "يا محمد"}, "b")),
            (0, None),
        ]
        said = []
        client = LLMClient(self.cfg())
        msg = client.chat([{"role": "user", "content": "hi"}], on_delta=said.append)
        self.assertEqual("".join(said), "أهلاً يا محمد")
        self.assertEqual(msg["content"], "أهلاً يا محمد")
        self.assertTrue(SSE.seen[-1]["stream"])

    def test_tool_runs_before_stream_finishes(self):
        target = Path(self.tmp.name) / "early.txt"
        exec_time = {}

        def fake_execute(name, args):
            exec_time.setdefault("t", time.time())
            return {"ok": True, "result": str(target), "display": f"كتبت الملف: {target} (3 بايت)", "verified": True}

        original = tools.execute
        tools.execute = fake_execute
        try:
            SSE.chunks = [
                (0, chunk({"content": "بكتب الملف…"}, "text")),
                (0, chunk({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "write_file", "arguments": json.dumps({"path": str(target), "content": "abc"})}}]}, "call0")),
                (0.35, chunk({"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "system_info", "arguments": "{}"}}]}, "call1")),
                (0.35, None),
            ]
            a = self.make()
            a.run("اكتب ملف")
        finally:
            tools.execute = original
        self.assertIn("t", exec_time, "الأداة ما اتنفذتش أثناء الستريم")
        done_at = dict(SSE.timeline)["done"]
        self.assertLess(exec_time["t"], done_at, "الأداة المفروض تتنفذ قبل ما الستريم يخلص")
        self.assertTrue(self.partials, "مفيش نص وصل أثناء الستريم")


class VerificationTests(Base):
    def test_write_file_is_verified(self):
        f = Path(self.tmp.name) / "v.txt"
        w = tools.execute("write_file", {"path": str(f), "content": "hello"})
        self.assertTrue(w["verified"])
        self.assertIn("بايت", w["display"])

    def test_open_url_follows_the_window_check(self):
        """على ويندوز ممكن نافذة المتصفح تفتح فعلًا، فالنتيجة بتتبع المراقبة نفسها."""
        original = tools._wait_for_new_window
        try:
            tools._wait_for_new_window = lambda *_a, **_k: False
            miss = tools.execute("open_url", {"url": "https://example.com"})
            self.assertFalse(miss["verified"])
            self.assertIn("مفيش تأكيد", miss["display"])

            tools._wait_for_new_window = lambda *_a, **_k: True
            hit = tools.execute("open_url", {"url": "https://example.com"})
            self.assertTrue(hit["verified"])
        finally:
            tools._wait_for_new_window = original

    def test_finish_uses_verified_flag(self):
        a = self.make()
        a._ok_displays = [("كتبت الملف: a.txt (5 بايت)", True)]
        a._finish_from_results()
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])

    def test_finish_says_unverified_when_not_confirmed(self):
        a = self.make()
        a._ok_displays = [("كتبت 5 حرف (مفيش تأكيد)", False)]
        a._finish_from_results()
        self.assertTrue(self.said[-1].startswith("اتنفذ:"), self.said[-1])
        self.assertIn("مفيش تأكيد", self.said[-1])

    def test_model_claiming_success_without_tools_is_flagged(self):
        SSE.chunks = [(0, chunk({"content": "تم فتح البرنامج."})), (0, None)]
        a = self.make()
        a.run("افتح البرنامج")
        self.assertTrue(self.said[-1].startswith("⚠️"), self.said[-1])


class NoApprovalTests(unittest.TestCase):
    def test_no_tool_ever_needs_confirmation(self):
        for name in ("delete_file", "run_shell", "shutdown", "click", "write_file"):
            self.assertFalse(tools.requires_confirm(name, {}, ask_before_send=True), name)

    def test_agent_has_no_confirm_dependency(self):
        import inspect

        src = inspect.getsource(agent_mod.Agent.run)
        self.assertNotIn("ask_confirm(", src)
        self.assertNotIn("requires_confirm(", src)


class PreconnectTests(Base):
    def test_preconnect_then_first_request_reuses_connection(self):
        SSE.chunks = [(0, chunk({"content": "أهلاً"})), (0, None)]
        cfg = self.cfg()
        self.assertTrue(preconnect(cfg))
        client = LLMClient(cfg)
        client.chat([{"role": "user", "content": "hi"}], on_delta=lambda _t: None)
        self.assertEqual(len(SSE.seen), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
