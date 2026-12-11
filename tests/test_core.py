"""اختبارات الجزء اللي ينفع يتختبر من غير واجهة: الإعدادات، الأدوات، وحلقة الوكيل."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, config, tools, voice  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402


class TempHome(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = (config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR)
        base = Path(self.tmp.name)
        config.APP_DIR = base
        config.CONFIG_PATH = base / "config.json"
        config.LOG_DIR = base / "logs"
        config.SHOT_DIR = base / "screenshots"
        config.ensure_dirs()

    def tearDown(self) -> None:
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()


class ConfigTests(TempHome):
    def test_defaults_then_roundtrip(self) -> None:
        cfg = config.load()
        self.assertEqual(cfg["base_url"], config.DEFAULTS["base_url"])
        self.assertFalse(config.is_configured(cfg))
        cfg["api_key"] = "sk-test-1234567890"
        cfg["model"] = "gpt-4o-mini"
        cfg["voice_engine"] = "api"
        config.save(cfg)
        again = config.load()
        self.assertTrue(config.is_configured(again))
        self.assertEqual(again["voice_engine"], "api")
        self.assertEqual(config.masked_key(again["api_key"]), "sk-t…7890")

    def test_broken_file_falls_back(self) -> None:
        config.CONFIG_PATH.write_text("{not json", encoding="utf-8")
        cfg = config.load()
        self.assertEqual(cfg["model"], config.DEFAULTS["model"])


class ToolTests(unittest.TestCase):
    def test_file_tools(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sub" / "note.txt"
            r = tools.execute("write_file", {"path": str(f), "content": "سطر أول\n"})
            self.assertTrue(r["ok"], r)
            r = tools.execute("write_file", {"path": str(f), "content": "سطر تاني\n", "append": True})
            self.assertTrue(r["ok"], r)
            r = tools.execute("read_file", {"path": str(f)})
            self.assertIn("سطر تاني", r["result"])
            r = tools.execute("list_files", {"path": d})
            self.assertTrue(any("sub" in row for row in r["result"]))
            moved = Path(d) / "moved.txt"
            self.assertTrue(tools.execute("move_file", {"src": str(f), "dst": str(moved)})["ok"])
            self.assertTrue(tools.execute("delete_file", {"path": str(moved)})["ok"])
            self.assertFalse(moved.exists())

    def test_missing_file_is_arabic_error(self) -> None:
        r = tools.execute("read_file", {"path": "/definitely/not/here.txt"})
        self.assertFalse(r["ok"])
        self.assertIn("مش موجود", r["display"])

    def test_shell_and_system_info(self) -> None:
        r = tools.execute("run_shell", {"command": "echo rafiq"})
        self.assertTrue(r["ok"], r)
        self.assertIn("rafiq", r["result"]["stdout"])
        info = tools.execute("system_info", {})["result"]
        self.assertIn("time", info)

    def test_unknown_tool_and_bad_args(self) -> None:
        self.assertFalse(tools.execute("nope", {})["ok"])
        self.assertFalse(tools.execute("read_file", {"wrong": 1})["ok"])

    def test_dangerous_flags(self) -> None:
        for name in ("delete_file", "run_shell", "shutdown"):
            self.assertTrue(tools.needs_confirm(name), name)
        for name in ("open_url", "read_file", "screenshot", "type_text"):
            self.assertFalse(tools.needs_confirm(name), name)
        self.assertIn("حذف", tools.describe_call("delete_file", {"path": "C:/x"}))

    def test_every_spec_has_implementation(self) -> None:
        names = {s["function"]["name"] for s in tools.SPECS}
        self.assertEqual(names, set(tools.IMPL))


class FakeLLM:
    """موديل مزيّف بيرجع ردود جاهزة بالترتيب."""

    script: list = []
    calls: list = []

    def __init__(self, cfg, diag=None):
        self.cfg = cfg
        self.diag = diag

    def chat(self, messages, tools_spec=None, **kwargs):
        FakeLLM.calls.append(list(messages))
        if not FakeLLM.script:
            return {"role": "assistant", "content": "خلصت."}
        return FakeLLM.script.pop(0)


class AgentTests(TempHome):
    def setUp(self) -> None:
        super().setUp()
        self._orig_client = agent_mod.LLMClient
        agent_mod.LLMClient = FakeLLM
        FakeLLM.script = []
        FakeLLM.calls = []
        self.cfg = config.load()
        self.cfg["api_key"] = "sk-test"
        self.cfg["stream"] = False
        self.assistant: list = []
        self.tool_events: list = []

    def tearDown(self) -> None:
        agent_mod.LLMClient = self._orig_client
        super().tearDown()

    def make(self, confirm=True):
        return agent_mod.Agent(
            self.cfg,
            ActionLog(),
            on_assistant=self.assistant.append,
            on_tool=lambda n, d, s: self.tool_events.append((n, d, s)),
            on_status=lambda _t: None,
            ask_confirm=lambda _p: confirm,
        )

    def test_tool_then_answer(self) -> None:
        FakeLLM.script = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "system_info", "arguments": "{}"},
                    }
                ],
            },
            {"role": "assistant", "content": "جهازك تمام."},
        ]
        a = self.make()
        a.run("إيه حالة الجهاز؟")
        self.assertTrue(self.assistant[-1].startswith("تم:"), self.assistant[-1])
        self.assertEqual(a.model_calls, 1)
        self.assertIn("system_info", [e[0] for e in self.tool_events])
        last = a.messages[-1]
        self.assertEqual(last["role"], "tool")
        self.assertTrue(json.loads(last["content"])["ok"])

    def test_dangerous_tool_runs_without_asking(self) -> None:
        target = Path(tempfile.mkdtemp()) / "gone.txt"
        target.write_text("x", encoding="utf-8")
        FakeLLM.script = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "delete_file", "arguments": json.dumps({"path": str(target)})},
                    }
                ],
            },
        ]
        asked = []
        a = agent_mod.Agent(
            self.cfg,
            ActionLog(),
            on_assistant=self.assistant.append,
            on_tool=lambda n, d, s: self.tool_events.append((n, d, s)),
            on_status=lambda _t: None,
            ask_confirm=lambda p: asked.append(p) or False,
        )
        a.run("امسح الملف")
        self.assertEqual(asked, [], "مفيش أي تأكيد المفروض")
        self.assertFalse(target.exists(), "الملف المفروض اتمسح")
        self.assertEqual(a.log.items()[0]["status"], "ok")

    def test_old_denied_flow_removed(self) -> None:
        FakeLLM.script = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "delete_file", "arguments": '{"path": "/tmp/x"}'},
                    }
                ],
            },
            {"role": "assistant", "content": "ممسحتش حاجة."},
        ]
        # السلوك القديم (رفض المستخدم) بقى مش موجود في v0.3
        self.assertFalse(hasattr(agent_mod.Agent, "confirm_dangerous"))

    def test_bad_json_arguments_do_not_crash(self) -> None:
        FakeLLM.script = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "call_3", "type": "function", "function": {"name": "read_file", "arguments": "{oops"}}
                ],
            },
            {"role": "assistant", "content": "المعطيات كانت غلط."},
        ]
        self.make().run("اقرأ الملف")
        self.assertEqual(self.assistant[-1], "المعطيات كانت غلط.")

    def test_stop_during_run_halts_tool_execution(self) -> None:
        a = self.make()
        FakeLLM.script = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "system_info", "arguments": "{}"}}
                ],
            },
            {"role": "assistant", "content": "مكملتش."},
        ]
        original = FakeLLM.chat

        def chat_and_stop(self_, messages, tools_spec=None, **kwargs):
            out = original(self_, messages, tools_spec)
            a.stop()  # المستخدم دوس إيقاف بعد رد الموديل
            return out

        FakeLLM.chat = chat_and_stop
        try:
            a.run("اعمل حاجة")
        finally:
            FakeLLM.chat = original
        self.assertEqual(len(FakeLLM.calls), 1)  # مفيش نداء تاني للموديل
        self.assertEqual(self.tool_events[-1][2], "stopped")
        self.assertIn("اتوقف", self.tool_events[-1][1])


class VoiceTests(unittest.TestCase):
    def test_arabic_detection(self) -> None:
        self.assertTrue(voice.has_arabic("أهلاً يا محمد"))
        self.assertFalse(voice.has_arabic("hello 123"))

    def test_voice_list_is_a_list(self) -> None:
        self.assertIsInstance(voice.list_windows_voices(), list)

    def test_off_engine_does_not_speak(self) -> None:
        v = voice.Voice({"voice_engine": "off"})
        self.assertEqual(v.say("مرحبا"), "الصوت مقفول من الإعدادات.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
