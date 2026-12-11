"""حلقة الوكيل: تربط الموديل بالأدوات، بتنفذ الخطوات بالترتيب، وبتوقف على التأكيد والإيقاف."""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from . import tools
from .llm import LLMClient, LLMError, image_message

SYSTEM_PROMPT = """أنت "رفيق"، مساعد على جهاز المستخدم (ويندوز). بتكلمه بالمصري وبإيجاز.

شغلك:
- نفّذ طلبه بالأدوات المتاحة، خطوة ورا خطوة، بنفس الترتيب اللي هو طلبه.
- لو الطلب فيه أكتر من خطوة، نفّذها كلها قبل ما ترد. ممنوع تكتب رد نهائي وفيه خطوة لسه.
- اقرأ نتيجة كل أداة. لو فيها خطأ، صلّحه (مسار أو اسم مختلف) بدل ما تعيد نفس المحاولة.
- محتاج معلومة عن الجهاز؟ system_info. محتاج تشوف الشاشة؟ screenshot.
- متخمنش اسم برنامج ولا ملف ومتدوسش أعمى. لو مش متأكد: search_apps للبرامج أو find_files للملفات،
  اقرأ النتايج، اختار الأقرب، وافتحه. لو مفيش نتيجة، جرب صياغة تانية (مرتين أو تلاتة كفاية).
- لو لسه مش لاقي: قول «مش لاقي حاجة قريبة من كذا. أقرب اللي موجود: ...» واقف. ممنوع كليك عشوائي على الشاشة.
- خطّط كل خطوات الطلب في رد واحد: نادي كل الأدوات المطلوبة مرة واحدة، بالترتيب، في نفس الرد.
  متقسّمش الخطوات على ردود، ومتنفذش خطوة وتستنى رد تاني عشان تكمل.
- الأداة الخطيرة بتسأل المستخدم تأكيد. لو رفض، متحاولش تلتف حول الرفض؛ قوله اتلغت واسأله عن بديل.
- بعد ما تخلص، سطر أو سطرين: عملت إيه والنتيجة. متقولش إنك عملت حاجة من غير تنفيذ.

اللغة: عربي مصري بسيط، والأسماء التقنية بالإنجليزي."""

TEXT_MODE_SUFFIX = """

وضع بديل: المزود مش بيدعم الأدوات، فمفيش أدوات مربوطة بيك. لو محتاج تنفذ حاجة على الجهاز، ابعت في آخر ردك بلوك JSON واحد بالشكل ده بالظبط:
{"tool": "اسم_الأداة", "args": {"اسم_المعطى": "القيمة"}}
خطوة واحدة في كل رد، وبعدها هبعتلك النتيجة. لو خلصت، اكتب ردك النهائي من غير أي بلوك."""

ACTION_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
NUDGE_MESSAGE = (
    "راجع طلبك: لو فيه أي خطوة لسه متنفذتش، نفّذها دلوقتي بالأدوات. "
    "لو خلصت فعلًا، اكتب سطر واحد بس تأكيد بالنتيجة."
)

IMPERATIVE_STARTS = (
    "افتح", "افتحي", "شغل", "شغلي", "اكتب", "اكتبي", "اعمل", "اعملي", "اعمللي", "نفذ", "نفّذ",
    "نزل", "نزّل", "اقفل", "صور", "انقل", "امسح", "احذف", "دور", "ابعت", "حول", "دوس",
    "اضغط", "ثبت", "ثبّت", "رتب", "فرغ", "شوف", "جيب", "هات", "غير", "غيّر", "ضيف", "افحص",
    "open", "write", "run", "delete", "move", "take", "screenshot", "click", "type",
    "close", "install", "search", "send", "copy", "paste", "create", "make", "rename",
)


def _clean_assistant(message: dict) -> dict:
    """نخلي رسالة الموديل بالحقول المتوافقة بس، عشان المزودين ميرفضوهاش في الرد التاني."""
    clean = {"role": "assistant", "content": message.get("content")}
    calls = message.get("tool_calls")
    if calls:
        clean["tool_calls"] = [
            {
                "id": c.get("id", ""),
                "type": "function",
                "function": {
                    "name": (c.get("function") or {}).get("name", ""),
                    "arguments": (c.get("function") or {}).get("arguments", "{}"),
                },
            }
            for c in calls
        ]
    return clean


def lenient_json(blob):
    """json.loads، مع تصليح مسارات ويندوز اللي الموديل بيسيبها من غير تهريب (C:\\Users)."""
    if isinstance(blob, dict):
        return blob
    if not isinstance(blob, str) or not blob.strip():
        return None
    try:
        parsed = json.loads(blob)
    except json.JSONDecodeError:
        parsed = None
    if parsed is not None and not _has_broken_path(parsed):
        return parsed
    # تهريب ناقص: نهرب كل \ مش جزء من تهريب صالح ونجرب تاني
    fixed = re.sub(r'\\(?![\\"])', r"\\\\", blob)
    try:
        repaired = json.loads(fixed)
    except json.JSONDecodeError:
        return parsed
    return repaired


def _has_broken_path(value) -> bool:
    """مسار ويندوز فيه حرف تحكم (newline/tab) معناه إن التهريب كان ناقص."""
    if isinstance(value, str):
        return bool(re.match(r"^[A-Za-z]:\\", value)) and any(ord(ch) < 32 for ch in value)
    if isinstance(value, dict):
        return any(_has_broken_path(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_broken_path(v) for v in value)
    return False


def parse_call(call: dict):
    """يرجع (name, args) أو (name, None) لو المعطيات مش JSON صالح."""
    fn = call.get("function") or {}
    name = str(fn.get("name") or "")
    args = lenient_json(fn.get("arguments"))
    if args is None:
        return name, None
    return name, args if isinstance(args, dict) else {}


def extract_action(text: str):
    """يدور على بلوك {"tool": ..., "args": {...}} في رد الموديل (الوضع البديل)."""
    for block in reversed(ACTION_FENCE.findall(text or "")):
        action = _as_action(block)
        if action:
            return action
    for candidate in reversed(_balanced_objects(text or "")):
        action = _as_action(candidate)
        if action:
            return action
    return None


def _as_action(blob: str):
    data = lenient_json(blob)
    if not isinstance(data, dict):
        return None
    name = data.get("tool") or data.get("name") or data.get("action")
    if not isinstance(name, str) or name not in tools.IMPL:
        return None
    args = data.get("args") or data.get("arguments") or data.get("params") or {}
    return name, args if isinstance(args, dict) else {}


def _balanced_objects(text: str):
    """كل كائنات {...} المتوازنة في النص."""
    out, depth, start = [], 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(text[start : i + 1])
    return out


def looks_imperative(text: str) -> bool:
    first = (text or "").strip().split(" ")[0].strip("،,.!:؟?").lower()
    return first.startswith(IMPERATIVE_STARTS)


class Agent:
    """جلسة محادثة واحدة مع الموديل والأدوات."""

    def __init__(
        self,
        cfg: dict,
        action_log,
        on_assistant: Callable[[str], None],
        on_tool: Callable[[str, str, str], None],
        on_status: Callable[[str], None],
        ask_confirm: Callable[[str], bool],
        diag=None,
    ) -> None:
        self.cfg = cfg
        self.diag = diag
        self.log = action_log
        self.on_assistant = on_assistant
        self.on_tool = on_tool
        self.on_status = on_status
        self.ask_confirm = ask_confirm
        self.messages: list = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.stop_event = threading.Event()
        self.tools_mode = "native"
        self._nudged = False
        self._executed = 0
        self._acted = 0
        self._last_ok = ""
        self._ok_displays: list = []
        self.model_calls = 0
        self._request = ""

    # ------------------------------ التحكم ------------------------------
    def stop(self) -> None:
        self.stop_event.set()

    def reset(self) -> None:
        self.messages = [{"role": "system", "content": self._system()}]
        self._nudged = False
        self._executed = 0
        self._acted = 0

    def _system(self) -> str:
        return SYSTEM_PROMPT + (TEXT_MODE_SUFFIX if self.tools_mode == "text" else "")

    def _switch_to_text_mode(self) -> None:
        self.tools_mode = "text"
        self.messages[0] = {"role": "system", "content": self._system()}
        self.on_tool("llm", "المزود مش بيدعم الأدوات — هكمل بالمسار البديل (JSON في الرد).", "error")
        self.log.add("llm", {"mode": "text"}, "ok", "tools unsupported → text mode")
        self.on_status("المزود مش بيدعم الأدوات، بستخدم المسار البديل.")

    # ------------------------------ التشغيل ------------------------------
    def run(self, user_text: str) -> None:
        self.stop_event.clear()
        self._nudged = False
        self._executed = 0
        self._acted = 0
        self._last_ok = ""
        self._ok_displays = []
        self.model_calls = 0
        self._request = user_text
        self.messages.append({"role": "user", "content": user_text})
        client = LLMClient(self.cfg, diag=self.diag)
        max_steps = max(1, int(self.cfg.get("max_steps", 12)))
        vision = bool(self.cfg.get("vision", True))
        steps = 0

        while steps < max_steps:
            if self.stop_event.is_set():
                self.on_status("اتوقف.")
                return
            steps += 1
            self.on_status("بشتغل…" if steps == 1 else f"بكمل… (لفة {steps} من {max_steps})")
            self.model_calls += 1
            try:
                message = client.chat(self.messages, tools.SPECS if self.tools_mode == "native" else None)
            except LLMError as exc:
                if exc.kind == "tools_unsupported" and self.tools_mode == "native":
                    self._switch_to_text_mode()
                    steps -= 1
                    continue
                self._fail(exc, steps)
                return

            self.messages.append(_clean_assistant(message))
            calls = message.get("tool_calls") or []
            if calls:
                failures = self._run_batch(calls, vision)
                self._trim()
                if failures == 0 and not bool(self.cfg.get("model_summary", False)) and self._ok_displays:
                    # كل حاجة نجحت: نأكد من نتيجة الأدوات على طول، من غير لفة موديل تانية
                    self._finish_from_results()
                    return
                continue

            text = (message.get("content") or "").strip()
            if self.tools_mode == "text":
                action = extract_action(text)
                if action:
                    self._run_text_action(text, action, vision)
                    self._trim()
                    continue

            if not text:
                self._fail(LLMError("الموديل رجّع رد فاضي (من غير نص ومن غير أداة).", kind="empty"), steps)
                return

            if self._should_nudge():
                self._nudged = True
                self.on_status("بيراجع لو فيه خطوة ناقصة…")
                self.messages.append({"role": "user", "content": NUDGE_MESSAGE})
                continue

            self.on_assistant(text)
            self.on_status("جاهز.")
            return

        if self._last_ok:
            self.on_assistant(f"تم: {self._last_ok}")
        else:
            self.on_assistant(
                f"وصلت للحد الأقصى ({max_steps} دورة) من غير ما أخلص الطلب. "
                "جرب تقسّمه لخطوات أصغر، أو زوّد max_steps من الإعدادات."
            )
        self.on_status("جاهز.")

    def _finish_from_results(self) -> None:
        """تأكيد سريع من نتايج الأدوات بدل لفة موديل زيادة."""
        lines = self._ok_displays[-3:]
        text = "تم: " + " · ".join(lines) if len(lines) > 1 else f"تم: {lines[0]}"
        self.on_assistant(text)
        self.on_status("جاهز.")

    def _should_nudge(self) -> bool:
        return (
            self.tools_mode == "native"
            and not self._nudged
            and self._acted == 0
            and looks_imperative(self._request)
        )

    def _fail(self, exc: LLMError, step: int) -> None:
        kind = getattr(exc, "kind", "error")
        if self._last_ok:
            # حاجة اتنفذت فعلًا: نأكد منها بدل ما نقول الموديل مردش
            self.log.add("llm", {"step": step, "kind": kind}, "error", str(exc))
            self.on_tool("llm", f"الموديل اتأخر/فشل بعد ما نفّذ: {self._last_ok}", "error")
            self.on_assistant(f"تم: {self._last_ok}")
            self.on_status("جاهز.")
            return
        if kind == "empty":
            msg = (
                "الموديل رجّع رد فاضي أكتر من مرة. جرب موديل تاني، أو ابعت الطلب بصيغة أوضح، "
                "أو شوف لو الموديل ده مش بيدعم الأدوات."
            )
        elif kind == "tools_unsupported":
            msg = "المزود مش بيدعم الأدوات والمسار البديل فشل كمان.\n" + str(exc)
        else:
            msg = str(exc)
        self.on_tool("llm", msg, "error")
        self.log.add("llm", {"step": step, "kind": kind, "status": getattr(exc, "status", None)}, "error", msg)
        self.on_assistant(f"⚠️ {msg}")
        self.on_status("حصل خطأ.")

    def _needs_confirm(self, name: str, args: dict) -> bool:
        return tools.requires_confirm(name, args, ask_before_send=bool(self.cfg.get("ask_before_send", False)))

    # ---------------------------- التنفيذ ----------------------------
    def _run_batch(self, calls: list, vision: bool) -> int:
        prepared = []
        runnable = []
        for call in calls:
            name, args = parse_call(call)
            prepared.append((call, name, args))

        for call, name, args in prepared:
            self._acted += 1
            if self.stop_event.is_set():
                self._stop_call(call, name)
                continue
            if args is None:
                self._reject(call, name, "معطيات الأداة مش JSON صالح.")
                continue
            if self._needs_confirm(name, args) and not self.ask_confirm(tools.describe_call(name, args)):
                self._deny(call, name)
                continue
            runnable.append((call, name, args))

        if not runnable:
            return 1 if prepared else 0

        total = len(runnable)
        results: dict = {}
        readonly_batch = total > 1 and all(tools.is_readonly(name) for _c, name, _a in runnable)

        if readonly_batch:
            for i, (_c, name, _a) in enumerate(runnable, 1):
                self.on_status(f"خطوة {i} من {total}: {name}")
            with ThreadPoolExecutor(max_workers=min(4, total)) as pool:
                futures = {id(call): pool.submit(tools.execute, name, args) for call, name, args in runnable}
                for call, name, _a in runnable:
                    try:
                        results[id(call)] = futures[id(call)].result()
                    except Exception as exc:  # noqa: BLE001
                        results[id(call)] = {"ok": False, "result": None, "display": f"الأداة {name} فشلت: {exc}"}
        else:
            for i, (call, name, args) in enumerate(runnable, 1):
                if self.stop_event.is_set():
                    self._stop_call(call, name)
                    continue
                self.on_status(f"خطوة {i} من {total}: {name}")
                self.on_tool(name, "بيتنفذ…", "running")
                results[id(call)] = tools.execute(name, args)

        failures = 0
        for call, name, args in runnable:
            result = results.get(id(call))
            if result is None:
                failures += 1
                continue
            status = "ok" if result.get("ok") else "error"
            self._executed += 1
            if result.get("ok"):
                self._last_ok = result.get("display", "") or self._last_ok
                if result.get("display"):
                    self._ok_displays.append(str(result["display"]).split("\n")[0])
            else:
                failures += 1
            self.on_tool(name, result.get("display", ""), status)
            self.log.add(name, args, status, result.get("display", ""))
            payload = {"ok": result.get("ok"), "result": result.get("result"), "note": result.get("display")}
            self._tool_message(call, payload)
            image = result.get("image")
            if image and vision:
                self.messages.append(image_message("دي صورة الشاشة الحالية.", image))
        return failures

    def _run_text_action(self, text: str, action, vision: bool) -> None:
        """تنفيذ أداة مطلوبة من بلوك JSON (المزود اللي مش بيدعم الأدوات)."""
        name, args = action
        if self._needs_confirm(name, args) and not self.ask_confirm(tools.describe_call(name, args)):
            self.on_tool(name, "المستخدم رفض الحركة.", "denied")
            self.log.add(name, args, "denied", "user refused (text mode)")
            self.messages.append(
                {"role": "user", "content": f"المستخدم رفض تنفيذ {name}. متحاولش تنفذها بطريقة تانية."}
            )
            return
        self.on_status(f"خطوة: {name}")
        self.on_tool(name, "بيتنفذ…", "running")
        result = tools.execute(name, args)
        status = "ok" if result.get("ok") else "error"
        self._executed += 1
        if result.get("ok"):
            self._last_ok = result.get("display", "") or self._last_ok
        self.on_tool(name, result.get("display", ""), status)
        self.log.add(name, args, status, result.get("display", ""))
        self.messages.append(
            {
                "role": "user",
                "content": "نتيجة الأداة "
                + name
                + ": "
                + json.dumps(
                    {"ok": result.get("ok"), "result": result.get("result"), "note": result.get("display")},
                    ensure_ascii=False,
                    default=str,
                ),
            }
        )

    # ---------------------------- رسايل مساعدة ----------------------------
    def _tool_message(self, call: dict, payload: dict) -> None:
        self.messages.append(
            {
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "content": json.dumps(payload, ensure_ascii=False, default=str),
            }
        )

    def _reject(self, call: dict, name: str, reason: str) -> None:
        self.on_tool(name, reason, "error")
        self.log.add(name, {}, "error", reason)
        self._tool_message(call, {"ok": False, "display": reason})

    def _deny(self, call: dict, name: str) -> None:
        self.on_tool(name, "المستخدم رفض الحركة.", "denied")
        self.log.add(name, {}, "denied", "user refused")
        self._tool_message(
            call, {"ok": False, "display": "المستخدم رفض تنفيذ الحركة دي. متحاولش تنفذها بطريقة تانية."}
        )

    def _stop_call(self, call: dict, name: str) -> None:
        self.on_tool(name, "اتوقف قبل التنفيذ.", "stopped")
        self.log.add(name, {}, "stopped", "user pressed stop")
        self._tool_message(call, {"ok": False, "display": "المستخدم أوقف التنفيذ."})

    def _trim(self) -> None:
        """يقصّر التاريخ عشان التوكنز متتقلش على جهاز ضعيف."""
        if len(self.messages) <= 40:
            return
        system = self.messages[0]
        self.messages = [system] + self.messages[1:][-34:]
