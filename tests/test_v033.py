"""اختبارات v0.3.3: تشكيل العربي والترتيب البصري، واللصق في خانات الإدخال."""
import unittest

from rafiq.arabic import LIGATURES, FORMS, reshape, shape, visual, visual_line
from rafiq.clipboard import attach_paste, paste_into, sanitize_value


class FakeEntry:
    """بديل بسيط لخانة tkinter بدون شاشة."""

    def __init__(self, clipboard="", selection=""):
        self.clipboard = clipboard
        self.selection = selection
        self.value = ""
        self.bound = []

    def clipboard_get(self):
        if self.clipboard is None:
            raise RuntimeError("no clipboard")
        return self.clipboard

    def selection_present(self):
        return bool(self.selection)

    def selection_get(self):
        return self.selection

    def delete(self, _start, _end):
        self.selection = ""

    def insert(self, _where, text):
        self.value += text

    def icursor(self, _where):
        return None

    def clipboard_clear(self):
        self.clipboard = ""

    def clipboard_append(self, text):
        self.clipboard = text

    def selection_range(self, _start, _end):
        return None

    def bind(self, sequence, _handler):
        self.bound.append(sequence)


class ArabicShapeTests(unittest.TestCase):
    def test_all_arabic_letters_have_forms(self):
        letters = "ابتثجحخدذرزسشصضطظعغفقكلمنهويأةىئؤ"
        missing = [ch for ch in letters if ch not in FORMS]
        self.assertEqual(missing, [])

    def test_letters_are_joined(self):
        shaped = reshape("سلام")
        self.assertTrue(all(0xFE70 <= ord(ch) <= 0xFEFF for ch in shaped))
        self.assertNotEqual(shaped[0], "س")

    def test_isolated_letter_stays_isolated(self):
        self.assertEqual(reshape("ب"), FORMS["ب"]["isolated"])

    def test_two_letters_join_initial_then_final(self):
        shaped = reshape("بب")
        self.assertEqual(shaped, FORMS["ب"]["initial"] + FORMS["ب"]["final"])

    def test_lam_alef_ligature(self):
        self.assertEqual(reshape("لا"), LIGATURES[("ل", "ا")]["isolated"])

    def test_latin_is_untouched(self):
        self.assertEqual(visual("Hello 123"), "Hello 123")
        self.assertEqual(shape("Hello 123"), "Hello 123")

    def test_arabic_is_reversed_for_visual_order(self):
        shaped = visual(reshape("سلام"))
        self.assertEqual(shaped, "".join(reversed(reshape("سلام"))))

    def test_mixed_line_keeps_latin_order(self):
        out = visual(reshape("افتح Chrome"))
        self.assertTrue(out.strip().startswith("Chrome"))
        self.assertIn("ﺢﺘﻓﺍ", out)

    def test_multi_line_is_shaped_per_line(self):
        out = visual(reshape("سلام\nعليكم"))
        self.assertEqual(len(out.split("\n")), 2)

    def test_empty_text(self):
        self.assertEqual(shape(""), "")
        self.assertEqual(visual_line(""), "")

    def test_digits_are_not_reversed(self):
        self.assertIn("123", visual_line("رقم 123"))


class SanitizeTests(unittest.TestCase):
    def test_strips_spaces_and_newlines(self):
        self.assertEqual(sanitize_value("  sk-abc\n123\t "), "sk-abc123")

    def test_removes_zero_width(self):
        self.assertEqual(sanitize_value("sk\u200b-abc"), "sk-abc")

    def test_none_is_empty(self):
        self.assertEqual(sanitize_value(None), "")


class PasteTests(unittest.TestCase):
    def test_paste_cleans_clipboard_value(self):
        entry = FakeEntry(clipboard="  sk-xyz\n")
        self.assertEqual(paste_into(entry), "break")
        self.assertEqual(entry.value, "sk-xyz")

    def test_paste_without_clipboard_does_nothing(self):
        entry = FakeEntry(clipboard=None)
        self.assertEqual(paste_into(entry), "break")
        self.assertEqual(entry.value, "")

    def test_paste_replaces_selection(self):
        entry = FakeEntry(clipboard="new", selection="old")
        paste_into(entry)
        self.assertEqual(entry.value, "new")
        self.assertEqual(entry.selection, "")

    def test_attach_paste_binds_all_shortcuts(self):
        entry = FakeEntry()
        attach_paste(entry)
        for sequence in ("<Control-v>", "<Control-V>", "<Shift-Insert>", "<Button-3>",
                         "<Control-c>", "<Control-a>"):
            self.assertIn(sequence, entry.bound)


if __name__ == "__main__":
    unittest.main()
