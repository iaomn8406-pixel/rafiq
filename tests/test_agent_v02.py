"""اختبارات v0.2: إعادة المحاولة، الرد الفاضي، المسار البديل، ترتيب الخطوات، والتقدم."""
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
from rafiq.log import ActionLog  # noqa: E402


class Scripted(BaseHTTPRequestHandler):
    """سيرفر بيرد بالردود الجاهزة بالترتيب، وبيسجل كل طلب."""

    script: list = []      # [(status, body_dict_or_str)]
    seen: list = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        Scripted.seen.append(body)
        status, payload = Scripted.script.pop(0) if Scripted.script else (200, _reply("خلصت."))
        raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        data = raw.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def _reply(content=None, tool_calls=None):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"message": message}]}


def _call(call_id, name, args):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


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
        self.said: list = []
        self.events: list = []
        self.statuses: list = []
        self.confirm = True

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
            "max_steps": 8,
            "stream": False,
            "vision": False,
            "max_retries": 2,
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
            ask_confirm=lambda _p: self.confirm,
        )


class RetryTests(Base):
    def test_retries_after_server_error(self):
        Scripted.script = [
            (500, {"error": {"message": "internal boom"}}),
            (200, _reply("تمام بعد المحاولة التانية.")),
        ]
        self.make().run("قول تمام")
        self.assertEqual(self.said[-1], "تمام بعد المحاولة التانية.")
        self.assertEqual(len(Scripted.seen), 2)

    def test_empty_reply_is_retried_then_reported(self):
        Scripted.script = [
            (200, _reply(None)),
            (200, _reply(None)),
            (200, _reply(None)),
        ]
        self.make(max_retries=2).run("قول تمام")
        self.assertIn("رد فاضي", self.said[-1])
        self.assertGreaterEqual(len(Scripted.seen), 3)

    def test_real_provider_error_reaches_user(self):
        Scripted.script = [(429, {"error": {"message": "quota exceeded for model x"}})] * 3
        self.make(max_retries=2).run("قول تمام")
        self.assertIn("429", self.said[-1])
        self.assertIn("quota exceeded", self.said[-1])


class ToolsFallbackTests(Base):
    def test_switches_to_text_mode_when_tools_unsupported(self):
        # الأول: المزود بيرفض الأدوات. التاني: بيرد ببلوك JSON فيه أداة.
        Scripted.script = [
            (400, {"error": {"message": "This model does not support tools"}}),
            (
                200,
                _reply(
                    "هكتب الملف دلوقتي.\n```json\n"
                    + json.dumps(
                        {
                            "tool": "write_file",
                            "args": {"path": str(Path(self.tmp.name) / "fallback.txt"), "content": "من المسار البديل"},
                        },
                        ensure_ascii=False,
                    )
                    + "\n```"
                ),
            ),
            (200, _reply("الملف اتكتب.")),
        ]
        self.make().run("اكتب ملف")
        target = Path(self.tmp.name) / "fallback.txt"
        self.assertTrue(target.exists(), "الأداة ما اتنفذتش في الوضع البديل")
        self.assertEqual(target.read_text(encoding="utf-8"), "من المسار البديل")
        self.assertEqual(self.said[-1], "الملف اتكتب.")
        # الطلب التاني لازم يكون من غير tools
        self.assertNotIn("tools", Scripted.seen[1])


class OrderingTests(Base):
    def test_all_steps_in_one_batch_run_in_order(self):
        d = Path(self.tmp.name)
        Scripted.script = [
            (
                200,
                _reply(
                    tool_calls=[
                        _call("c1", "write_file", {"path": str(d / "one.txt"), "content": "1"}),
                        _call("c2", "write_file", {"path": str(d / "two.txt"), "content": "2"}),
                        _call("c3", "list_files", {"path": str(d)}),
                    ]
                ),
            ),
            (200, _reply("كتبت الملفين.")),
        ]
        a = self.make()
        a.run("اكتب ملفين")
        self.assertEqual((d / "one.txt").read_text(encoding="utf-8"), "1")
        self.assertEqual((d / "two.txt").read_text(encoding="utf-8"), "2")
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])
        # ترتيب رسايل الأدوات لازم يطابق ترتيب النداءات
        tool_msgs = [m for m in a.messages if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["c1", "c2", "c3"])
        self.assertEqual(a.model_calls, 1)

    def test_progress_indicator_counts_steps(self):
        d = Path(self.tmp.name)
        Scripted.script = [
            (
                200,
                _reply(
                    tool_calls=[
                        _call("c1", "write_file", {"path": str(d / "a.txt"), "content": "a"}),
                        _call("c2", "write_file", {"path": str(d / "b.txt"), "content": "b"}),
                    ]
                ),
            ),
            (200, _reply("خلصت.")),
        ]
        self.make().run("اكتب ملفين")
        progress = [s for s in self.statuses if "خطوة" in s and "من" in s]
        self.assertTrue(any("خطوة 1 من 2" in s for s in progress), progress)
        self.assertTrue(any("خطوة 2 من 2" in s for s in progress), progress)

    def test_readonly_batch_runs_concurrently_and_still_ordered(self):
        Scripted.script = [
            (
                200,
                _reply(
                    tool_calls=[
                        _call("c1", "system_info", {}),
                        _call("c2", "list_files", {"path": self.tmp.name}),
                    ]
                ),
            ),
            (200, _reply("جبت المعلومات.")),
        ]
        a = self.make()
        a.run("إيه حالة الجهاز والملفات")
        tool_msgs = [m for m in a.messages if m["role"] == "tool"]
        self.assertEqual([m["tool_call_id"] for m in tool_msgs], ["c1", "c2"])
        self.assertTrue(all(json.loads(m["content"])["ok"] for m in tool_msgs))


class NudgeTests(Base):
    def test_imperative_request_without_tools_gets_one_nudge(self):
        Scripted.script = [
            (200, _reply("أكيد، هعمل كده.")),
            (200, _reply(tool_calls=[_call("c1", "system_info", {})])),
            (200, _reply("خلصت.")),
        ]
        a = self.make()
        a.run("اعمل تقرير عن الجهاز")
        self.assertIn("system_info", [e[0] for e in self.events])
        self.assertTrue(self.said[-1].startswith("تم:"), self.said[-1])
        self.assertIn("راجع طلبك", Scripted.seen[1]["messages"][-1]["content"])
        self.assertEqual(a.model_calls, 2)

    def test_question_is_not_nudged(self):
        Scripted.script = [(200, _reply("النهاردة الجمعة."))]
        self.make().run("النهاردة إيه؟")
        self.assertEqual(self.said[-1], "النهاردة الجمعة.")
        self.assertEqual(len(Scripted.seen), 1)


class HelperTests(unittest.TestCase):
    def test_looks_imperative(self):
        self.assertTrue(agent_mod.looks_imperative("افتح المتصفح"))
        self.assertTrue(agent_mod.looks_imperative("اكتبلي ملف"))
        self.assertTrue(agent_mod.looks_imperative("open chrome"))
        self.assertFalse(agent_mod.looks_imperative("النهاردة إيه؟"))
        self.assertFalse(agent_mod.looks_imperative("شكرًا"))

    def test_extract_action_variants(self):
        fenced = 'تمام\n```json\n{"tool": "system_info", "args": {}}\n```'
        bare = 'هعمل كده: {"tool": "list_files", "args": {"path": "."}}'
        none = "مفيش أدوات هنا"
        self.assertEqual(agent_mod.extract_action(fenced), ("system_info", {}))
        self.assertEqual(agent_mod.extract_action(bare), ("list_files", {"path": "."}))
        self.assertIsNone(agent_mod.extract_action(none))

    def test_extract_action_ignores_unknown_tool(self):
        self.assertIsNone(agent_mod.extract_action('{"tool": "hack_the_planet", "args": {}}'))

    def test_lenient_json_fixes_unescaped_windows_path(self):
        bs = chr(92)  # مسار ويندوز زي ما الموديل بيكتبه: C:\Users\me\Downloads\note.txt
        raw = '{"tool": "read_file", "args": {"path": "C:' + bs + 'Users' + bs + 'me' + bs + 'Downloads' + bs + 'note.txt"}}'
        expected = "C:" + bs + "Users" + bs + "me" + bs + "Downloads" + bs + "note.txt"
        action = agent_mod.extract_action(raw)
        self.assertIsNotNone(action, "المسار غير المهرب لازم يتصلح")
        self.assertEqual(action[0], "read_file")
        self.assertEqual(action[1]["path"], expected)

    def test_parse_call_fixes_unescaped_paths_too(self):
        bs = chr(92)
        name, args = agent_mod.parse_call(
            {"function": {"name": "read_file", "arguments": '{"path": "C:' + bs + 'Users' + bs + 'me' + bs + 'a.txt"}'}}
        )
        self.assertEqual(name, "read_file")
        self.assertEqual(args, {"path": "C:" + bs + "Users" + bs + "me" + bs + "a.txt"})

    def test_parse_call_handles_bad_json(self):
        name, args = agent_mod.parse_call({"function": {"name": "read_file", "arguments": "{oops"}})
        self.assertEqual(name, "read_file")
        self.assertIsNone(args)

    def test_readonly_flags(self):
        self.assertTrue(tools.is_readonly("system_info"))
        self.assertFalse(tools.is_readonly("delete_file"))
        self.assertFalse(tools.is_readonly("run_shell"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
