"""اختبارات v0.4: فهم الجملة، البحث قبل الدوس، تأكيد النتيجة، حارس التكرار، وسجل القدرات."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import agent as agent_mod, capabilities, config, tools, verify  # noqa: E402
from rafiq import arabic as arabic_mod  # noqa: E402
from rafiq.arabic import base_is_rtl, reshape, shape, visual  # noqa: E402
from rafiq.log import ActionLog  # noqa: E402
from rafiq.repeat import RepeatGuard  # noqa: E402
from rafiq.request import OPEN, PLAY, READ, SEARCH, TYPE, URL, looks_like_question, parse  # noqa: E402

from test_agent_v02 import Scripted, _call, _reply  # noqa: E402


class RequestParserTests(unittest.TestCase):
    def test_mixed_sentence_understood_as_one_unit(self):
        p = parse("افتح كروم ودور على ملف التقرير")
        self.assertEqual(p.app, "كروم")
        self.assertEqual(p.action, SEARCH)
        self.assertIn("تقرير", p.item)
        self.assertFalse(p.needs_question())
        self.assertIn("كروم", p.understood_ar)

    def test_unclear_part_asks_one_question(self):
        p = parse("افتح اكسل ونضف الملفات القديمة")
        self.assertEqual(p.app, "اكسل")
        self.assertTrue(p.needs_question())
        q = p.question()
        self.assertIn("فهمت إنك عايز", q)
        self.assertIn("مش واضح", q)
        self.assertEqual(q.count("؟"), 1, "سؤال واحد بس")

    def test_plain_command_is_not_questioned(self):
        for text in ("افتح المفكرة", "اقرا الشاشة وقولي إيه اللي مفتوح", "اقفل الكمبيوتر بعد نص ساعة"):
            with self.subTest(text=text):
                self.assertFalse(parse(text).needs_question(), parse(text).unclear)

    def test_real_question_is_not_questioned(self):
        for text in ("النهاردة إيه؟", "إيه حالة الجهاز؟", "what time is it"):
            with self.subTest(text=text):
                self.assertTrue(looks_like_question(text))
                self.assertFalse(parse(text).needs_question())

    def test_no_action_means_no_question(self):
        p = parse("اعمل تقرير عن الجهاز")
        self.assertEqual(p.action, "")
        self.assertFalse(p.needs_question())

    def test_item_from_colon_and_url(self):
        typed = parse("اكتب في النافذة النشطة: تجربة رفيق")
        self.assertEqual(typed.action, TYPE)
        self.assertEqual(typed.item, "تجربة رفيق")
        link = parse("شغل لينك https://example.com/page")
        self.assertEqual(link.action, URL)
        self.assertEqual(link.item, "https://example.com/page")

    def test_play_with_item_and_arabic_article(self):
        p = parse("شغل after party على سبوتيفاي")
        self.assertEqual(p.action, PLAY)
        self.assertEqual(p.item, "after party")
        self.assertEqual(p.app, "سبوتيفاي")
        settings = parse("روح للإعدادات")
        self.assertEqual(settings.app, "الإعدادات", "«للإعدادات» لازم تتقري «إعدادات»")

    def test_understood_sentence_mentions_item(self):
        from rafiq.request import norm

        p = parse("افتح يوتيوب ودور على أغاني عربية")
        self.assertEqual(p.app, "يوتيوب")
        self.assertIn(norm("أغاني"), norm(p.understood_ar))


class ArabicLineDirectionTests(unittest.TestCase):
    """السطر اللي بيبدأ برمز أو رقم لازم يتقلب كله، مش كلمة كلمة."""

    def test_bullet_line_keeps_word_order(self):
        plain = visual(reshape("مش متجربة — دوس افحص الان"))
        dotted = visual(reshape("● مش متجربة — دوس افحص الان"))
        self.assertTrue(dotted.rstrip().endswith("●"), "النقطة لازم تروح آخر السطر (يمين)")
        self.assertIn(plain.rstrip(), dotted, "نفس ترتيب الكلمات زي السطر من غير النقطة")

    def test_number_led_line_is_rtl(self):
        self.assertTrue(base_is_rtl("1. افتح برنامج واكتب فيه"))
        self.assertFalse(base_is_rtl("Open Chrome now"))
        self.assertTrue(base_is_rtl("نجحت 3 · فشلت 0"))

    def test_pure_arabic_and_latin_unchanged(self):
        self.assertEqual(visual(reshape("معلومات الجهاز")), "ﺯﺎﻬﺠﻟﺍ ﺕﺎﻣﻮﻠﻌﻣ")
        self.assertEqual(visual("Open Chrome"), "Open Chrome")


class DisplayMatchesOriginalTests(unittest.TestCase):
    """النص اللي بيتعرض لازم يقرا زي النص الأصلي بالحرف — مش بس إنه موجود."""

    SAMPLES = ("فحص القدرات", "التأكيد: قراءة الوقت والبطارية", "معلومات الجهاز")

    def tearDown(self):
        arabic_mod.set_widget_reorders(False)

    def test_display_is_joined_letters_in_logical_order(self):
        for text in self.SAMPLES:
            with self.subTest(text=text):
                self.assertEqual(shape(text), reshape(text), "إحنا بنشكّل بس؛ الترتيب لويندوز")

    def test_letters_of_displayed_text_match_the_original(self):
        """الحروف نفسها بنفس الترتيب المنطقي — مش بس النص موجود."""
        for text in self.SAMPLES:
            with self.subTest(text=text):
                import unicodedata

                def letters(value):
                    return [c for c in unicodedata.normalize("NFKC", value)
                            if "\u0600" <= c <= "\u06ff" or c.isalpha()]

                self.assertEqual(letters(shape(text)), letters(text))

    def test_display_is_idempotent(self):
        for text in self.SAMPLES:
            with self.subTest(text=text):
                once = shape(text)
                self.assertEqual(shape(once), once, "لو النص عدى على الدالة مرتين ميتغيرش")

    def test_capability_line_and_scenario_label(self):
        """سطر قدرة كامل (أقواس ونقطتين) وليبل سيناريو (رقم ونقطة) — الحروف زي الأصل."""
        cap_line = "التأكيد: قراءة الوقت والبطارية والمساحة (قراءة مباشرة)"
        scenario = "١. افتح برنامج واكتب فيه"
        status = "● مش متجربة — دوس «افحص الآن»"
        for text in (cap_line, scenario, status):
            with self.subTest(text=text):
                shown = shape(text)
                self.assertEqual(shown, reshape(text))
                self.assertNotIn("\ufe70", shown, "مفيش أي ترتيب بصري زيادة")


class RepeatGuardTests(unittest.TestCase):
    def test_same_failing_step_blocked_after_two_tries(self):
        guard = RepeatGuard(2)
        sig = RepeatGuard.sig("open_app", {"name": "x"})
        self.assertFalse(guard.blocked(sig))
        self.assertFalse(guard.fail(sig))
        self.assertTrue(guard.fail(sig))
        self.assertTrue(guard.blocked(sig))

    def test_success_clears_the_counter(self):
        guard = RepeatGuard(2)
        sig = RepeatGuard.sig("click", {"x": 10, "y": 20})
        guard.fail(sig)
        guard.ok(sig)
        self.assertFalse(guard.blocked(sig))
        self.assertEqual(guard.fails_of(sig), 0)

    def test_signature_ignores_key_order_and_diacritics(self):
        a = RepeatGuard.sig("open_app", {"name": "الآلة", "x": 1})
        b = RepeatGuard.sig("open_app", {"x": 1, "name": "الالة"})
        self.assertEqual(a, b)

    def test_reset_clears_everything(self):
        guard = RepeatGuard(1)
        sig = RepeatGuard.sig("wait", {"seconds": 1})
        guard.fail(sig)
        self.assertTrue(guard.blocked(sig))
        guard.reset()
        self.assertFalse(guard.blocked(sig))


class SearchBeforeClickTests(unittest.TestCase):
    def test_click_without_target_is_refused(self):
        res = tools.execute("click", {})
        self.assertFalse(res["ok"])
        self.assertIn("ممنوع كليك من غير هدف واضح", res["display"])

    def test_click_with_coordinates_is_allowed_by_the_guard(self):
        """بهدف واضح الكليك بيعدي (بماوس وهمي، من غير شاشة حقيقية)."""

        class FakeGui:
            FAILSAFE = True
            PAUSE = 0.0

            def __init__(self):
                self.moved = []
                self.clicked = []

            def moveTo(self, x, y, duration=0.0):
                self.moved.append((x, y))

            def click(self, button="left", clicks=1, interval=0.0):
                self.clicked.append((button, clicks))

        fake = FakeGui()
        original_gui, original_sig = tools._pyautogui, tools.verify.screen_signature
        tools._pyautogui = lambda: fake
        tools.verify.screen_signature = lambda: None
        try:
            res = tools.execute("click", {"x": 5, "y": 7, "double": True})
        finally:
            tools._pyautogui, tools.verify.screen_signature = original_gui, original_sig
        self.assertTrue(res["ok"], res["display"])
        self.assertEqual(fake.moved, [(5, 7)])
        self.assertEqual(fake.clicked, [("left", 2)])
        self.assertFalse(res["verified"], "من غير بصمة شاشة مفيش تأكيد")

    def test_arabic_synonyms_score_high(self):
        self.assertGreaterEqual(tools._score("المفكرة", "Notepad"), 70)
        self.assertGreaterEqual(tools._score("الالة الحاسبة", "Calculator"), 70)
        self.assertGreaterEqual(tools._score("كروم", "Google Chrome"), 70)

    def test_not_found_message_offers_nearest(self):
        d = tempfile.TemporaryDirectory()
        root = Path(d.name)
        (root / "تقرير-يناير.txt").write_text("x", encoding="utf-8")
        res = tools.execute("find_files", {"query": "zzz-not-here", "root": str(root)})
        self.assertFalse(res["ok"])
        self.assertIn("مش لاقي حاجة قريبة", res["display"])
        self.assertIn("أقرب اللي موجود", res["display"])
        d.cleanup()

    def test_nearest_prefers_similar_names(self):
        names = ["chrome", "notepad", "calculator"]
        self.assertEqual(tools.nearest("notepd", names)[0], "notepad")


class VerifyTests(unittest.TestCase):
    def test_signature_changes_with_windows(self):
        before = verify.signature(["Notepad"], "Notepad")
        after = verify.signature(["Notepad", "Untitled - Paint"], "Untitled - Paint")
        self.assertTrue(verify.changed(before, after))
        self.assertFalse(verify.changed(before, before))
        self.assertFalse(verify.changed(None, after), "مفيش بصمة = مش متأكدين")

    def test_window_matching(self):
        self.assertTrue(verify.matches("notepad", "Untitled - Notepad"))
        self.assertTrue(verify.matches("المفكرة", "مفكرة"))
        self.assertFalse(verify.matches("chrome", "Notepad"))
        windows = [(1, "Calculator"), (2, "Untitled - Notepad")]
        self.assertEqual(verify.best_window("notepad", windows), (2, "Untitled - Notepad"))

    def test_text_contains_ignores_shape_and_spaces(self):
        self.assertTrue(verify.text_contains("  رفيق  تجربة ", "تجربة"))
        self.assertFalse(verify.text_contains("حاجة تانية", "تجربة"))


class CapabilityRegistryTests(unittest.TestCase):
    def test_every_tool_has_a_capability(self):
        missing = [name for name in tools.IMPL if not capabilities.cap_id_for_tool(name)]
        self.assertEqual(missing, [], "كل أداة لازم تكون مربوطة بقدرة في الشاشة")

    def test_capability_ids_are_unique(self):
        ids = [c.id for c in capabilities.all_caps()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_self_checkable_capabilities_exist(self):
        self.assertGreaterEqual(len(capabilities.self_checkable()), 8)

    def test_store_round_trip(self):
        d = tempfile.TemporaryDirectory()
        store = capabilities.CapabilityStore(Path(d.name) / "caps.json")
        store.put("click", True, 42, "")
        entry = store.get("click")
        self.assertTrue(entry["ok"])
        self.assertEqual(entry["ms"], 42)
        self.assertEqual(capabilities.CapabilityStore.status_ar(entry), "نجحت")
        self.assertIn("42ms", capabilities.CapabilityStore.line_ar(entry, capabilities.DEVICE))
        store.put("click", False, 7, "الشاشة متغيرتش")
        self.assertEqual(capabilities.CapabilityStore.status_ar(store.get("click")), "فشلت")
        store.clear()
        self.assertEqual(capabilities.CapabilityStore.status_ar(store.get("click")), "مش متجربة")
        d.cleanup()

    def test_self_check_runs_without_crashing(self):
        d = tempfile.TemporaryDirectory()
        store = capabilities.CapabilityStore(Path(d.name) / "caps.json")
        cfg = dict(config.DEFAULTS)
        cfg["api_key"] = ""
        ok, failed = capabilities.run_self_check(
            cfg, store, only=("paste", "system_info", "app_index", "model")
        )
        self.assertGreater(ok + failed, 3)
        self.assertFalse(store.get("model")["ok"], "من غير مفتاح API لازم الفحص يقول فشل")
        self.assertTrue(store.get("paste")["ok"], "اللصق شغال من غير شاشة")
        d.cleanup()


class AgentUnderstandingTests(unittest.TestCase):
    """الوكيل بيسأل سؤال واحد بدل ما ينفذ نص الطلب."""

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

    def tearDown(self):
        config.APP_DIR, config.CONFIG_PATH, config.LOG_DIR, config.SHOT_DIR = self._orig
        self.tmp.cleanup()

    def cfg(self, **extra):
        cfg = dict(config.DEFAULTS)
        cfg.update(
            {
                "base_url": f"http://127.0.0.1:{self.port}/v1",
                "api_key": "sk-test",
                "model": "test-model",
                "stream": False,
                "max_steps": 2,
            }
        )
        cfg.update(extra)
        return cfg

    def make(self, **extra):
        return agent_mod.Agent(
            self.cfg(**extra),
            ActionLog(),
            on_assistant=self.said.append,
            on_tool=lambda n, d, s: self.events.append((n, d, s)),
            on_status=lambda _t: None,
        )

    def test_unclear_request_asks_one_question_without_model_call(self):
        a = self.make()
        a.run("افتح اكسل ونضف الملفات القديمة")
        self.assertEqual(a.model_calls, 0, "مفيش نداء للموديل قبل ما نفهم الطلب")
        self.assertEqual(len(self.said), 1)
        self.assertIn("فهمت إنك عايز", self.said[0])
        self.assertEqual(self.said[0].count("؟"), 1)
        self.assertEqual(Scripted.seen, [])

    def test_clear_request_still_executes(self):
        Scripted.script = [
            (200, _reply(tool_calls=[_call("c1", "system_info", {})])),
            (200, _reply("تمام.")),
        ]
        a = self.make()
        a.run("افتح المفكرة")
        self.assertEqual(a.model_calls, 1)
        self.assertIn("system_info", [e[0] for e in self.events])

    def test_parse_request_can_be_switched_off(self):
        Scripted.script = [
            (200, _reply(tool_calls=[_call("c1", "system_info", {})])),
            (200, _reply("تمام.")),
        ]
        a = self.make(parse_request=False)
        a.run("افتح اكسل ونضف الملفات القديمة")
        self.assertEqual(a.model_calls, 1)

    def test_repeated_failing_step_is_not_run_twice(self):
        bad = {"path": str(Path(self.tmp.name) / "nope" / "x" / "y" / "z" / "file.txt")}
        Scripted.script = [
            (200, _reply(tool_calls=[_call("c1", "read_file", bad)])),
            (200, _reply(tool_calls=[_call("c2", "read_file", bad)])),
            (200, _reply(tool_calls=[_call("c3", "read_file", bad)])),
            (200, _reply("خلصت.")),
        ]
        a = self.make(max_steps=4)
        a.run("اقرا الملف ده")
        self.assertIn("مش هكررها", json.dumps([e[1] for e in self.events], ensure_ascii=False))

    def test_unverified_result_says_not_sure(self):
        a = self.make(max_steps=1)
        a._ok_displays = [("فتحت X", True), ("بعتت حروف", False)]
        a._finish_from_results()
        text = self.said[-1]
        self.assertTrue(text.startswith("تم:"))
        self.assertIn("مش متأكد", text)


if __name__ == "__main__":
    unittest.main()
