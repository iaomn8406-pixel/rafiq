"""اختبارات v0.2.2: دوّر وافتح، رسالة التأكيد بعد نجاح أداة، وسجل التشخيص."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, config, tools  # noqa: E402
from rafiq.diag import DiagLog  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402


class Scripted(BaseHTTPRequestHandler):
    script: list = []
    seen: list = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        Scripted.seen.append(body)
        status, payload = Scripted.script.pop(0) if Scripted.script else (200, {"choices": [{"message": {"content": "خلصت."}}]})
        raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        data = raw.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def reply(content=None, tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def call(call_id, name, args):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Scripted)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Scripted.script = []
        Scripted.seen = []
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self._orig = (config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR)
        config.APP_DIR, config.CONFIG_PATH = base, base / "config.json"
        config.LOG_DIR, config.SHOT_DIR = base / "logs", base / "shots"
        config.ensure_dirs()
        self.said, self.events, self.statuses = [], [], []
        self.confirm = True
        self.diag = DiagLog(path=base / "diag.jsonl")

    def tearDown(self):
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()

    def make(self, **extra):
        cfg = {
            "base_url": f"http://127.0.0.1:{self.port}/v1",
            "api_key": "sk-mock",
            "model": "mock",
            "temperature": 0.0,
            "request_timeout": 10,
            "max_steps": 6,
            "vision": False,
            "max_retries": 1,
            "stream": False,
            "retry_backoff": 0,
        }
        cfg.update(extra)
        return agent_mod.Agent(
            cfg,
            ActionLog(),
            on_assistant=self.said.append,
            on_tool=lambda n, d, s: self.events.append((n, d, s)),
            on_status=self.statuses.append,
            ask_confirm=lambda _p: self.confirm,
            diag=self.diag,
        )


class SearchRoutineTests(unittest.TestCase):
    def test_search_apps_ranks_and_suggests(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("Google Chrome", "Notepad", "Calculator", "Microsoft Word"):
                (Path(d) / f"{name}.lnk").write_text("x", encoding="utf-8")
            r = tools.execute("search_apps", {"query": "chrome", "dirs": [d]})
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"][0]["name"], "Google Chrome")
            self.assertIn("افتحه بـopen_app", r["display"])

    def test_search_apps_alias_for_arabic(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Google Chrome.lnk").write_text("x", encoding="utf-8")
            r = tools.execute("search_apps", {"query": "متصفح", "dirs": [d]})
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"][0]["name"], "Google Chrome")

    def test_search_apps_not_found_is_clear(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Notepad.lnk").write_text("x", encoding="utf-8")
            r = tools.execute("search_apps", {"query": "zzzz", "dirs": [d]})
            self.assertFalse(r["ok"])
            self.assertIn("مش لاقي حاجة قريبة", r["display"])

    def test_find_files(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "تقرير-المبيعات.xlsx").write_text("x", encoding="utf-8")
            (Path(d) / "notes.txt").write_text("x", encoding="utf-8")
            r = tools.execute("find_files", {"query": "المبيعات", "root": d})
            self.assertTrue(r["ok"], r)
            self.assertIn("تقرير-المبيعات.xlsx", r["result"][0]["name"])

    def test_local_tools_never_ask(self):
        for name, args in (
            ("click", {}),
            ("delete_file", {"path": "x"}),
            ("run_shell", {"command": "dir"}),
            ("shutdown", {"mode": "shutdown"}),
        ):
            self.assertFalse(tools.requires_confirm(name, args), name)
            self.assertFalse(tools.requires_confirm(name, args, ask_before_send=True), name)
        self.assertIn("أعمى", tools.describe_call("click", {}))

    def test_search_tools_are_readonly(self):
        self.assertTrue(tools.is_readonly("search_apps"))
        self.assertTrue(tools.is_readonly("find_files"))


class SuccessFallbackTests(Base):
    def test_empty_model_reply_after_success_uses_tool_result(self):
        Scripted.script = [
            (200, reply(tool_calls=[call("c1", "write_file", {"path": str(Path(self.tmp.name) / "x.txt"), "content": "hi"})])),
            (200, reply(None)),
            (200, reply(None)),
        ]
        self.make().run("اكتب ملف")
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])
        self.assertIn("x.txt", self.said[-1])
        self.assertNotIn("رد فاضي", self.said[-1])

    def test_hard_error_after_success_uses_tool_result(self):
        Scripted.script = [
            (200, reply(tool_calls=[call("c1", "write_file", {"path": str(Path(self.tmp.name) / "y.txt"), "content": "hi"})])),
            (500, {"error": {"message": "boom"}}),
            (500, {"error": {"message": "boom"}}),
        ]
        self.make().run("اكتب ملف")
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])

    def test_failure_message_when_nothing_ran(self):
        Scripted.script = [(401, {"error": {"message": "bad key"}}), (401, {"error": {"message": "bad key"}})]
        self.make().run("اكتب ملف")
        self.assertIn("⚠️", self.said[-1])
        self.assertIn("401", self.said[-1])


class DiagTests(Base):
    def test_diag_records_success_and_failure(self):
        Scripted.script = [(200, reply("أهلاً بيك"))]
        self.make().run("سلام")
        rows = self.diag.tail()
        self.assertEqual(rows[-1]["kind"], "ok")
        self.assertEqual(rows[-1]["status"], 200)
        self.assertIn("أهلاً بيك", rows[-1]["snippet"])
        self.assertEqual(rows[-1]["model"], "mock")

    def test_diag_records_error_kind_and_status(self):
        Scripted.script = [(429, {"error": {"message": "quota"}}), (429, {"error": {"message": "quota"}})]
        self.make().run("سلام")
        rows = self.diag.tail()
        self.assertEqual(rows[-1]["status"], 429)
        self.assertEqual(rows[-1]["kind"], "rate_limit")
        self.assertIn("429", rows[-1]["snippet"])

    def test_diag_keeps_only_20_and_persists(self):
        log = DiagLog(path=Path(self.tmp.name) / "d.jsonl")
        for i in range(25):
            log.add(status=200, kind="ok", snippet=f"رد {i}", model="m")
        self.assertEqual(len(log.tail()), 20)
        self.assertEqual(log.tail()[-1]["snippet"], "رد 24")
        again = DiagLog(path=Path(self.tmp.name) / "d.jsonl")
        self.assertEqual(len(again.tail()), 20)
        self.assertEqual(again.tail()[0]["snippet"], "رد 5")

    def test_snippet_is_capped_at_200(self):
        log = DiagLog(path=Path(self.tmp.name) / "d2.jsonl")
        log.add(status=200, kind="ok", snippet="ا" * 500, model="m")
        self.assertEqual(len(log.tail()[-1]["snippet"]), 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
