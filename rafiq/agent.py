"""حلقة الوكيل: تربط الموديل بالأدوات، بتنفذ الخطوات بالترتيب، وبتوقف على التأكيد والإيقاف."""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from . import request as request_mod
from . import tools
from .llm import LLMClient, LLMError, image_message
from .repeat import RepeatGuard

SYSTEM_PROMPT = """أنت "رفيق"، مساعد على جهاز المستخدم (ويندوز). عربي مصري، بإيجاز.

- نفّذ الطلب بالأدوات، وكل خطواته في رد واحد.
- "تم" بس لما نتيجة الأداة تأكدت. لو النتيجة "مش متأكد"، قول كده.
- متأكدش من اسم برنامج أو ملف؟ search_apps أو find_files الأول. لو مفيش: قول "مش لاقي" واقف.
- ممنوع أي كليك من غير هدف واضح (إحداثيات من read_screen). مش عارف الشاشة؟ read_screen الأول.
- نفس الخطوة فشلت مرتين؟ قف وقول إيه اللي واقف قدامك.
- بعد التنفيذ: سطر أو سطرين بالنتيجة.

الأسماء التقنية بالإنجليزي."""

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


SUCCESS_CLAIMS = ("تم ", "تم\n", "تم.", "عملت", "نفذت", "نفّذت", "خلصت", "اتعمل", "فتحت", "كتبت", "مسحت")


def claims_success(text: str) -> bool:
    head = (text or "").strip()[:40]
    return any(head.startswith(c) or c in head[:12] for c in SUCCESS_CLAIMS)


class Agent:
    """جلسة محادثة واحدة مع الموديل والأدوات."""

    def __init__(
        self,
        cfg: dict,
        action_log,
        on_assistant: Callable[[str], None],
        on_tool: Callable[[str, str, str], None],
        on_status: Callable[[str], None],
        ask_confirm: Callable[[str], bool] | None = None,
        diag=None,
        on_partial: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.diag = diag
        self.log = action_log
        self.on_assistant = on_assistant
        self.on_tool = on_tool
        self.on_status = on_status
        self.ask_confirm = ask_confirm  # محفوظ للتوافق بس؛ مش مستخدم (مفيش أي تأكيد من v0.3.1)
        self.on_partial = on_partial
        self.guard = RepeatGuard(int(cfg.get("repeat_limit", 2) or 2))
        self.messages: list = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.stop_event = threading.Event()
        self.tools_mode = "native"
        self._nudged = False
        self._executed = 0
        self._acted = 0
        self._last_ok = ""
        self._ok_displays: list = []
        self.model_calls = 0
        self._pre_futures: dict = {}
        self._pool = None
        self._partial = ""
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
        self.guard.reset()
        parsed = self.parse(user_text)
        if parsed is not None and parsed.needs_question():
            # جزء من الجملة مش مفهوم: سؤال واحد بدل ما ننفذ نص الكلام
            self.log.add("understand", {"text": user_text, "unclear": parsed.unclear}, "ok", "سألت سؤال واحد")
            self.on_assistant(parsed.question())
            self.on_status("مستني التوضيح.")
            return
        hint = self._hint(parsed)
        self.messages[0] = {"role": "system", "content": self._system() + hint}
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
            self._pre_futures = {}
            self._partial = ""
            native = self.tools_mode == "native"
            stream = native and bool(self.cfg.get("stream", True))
            if stream:
                self._pool = ThreadPoolExecutor(max_workers=3)
            try:
                message = client.chat(
                    self.messages,
                    tools.SPECS if native else None,
                    on_delta=self._on_delta if stream else None,
                    on_tool_ready=self._on_tool_ready if stream else None,
                )
            except LLMError as exc:
                if exc.kind == "tools_unsupported" and self.tools_mode == "native":
                    self._switch_to_text_mode()
                    steps -= 1
                    continue
                self._fail(exc, steps)
                return
            finally:
                pass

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

            if self._executed == 0 and claims_success(text):
                text = "⚠️ مفيش أداة اتنفذت في الطلب ده، فمفيش حاجة اتأكدت.\n" + text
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

    def parse(self, user_text: str):
        """يفهم الجملة كلها الأول (برنامج + فعل + عنصر + الجزء المش واضح)."""
        if not bool(self.cfg.get("parse_request", True)):
            return None
        try:
            return request_mod.parse(user_text, tools.app_names())
        except Exception:  # noqa: BLE001 - الفهم مساعد، مش شرط للتنفيذ
            return None

    @staticmethod
    def _hint(parsed) -> str:
        if parsed is None or not parsed.found():
            return ""
        bits = []
        if parsed.app:
            bits.append(f"البرنامج: {parsed.app}")
        if parsed.action:
            bits.append(f"الفعل: {parsed.action}")
        if parsed.item:
            bits.append(f"العنصر: {parsed.item}")
        if not bits:
            return ""
        return "\n\nفهم أولي للطلب (استخدمه كتأكيد، ومتنفذش حاجة غلط بسببه): " + " · ".join(bits)

    def _on_delta(self, text: str) -> None:
        self._partial += text
        if self.on_partial:
            try:
                self.on_partial(self._partial)
            except Exception:
                pass

    def _on_tool_ready(self, index: int, name: str, args_json: str) -> None:
        """أول ما معطيات أداة تخلص في الستريم، ننفذها على طول بالتوازي مع باقي الرد."""
        if self.stop_event.is_set() or self._pool is None:
            return
        parsed_name, args = parse_call({"function": {"name": name, "arguments": args_json}})
        if args is None or not parsed_name:
            return
        self.on_status(f"خطوة {index + 1}: {parsed_name} (بيتنفذ مع الرد)")
        try:
            self._pre_futures[index] = self._pool.submit(tools.execute, parsed_name, args)
        except Exception:
            pass

    def _finish_from_results(self) -> None:
        """تأكيد من نتايج الأدوات: «تم» بس للحاجات اللي اتأكدنا منها فعليًا."""
        verified = [d for d, v in self._ok_displays if v]
        unverified = [d for d, v in self._ok_displays if not v]
        parts = []
        if verified:
            parts.append("تم: " + " · ".join(verified[-3:]))
        if unverified:
            label = "ونفّذت كمان: " if verified else "اتنفذ: "
            parts.append(label + " · ".join(unverified[-3:]) + " — مش متأكد من دي (الأداة مقدرتش تتأكد من نتيجتها).")
        self.on_assistant("\n".join(parts) if parts else "مفيش حاجة اتأكدت.")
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
            sig = RepeatGuard.sig(name, args)
            if self.guard.blocked(sig):
                self._reject(
                    call,
                    name,
                    f"الخطوة دي اتكررت {self.guard.limit} مرات وفشلت، فمش هكررها. "
                    "قول للمستخدم إيه اللي واقف قدامه.",
                )
                continue
            # v0.3.1: مفيش أي تأكيد ولا موافقة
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
            index_of = {id(call): i for i, (call, _n, _a) in enumerate(prepared)}
            for i, (call, name, args) in enumerate(runnable, 1):
                if self.stop_event.is_set():
                    self._stop_call(call, name)
                    continue
                future = self._pre_futures.get(index_of.get(id(call), -1))
                if future is not None:
                    try:
                        results[id(call)] = future.result()
                        continue
                    except Exception:
                        pass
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
            sig = RepeatGuard.sig(name, args)
            if result.get("ok"):
                self.guard.ok(sig)
            else:
                self.guard.fail(sig)
            self._executed += 1
            if result.get("ok"):
                self._last_ok = result.get("display", "") or self._last_ok
                if result.get("display"):
                    self._ok_displays.append((str(result["display"]).split("\n")[0], bool(result.get("verified"))))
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
        self.on_status(f"خطوة: {name}")
        self.on_tool(name, "بيتنفذ…", "running")
        result = tools.execute(name, args)
        status = "ok" if result.get("ok") else "error"
        self._executed += 1
        if result.get("ok"):
            self._last_ok = result.get("display", "") or self._last_ok
            self._ok_displays.append((str(result.get("display", "")).split("\n")[0], bool(result.get("verified"))))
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
