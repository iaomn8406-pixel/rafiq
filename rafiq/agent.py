"""حلقة الوكيل: بتربط الموديل بالأدوات، وبتوقف على التأكيد والزر الأحمر."""
from __future__ import annotations

import json
import threading
from typing import Callable

from . import tools
from .llm import LLMClient, LLMError, image_message

SYSTEM_PROMPT = """أنت "رفيق"، مساعد شخصي شغال على جهاز المستخدم (ويندوز). بتكلم المستخدم بالمصري، بإيجاز وبشاشة.

طريقة شغلك:
- المستخدم بيقولك عايز إيه بالعامية، وانت بتنفذه على الجهاز بالأدوات المتاحة.
- قبل أي خطوة، فكر: إيه الأداة اللي تحقق الطلب بأقل حركة؟ لو محتاج تعرف حاجة عن الجهاز (الوقت، المساحة، البطارية) استخدم system_info.
- نفّذ الأداة، واقرأ نتيجتها، وكمّل لحد ما الطلب يخلص. متكررش نفس الأداة بنفس المدخلات لو نتيجتها مش بتتغير.
- لو الأداة رجّعت خطأ، اقرأ الخطأ وصلحه (مسار غلط، اسم برنامج مختلف) بدل ما تعيد نفس المحاولة.
- بعد ما تخلص، اكتب للمستخدم سطر أو سطرين: عملت إيه والنتيجة. من غير شرح زيادة.

قواعد مهمة:
- الأدوات الخطيرة (حذف، shell، إغلاق الجهاز) بتظهر للمستخدم نافذة تأكيد. لو رفض، متحاولش تلتف حول الرفض بأداة تانية. قوله إن الحركة اتلغت واسأله لو عايز طريقة تانية.
- متستخدمش run_shell لحاجة ليها أداة مخصصة (فتح لينك، كتابة نص، ملفات).
- screenshot بياخد صورة الشاشة الحالية. استخدمها لما المستخدم يسأل عن اللي ظاهر، أو لما تحتاج تعرف مكان حاجة على الشاشة قبل ما تدوس.
- لو المستخدم طلب حاجة مش موجودة في أدواتك، قوله بصراحة إنها مش متاحة في النسخة دي، واقترح أقرب حاجة متاحة.
- متقولش إنك عملت حاجة من غير ما تنفذ الأداة فعلًا.

اللغة: عربي مصري بسيط. الأسماء التقنية (أسماء برامج، مسارات، أوامر) سيبها زي ما هي بالإنجليزي."""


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
    ) -> None:
        self.cfg = cfg
        self.log = action_log
        self.on_assistant = on_assistant
        self.on_tool = on_tool
        self.on_status = on_status
        self.ask_confirm = ask_confirm
        self.messages: list = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.stop_event = threading.Event()

    def stop(self) -> None:
        self.stop_event.set()

    def reset(self) -> None:
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    # ------------------------------ التشغيل ------------------------------
    def run(self, user_text: str) -> None:
        self.stop_event.clear()
        self.messages.append({"role": "user", "content": user_text})
        client = LLMClient(self.cfg)
        max_steps = int(self.cfg.get("max_steps", 12))
        vision = bool(self.cfg.get("vision", True))

        for step in range(max_steps):
            if self.stop_event.is_set():
                self.on_status("اتوقف.")
                return
            self.on_status("بيفكر…" if step == 0 else f"بينفذ (خطوة {step + 1})…")
            try:
                message = client.chat(self.messages, tools.SPECS)
            except LLMError as exc:
                self.on_tool("llm", str(exc), "error")
                self.log.add("llm", {"step": step}, "error", str(exc))
                self.on_assistant(f"⚠️ {exc}")
                return

            self.messages.append(_clean_assistant(message))
            calls = message.get("tool_calls") or []

            if not calls:
                text = (message.get("content") or "").strip()
                if text:
                    self.on_assistant(text)
                else:
                    self.on_assistant("خلصت، بس الموديل مارجّعش كلام. جرب تصيغ الطلب تاني.")
                self.on_status("جاهز.")
                return

            for call in calls:
                if self.stop_event.is_set():
                    name = (call.get("function") or {}).get("name", "")
                    self.on_tool(name, "اتوقف قبل التنفيذ.", "stopped")
                    self.log.add(name, {}, "stopped", "user pressed stop")
                    self._tool_message(call, {"ok": False, "display": "المستخدم أوقف التنفيذ."}, "stopped")
                    self.on_status("اتوقف.")
                    return
                self._run_call(call, vision)

            self._trim()
            self.on_status("جاهز.")

        self.on_assistant(
            f"وصلت للحد الأقصى ({max_steps} خطوة) من غير ما أخلص الطلب. "
            "جرب تقسّمه لخطوات أصغر، أو زوّد max_steps من الإعدادات."
        )
        self.on_status("جاهز.")

    def _run_call(self, call: dict, vision: bool) -> None:
        name = (call.get("function") or {}).get("name", "")
        raw_args = (call.get("function") or {}).get("arguments") or "{}"
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError:
            args = {}
            self.on_tool(name, "المعطيات مش JSON صالح، اتلغت الحركة.", "error")
            self.log.add(name, {"raw": raw_args[:200]}, "error", "bad json args")
            self._tool_message(call, {"ok": False, "display": "معطيات الأداة مش JSON صالح."}, "error")
            return

        if tools.needs_confirm(name):
            prompt = tools.describe_call(name, args)
            if not self.ask_confirm(prompt):
                self.on_tool(name, "المستخدم رفض الحركة.", "denied")
                self.log.add(name, args, "denied", "user refused")
                self._tool_message(
                    call,
                    {"ok": False, "display": "المستخدم رفض تنفيذ الحركة دي. متحاولش تنفذها بطريقة تانية."},
                    "denied",
                )
                return

        self.on_tool(name, "بيتنفذ…", "running")
        result = tools.execute(name, args)
        status = "ok" if result.get("ok") else "error"
        self.on_tool(name, result.get("display", ""), status)
        self.log.add(name, args, status, result.get("display", ""))

        payload = {"ok": result.get("ok"), "result": result.get("result"), "note": result.get("display")}
        self._tool_message(call, payload, status)

        image = result.get("image")
        if image and vision:
            self.messages.append(image_message("دي صورة الشاشة الحالية.", image))

    def _tool_message(self, call: dict, payload: dict, status: str) -> None:
        self.messages.append(
            {
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "content": json.dumps(payload, ensure_ascii=False, default=str),
            }
        )

    def _trim(self) -> None:
        """يقصّر التاريخ عشان التوكنز متتقلش على جهاز ضعيف."""
        if len(self.messages) <= 40:
            return
        system = self.messages[0]
        rest = self.messages[1:]
        # منخلي أول رسالة user عشان السياق ميبقاش مقطوع في النص
        self.messages = [system] + rest[-34:]
