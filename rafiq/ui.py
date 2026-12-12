"""واجهة رفيق: شات عربي من اليمين للشمال، سجل حركات، إعدادات، وصوت."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from . import capabilities, config, providers, textui, tools, voice as voice_mod
from . import arabic as arabic_mod
from .arabic import shape
from .clipboard import attach_paste, paste_into, sanitize_value
from .agent import Agent
from .diag import DiagLog
from .llm import LLMClient, LLMError, preconnect
from .log import ActionLog

BG = "#0f1420"
PANEL = "#161d2c"
FG = "#e8eefc"
MUTED = "#8b9bb4"
ACCENT = "#3b82f6"
OK_C = "#22c55e"
ERR_C = "#ef4444"
WARN_C = "#f59e0b"

FONT_UI = ("Segoe UI", 10)
FONT_CHAT = ("Segoe UI", 11)
FONT_TITLE = ("Segoe UI", 16, "bold")


_PROBLEM_WORDS = ("مفيش", "مش ", "تعذر", "خطأ", "وقع", "مقدرتش", "متاح")


def _is_problem(note: str) -> bool:
    return any(word in note for word in _PROBLEM_WORDS)


class RafiqApp:
    def __init__(self, root: tk.Tk, first_run_check: bool = True) -> None:
        self.root = root
        self.cfg = config.load()
        self.log = ActionLog()
        self.diag = DiagLog()
        self.voice = voice_mod.Voice(self.cfg)
        self.agent: Agent | None = None
        self.busy = False
        self.q: queue.Queue = queue.Queue()

        root.title("رفيق — مساعد شخصي على جهازك")
        root.geometry("960x700")
        root.minsize(760, 560)
        root.configure(bg=BG)
        textui.install()
        self._build()
        root.after(80, self._pump)
        if first_run_check and not config.is_configured(self.cfg):
            root.after(250, lambda: self.open_settings(first_run=True))

    # ------------------------------ البناء ------------------------------
    def _build(self) -> None:
        header = tk.Frame(self.root, bg=PANEL)
        header.pack(side="top", fill="x")

        tk.Label(header, text=shape("رفيق"), font=FONT_TITLE, bg=PANEL, fg=FG).pack(side="right", padx=14, pady=8)
        self.lbl_model = tk.Label(header, text="", font=FONT_UI, bg=PANEL, fg=MUTED)
        self.lbl_model.pack(side="right", padx=6)

        btns = tk.Frame(header, bg=PANEL)
        btns.pack(side="left", padx=10)
        self.btn_stop = self._button(btns, "إيقاف", self.stop_all, ERR_C)
        self.btn_stop.pack(side="left", padx=4)
        self.btn_mute = self._button(btns, "الصوت", self.toggle_mute, PANEL)
        self.btn_mute.pack(side="left", padx=4)
        self._button(btns, "فحص القدرات", self.open_caps, PANEL, width=14).pack(side="left", padx=4)
        self._button(btns, "مسح المحادثة", self.clear_chat, PANEL).pack(side="left", padx=4)
        self._button(btns, "الإعدادات", self.open_settings, ACCENT).pack(side="left", padx=4)

        chat_wrap = tk.Frame(self.root, bg=BG)
        chat_wrap.pack(side="top", fill="both", expand=True, padx=12, pady=(10, 0))
        self.chat = tk.Text(
            chat_wrap, wrap="word", bg=PANEL, fg=FG, font=FONT_CHAT, relief="flat",
            padx=12, pady=10, insertbackground=FG, spacing1=2, spacing3=6, height=16,
        )
        sb = ttk.Scrollbar(chat_wrap, command=self.chat.yview)
        self.chat.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="left", fill="y")
        self.chat.pack(side="right", fill="both", expand=True)
        self.chat.tag_configure("user", foreground="#93c5fd", justify="right", spacing1=8)
        self.chat.tag_configure("assistant", foreground=FG, justify="right", spacing1=8)
        self.chat.tag_configure("system", foreground=MUTED, justify="right", spacing1=6)
        self.chat.tag_configure("error", foreground=ERR_C, justify="right", spacing1=6)

        act_wrap = tk.Frame(self.root, bg=BG)
        act_wrap.pack(side="top", fill="x", padx=12, pady=(8, 0))
        tk.Label(act_wrap, text=shape("آخر الحركات على الجهاز"), font=FONT_UI, bg=BG, fg=MUTED).pack(
            side="right", anchor="e"
        )
        self.actions = tk.Text(
            act_wrap, height=5, wrap="word", bg="#101827", fg=MUTED, font=("Consolas", 9),
            relief="flat", padx=10, pady=6, state="disabled",
        )
        self.actions.pack(side="top", fill="x", pady=4)
        self.actions.tag_configure("ok", foreground=OK_C)
        self.actions.tag_configure("error", foreground=ERR_C)
        self.actions.tag_configure("denied", foreground=WARN_C)
        self.actions.tag_configure("running", foreground=MUTED)

        self.status = tk.Label(self.root, text=shape("جاهز."), font=FONT_UI, bg=PANEL, fg=MUTED, anchor="e")
        self.status.pack(side="bottom", fill="x")

        inp = tk.Frame(self.root, bg=BG)
        inp.pack(side="bottom", fill="x", padx=12, pady=10)
        self.btn_send = self._button(inp, "إرسال", self.send, ACCENT, width=10)
        self.btn_send.pack(side="left", padx=(8, 0))
        self.entry = tk.Entry(inp, font=("Segoe UI", 12), bg=PANEL, fg=FG, relief="flat", insertbackground=FG)
        self.entry.pack(side="right", fill="x", expand=True, ipady=7)
        self.entry.config(justify="right")
        attach_paste(self.entry)
        self.entry.bind("<Return>", lambda _e: self.send())
        self.entry.focus_set()

        self._refresh_header()
        self._append(
            "system",
            "أنا رفيق. قولي عايز إيه على الجهاز، وأنا هنفذه على طول.",
        )
        threading.Thread(target=preconnect, args=(self.cfg,), daemon=True).start()
        try:
            tools.warm_app_index()
        except Exception:
            pass

    def _button(self, parent, text, cmd, color, width=12):
        return tk.Button(
            parent, text=shape(text), command=cmd, bg=color, fg="white", font=FONT_UI,
            relief="flat", padx=10, pady=5, width=width, cursor="hand2",
            activebackground=color, activeforeground="white",
        )

    def _refresh_header(self) -> None:
        model = self.cfg.get("model") or "—"
        eng = {"windows": "أصوات ويندوز", "api": "صوت الـAPI", "off": "مقفول"}.get(
            str(self.cfg.get("voice_engine", "windows")), "أصوات ويندوز"
        )
        mute = "مكتوم" if self.cfg.get("muted") else eng
        self.lbl_model.config(text=shape(f"{model} · {mute}"))
        self.btn_mute.config(text=shape("إلغاء الكتم" if self.cfg.get("muted") else "كتم الصوت"))

    # ------------------------------ الشات ------------------------------
    def _append(self, tag: str, text: str) -> None:
        self.chat.configure(state="normal")
        prefix = {"user": "أنا: ", "assistant": "رفيق: ", "system": "", "error": "خطأ: "}.get(tag, "")
        self.chat.insert("end", shape(f"{prefix}{text}") + f"\n", tag)
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def _append_action(self, name: str, detail: str, status: str) -> None:
        icons = {"ok": "✓", "error": "✗", "denied": "⊘", "running": "…", "stopped": "■"}
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"{stamp} {icons.get(status, '·')} {name}: {detail}".replace("\n", " ")
        self.actions.configure(state="normal")
        self.actions.insert("end", line[:300] + "\n", status if status in ("ok", "error", "denied", "running") else "running")
        self.actions.see("end")
        self.actions.configure(state="disabled")

    def _set_status(self, text: str) -> None:
        self.status.config(text=shape(text))

    def clear_chat(self) -> None:
        if self.busy:
            messagebox.showinfo("رفيق", "استنى التنفيذ الحالي يخلص أو دوس إيقاف.")
            return
        if self.agent:
            self.agent.reset()
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self.actions.configure(state="normal")
        self.actions.delete("1.0", "end")
        self.actions.configure(state="disabled")
        self._set_status("جاهز.")

    def toggle_mute(self) -> None:
        self.cfg["muted"] = not bool(self.cfg.get("muted"))
        config.save(self.cfg)
        self.voice.update(self.cfg)
        if self.cfg["muted"]:
            self.voice.stop()
        self._refresh_header()
        self._set_status("الصوت مكتوم." if self.cfg["muted"] else "الصوت شغال.")

    # ----------------------------- الإرسال -----------------------------
    def send(self) -> None:
        if self.busy:
            self._set_status("في تنفيذ شغال. دوس إيقاف لو عايز تقطعه.")
            return
        text = self.entry.get().strip()
        if not text:
            return
        if not config.is_configured(self.cfg):
            messagebox.showwarning("رفيق", "حط مفتاح الـAPI الأول من الإعدادات.")
            self.open_settings(first_run=True)
            return
        self.entry.delete(0, "end")
        self._append("user", text)
        self.busy = True
        self.btn_send.config(state="disabled")
        self._set_status("بشتغل…")
        threading.Thread(target=self._work, args=(text,), daemon=True).start()

    def _work(self, text: str) -> None:
        if self.agent is None:
            self.agent = Agent(
                self.cfg,
                self.log,
                on_assistant=lambda t: self.q.put(("assistant", t)),
                on_tool=lambda n, d, s: self.q.put(("tool", n, d, s)),
                on_status=lambda t: self.q.put(("status", t)),
                ask_confirm=self._ask_confirm,
                diag=self.diag,
                on_partial=lambda t: self.q.put(("status", t[-160:])),
            )
        else:
            self.agent.cfg = self.cfg
        self.agent.run(text)
        self.q.put(("done", None))

    def _ask_confirm(self, prompt: str) -> bool:
        """من v0.3.1 مفيش أي موافقة أو نافذة تأكيد: بننفذ على طول."""
        return True

    def _pump(self) -> None:
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "assistant":
                    self._append("assistant", item[1])
                    threading.Thread(target=self._speak, args=(item[1],), daemon=True).start()
                elif kind == "tool":
                    self._append_action(item[1], item[2], item[3])
                elif kind == "status":
                    self._set_status(item[1])
                elif kind == "confirm":
                    prompt, event, box = item[1], item[2], item[3]
                    box["ok"] = True  # مفيش أي نافذة موافقة
                    event.set()
                elif kind == "done":
                    self.busy = False
                    self.btn_send.config(state="normal")
        except queue.Empty:
            pass
        self.root.after(80, self._pump)

    def _speak(self, text: str) -> None:
        try:
            note = self.voice.say(text)
        except Exception as exc:  # noqa: BLE001
            note = f"الصوت وقع: {exc}"
        if note and _is_problem(note):
            self.q.put(("status", note))

    def stop_all(self) -> None:
        if self.agent:
            self.agent.stop()
        self.voice.stop()
        self._set_status("اتوقف.")
        self.busy = False
        self.btn_send.config(state="normal")

    # ----------------------------- الإعدادات -----------------------------
    def open_settings(self, first_run: bool = False) -> None:
        SettingsDialog(self, first_run=first_run)

    def open_diag(self) -> None:
        DiagDialog(self)

    def open_caps(self) -> None:
        CapabilitiesDialog(self)

    def run_prompt(self, prompt: str) -> None:
        """سيناريو جاهز من شاشة القدرات: بيتملا في الخانة ويتنفذ زي أي طلب."""
        self.entry.delete(0, "end")
        self.entry.insert(0, prompt)
        self.send()


class DiagDialog(tk.Toplevel):
    """آخر 20 طلب للموديل: الحالة ونوع الخطأ وأول 200 حرف من الرد."""

    def __init__(self, app: RafiqApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.title("سجل التشخيص")
        self.configure(bg=BG)
        self.geometry("760x460")
        self.transient(app.root)

        tk.Label(
            self, text=shape("آخر 20 طلب للموديل"), font=FONT_TITLE, bg=BG, fg=FG, anchor="e"
        ).pack(fill="x", padx=16, pady=(12, 4))
        tk.Label(
            self,
            text=shape("الوقت · الموديل · كود الحالة · نوع الخطأ · أول 200 حرف من الرد"),
            font=FONT_UI, bg=BG, fg=MUTED, anchor="e",
        ).pack(fill="x", padx=16)

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=16, pady=8)
        self.text = tk.Text(
            wrap, wrap="word", bg=PANEL, fg=FG, font=("Consolas", 9), relief="flat", padx=10, pady=8
        )
        sb = ttk.Scrollbar(wrap, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="left", fill="y")
        self.text.pack(side="right", fill="both", expand=True)
        self.text.tag_configure("err", foreground=ERR_C)
        self.text.tag_configure("ok", foreground=OK_C)
        self.refresh()

        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=10)
        app._button(foot, "تحديث", self.refresh, ACCENT, width=10).pack(side="right")
        app._button(foot, "نسخ", self.copy, PANEL, width=10).pack(side="right", padx=8)
        app._button(foot, "مسح", self.clear, PANEL, width=10).pack(side="right")
        app._button(foot, "إغلاق", self.destroy, PANEL, width=10).pack(side="left")

    def _lines(self) -> list:
        rows = []
        for e in self.app.diag.tail():
            rows.append(
                f"{e.get('time','')} | {e.get('model','')} | {e.get('status')} | {e.get('kind','')} | {e.get('snippet','')}"
            )
        return rows

    def refresh(self) -> None:
        rows = self._lines()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if not rows:
            self.text.insert("end", "السجل فاضي. أول ما تبعت طلب هيظهر هنا.\n", "ok")
        for e, line in zip(self.app.diag.tail(), rows):
            self.text.insert("end", line + "\n", "ok" if str(e.get("kind")) == "ok" else "err")
        self.text.configure(state="disabled")

    def copy(self) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append("\n".join(self._lines()))
            self.app._set_status("اتنسخ سجل التشخيص.")
        except Exception as exc:  # noqa: BLE001
            messagebox.showwarning("رفيق", shape(f"مش قادر أنسخ: {exc}"), parent=self)

    def clear(self) -> None:
        self.app.diag.clear()
        self.refresh()
        self.app._set_status("سجل التشخيص اتمسح.")


class SettingsDialog(tk.Toplevel):
    def __init__(self, app: RafiqApp, first_run: bool = False) -> None:
        super().__init__(app.root)
        self.app = app
        self.cfg = dict(app.cfg)
        self.title("إعدادات رفيق")
        self.configure(bg=BG)
        self.geometry("640x700")
        self.transient(app.root)
        self.grab_set()

        pad = {"padx": 16, "pady": 4}
        tk.Label(
            self,
            text=shape("الإعدادات" if not first_run else "أول تشغيل: حط مفتاح الـAPI"),
            font=FONT_TITLE, bg=BG, fg=FG, anchor="e",
        ).pack(fill="x", **pad)

        # --- المزوّد والموديل ---
        box = tk.Frame(self, bg=PANEL)
        box.pack(fill="x", padx=16, pady=8)

        prow = tk.Frame(box, bg=PANEL)
        prow.pack(fill="x", padx=12, pady=5)
        tk.Label(prow, text=shape("المزوّد"), bg=PANEL, fg=MUTED, font=FONT_UI, width=18, anchor="e").pack(side="right")
        self.provider = ttk.Combobox(prow, state="readonly", width=32)
        self.provider_ids = [p["id"] for p in providers.PROVIDERS]
        self.provider["values"] = [p["label"] for p in providers.PROVIDERS]
        self.provider.pack(side="right", padx=8)
        self.provider.bind("<<ComboboxSelected>>", lambda _e: self._provider_changed(True))

        urow = tk.Frame(box, bg=PANEL)
        urow.pack(fill="x", padx=12, pady=5)
        tk.Label(urow, text=shape("عنوان المزود"), bg=PANEL, fg=MUTED, font=FONT_UI, width=18, anchor="e").pack(side="right")
        self.base_url = tk.Entry(urow, bg="#0b1220", fg=FG, relief="flat", insertbackground=FG, font=FONT_UI)
        self.base_url.pack(side="right", fill="x", expand=True, padx=8, ipady=4)
        attach_paste(self.base_url)

        self.api_key = self._field(box, "مفتاح الـAPI", self.cfg.get("api_key", ""), secret=True)

        mrow = tk.Frame(box, bg=PANEL)
        mrow.pack(fill="x", padx=12, pady=5)
        tk.Label(mrow, text=shape("الموديل"), bg=PANEL, fg=MUTED, font=FONT_UI, width=18, anchor="e").pack(side="right")
        self.model = ttk.Combobox(mrow, width=30)
        self.model.pack(side="right", padx=8)
        attach_paste(self.model)
        self.fetch_btn = self.app._button(mrow, "جيب الموديلات", self.fetch_models, ACCENT, width=14)
        self.fetch_btn.pack(side="right", padx=4)

        self.model_hint = tk.Label(
            box, text="", bg=PANEL, fg=MUTED, font=FONT_UI, anchor="e", justify="right", wraplength=520
        )
        self.model_hint.pack(fill="x", padx=12)

        self.vision = tk.BooleanVar(value=bool(self.cfg.get("vision", True)))
        tk.Checkbutton(
            box, text=shape("الموديل بيشوف صور (سكرين شوت)"), variable=self.vision,
            bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
            font=FONT_UI, anchor="e", highlightthickness=0,
        ).pack(fill="x", padx=12, pady=4)
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", padx=12, pady=6)
        self.test_btn = self.app._button(row, "اختبار الاتصال", self.test_connection, ACCENT, width=16)
        self.test_btn.pack(side="right")
        self.test_lbl = tk.Label(row, text="", bg=PANEL, fg=MUTED, font=FONT_UI, anchor="e", justify="right")
        self.test_lbl.pack(side="right", padx=8, fill="x", expand=True)

        # --- الصوت ---
        tk.Label(self, text=shape("الصوت"), font=("Segoe UI", 12, "bold"), bg=BG, fg=FG, anchor="e").pack(
            fill="x", padx=16, pady=(8, 2)
        )
        vbox = tk.Frame(self, bg=PANEL)
        vbox.pack(fill="x", padx=16)
        self.engine = tk.StringVar(value=str(self.cfg.get("voice_engine", "windows")))
        for value, label in (("windows", "أصوات ويندوز"), ("api", "صوت من الـAPI"), ("off", "من غير صوت")):
            tk.Radiobutton(
                vbox, text=shape(label), value=value, variable=self.engine, bg=PANEL, fg=FG,
                selectcolor=PANEL, activebackground=PANEL, activeforeground=FG, font=FONT_UI,
                anchor="e", highlightthickness=0, command=self._engine_changed,
            ).pack(fill="x", padx=12)

        self.voices = voice_mod.list_windows_voices()
        names = [f"{v['name']} — {v['culture']}" for v in self.voices]
        vrow = tk.Frame(vbox, bg=PANEL)
        vrow.pack(fill="x", padx=12, pady=4)
        tk.Label(vrow, text=shape("صوت ويندوز:"), bg=PANEL, fg=MUTED, font=FONT_UI).pack(side="right")
        self.voice_combo = ttk.Combobox(vrow, values=names, state="readonly", width=38)
        self.voice_combo.pack(side="right", padx=8)
        current = str(self.cfg.get("voice_name", ""))
        idx = next((i for i, v in enumerate(self.voices) if v["name"] == current), None)
        if idx is not None:
            self.voice_combo.current(idx)

        self.no_arabic_lbl = tk.Label(
            vbox, text="", bg=PANEL, fg=WARN_C, font=FONT_UI, anchor="e", justify="right", wraplength=540
        )
        self.no_arabic_lbl.pack(fill="x", padx=12)
        if not voice_mod.arabic_voice_name(self.voices):
            self.no_arabic_lbl.config(
                text=shape(
                    "مفيش صوت عربي متسطّب على الجهاز. سطّب صوت عربي من إعدادات ويندوز "
                    "(الوقت واللغة ← الكلام ← إضافة أصوات) عشان رفيق ينطق العربي صح. "
                    "لو اخترت صوت إنجليزي، هينطق الإنجليزي بس."
                )
            )

        self.force_en = tk.BooleanVar(value=bool(self.cfg.get("voice_force_english", False)))
        tk.Checkbutton(
            vbox, text=shape("اسمح بالرد بصوت إنجليزي لو مفيش صوت عربي"), variable=self.force_en,
            bg=PANEL, fg=FG, selectcolor=PANEL, activebackground=PANEL, activeforeground=FG,
            font=FONT_UI, anchor="e", highlightthickness=0,
        ).pack(fill="x", padx=12)

        rrow = tk.Frame(vbox, bg=PANEL)
        rrow.pack(fill="x", padx=12, pady=4)
        tk.Label(rrow, text=shape("سرعة الكلام:"), bg=PANEL, fg=MUTED, font=FONT_UI).pack(side="right")
        self.rate = tk.IntVar(value=int(self.cfg.get("voice_rate", 0) or 0))
        tk.Scale(
            rrow, from_=-10, to=10, orient="horizontal", variable=self.rate, bg=PANEL, fg=FG,
            highlightthickness=0, troughcolor="#0b1220", length=220, showvalue=True,
        ).pack(side="right", padx=8)
        self.app._button(rrow, "اسمع عينة", self.preview, PANEL, width=12).pack(side="left")

        arow = tk.Frame(vbox, bg=PANEL)
        arow.pack(fill="x", padx=12, pady=(4, 10))
        tk.Label(arow, text=shape("صوت الـAPI:"), bg=PANEL, fg=MUTED, font=FONT_UI).pack(side="right")
        self.tts_voice = self._inline_field(arow, self.cfg.get("tts_voice", "alloy"), 12)
        tk.Label(arow, text=shape("الموديل:"), bg=PANEL, fg=MUTED, font=FONT_UI).pack(side="right", padx=(10, 2))
        self.tts_model = self._inline_field(arow, self.cfg.get("tts_model", "tts-1"), 12)
        tk.Label(arow, text=shape("السرعة:"), bg=PANEL, fg=MUTED, font=FONT_UI).pack(side="right", padx=(10, 2))
        self.tts_speed = self._inline_field(arow, str(self.cfg.get("tts_speed", 1.0)), 6)

        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=12)
        self.app._button(foot, "فحص القدرات", self.app.open_caps, PANEL, width=14).pack(side="left", padx=(0, 8))
        self.app._button(foot, "سجل التشخيص", self.app.open_diag, PANEL, width=14).pack(side="left")
        self.app._button(foot, "حفظ", self.save, OK_C, width=12).pack(side="right")
        self.app._button(foot, "إلغاء", self.destroy, PANEL, width=12).pack(side="right", padx=8)
        self._init_provider()
        self._engine_changed()

    def _field(self, parent, label, value, secret=False):
        row = tk.Frame(parent, bg=PANEL)
        row.pack(fill="x", padx=12, pady=5)
        tk.Label(row, text=shape(label), bg=PANEL, fg=MUTED, font=FONT_UI, width=22, anchor="e").pack(side="right")
        entry = tk.Entry(row, bg="#0b1220", fg=FG, relief="flat", insertbackground=FG, font=FONT_UI)
        if secret:
            entry.config(show="•")
        entry.insert(0, value)
        entry.pack(side="right", fill="x", expand=True, padx=8, ipady=4)
        attach_paste(entry)
        if secret:
            hidden = {"on": True}

            def toggle(_e=None):
                hidden["on"] = not hidden["on"]
                entry.config(show="•" if hidden["on"] else "")
                show_btn.config(text=shape("اظهار" if hidden["on"] else "اخفاء"))
                return "break"

            show_btn = tk.Button(
                row, text=shape("اظهار"), command=toggle, bg=PANEL, fg=FG, relief="flat",
                activebackground=PANEL, activeforeground=ACCENT, font=FONT_UI, cursor="hand2",
                highlightthickness=0, bd=0, padx=8,
            )
            show_btn.pack(side="left", padx=(2, 0))
            entry.bind("<Control-h>", toggle)
        paste_btn = tk.Button(
            row, text=shape("لصق"), command=lambda: paste_into(entry), bg=PANEL, fg=FG, relief="flat",
            activebackground=PANEL, activeforeground=ACCENT, font=FONT_UI, cursor="hand2",
            highlightthickness=0, bd=0, padx=8,
        )
        paste_btn.pack(side="left", padx=(2, 0))
        return entry

    def _inline_field(self, parent, value, width):
        entry = tk.Entry(parent, bg="#0b1220", fg=FG, relief="flat", insertbackground=FG, font=FONT_UI, width=width)
        entry.insert(0, str(value))
        entry.pack(side="right", padx=4, ipady=3)
        return entry

    def _init_provider(self) -> None:
        pid = str(self.cfg.get("provider") or providers.guess_id(self.cfg.get("base_url", "")))
        if pid not in self.provider_ids:
            pid = providers.guess_id(self.cfg.get("base_url", ""))
        self.provider.current(self.provider_ids.index(pid))
        self._provider_changed(reset_model=False)

    def _current_provider(self) -> str:
        idx = self.provider.current()
        if 0 <= idx < len(self.provider_ids):
            return self.provider_ids[idx]
        return "openai"

    def _provider_changed(self, reset_model: bool = True) -> None:
        pid = self._current_provider()
        info = providers.by_id(pid)
        try:
            self.base_url.config(state="normal")
        except Exception:
            pass
        if pid != "custom" and info["base_url"]:
            self.base_url.delete(0, "end")
            self.base_url.insert(0, info["base_url"])
            try:
                self.base_url.config(state="readonly")
            except Exception:
                pass
        elif not self.base_url.get():
            self.base_url.insert(0, self.cfg.get("base_url", ""))
        models = providers.fallback_models(pid)
        self.model["values"] = models
        if not reset_model and self.cfg.get("model"):
            self.model.set(self.cfg["model"])
        elif models:
            self.model.set(models[0])
        else:
            self.model.set(self.cfg.get("model", "") if not reset_model else "")
        hint = (
            "دي القايمة الاحتياطية. دوس «جيب الموديلات» تجيب المتاح على حسابك."
            if models
            else "أكتب اسم الموديل بنفسك، أو دوس «جيب الموديلات»."
        )
        self.model_hint.config(text=shape(hint), fg=MUTED)

    def fetch_models(self) -> None:
        cfg = self._collect()
        self.fetch_btn.config(state="disabled")
        self.model_hint.config(text=shape("بجيب الموديلات…"), fg=MUTED)

        def work():
            try:
                models = providers.fetch_models(cfg["base_url"], cfg["api_key"])
                self.after(0, lambda: self._models_done(models, ""))
            except providers.ProviderError as exc:
                self.after(0, lambda: self._models_done([], str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.after(0, lambda: self._models_done([], f"خطأ غير متوقع: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _models_done(self, models: list, error: str) -> None:
        self.fetch_btn.config(state="normal")
        if models:
            self.model["values"] = models
            current = self.model.get()
            self.model.set(current if current in models else models[0])
            self.model_hint.config(text=shape(f"جبت {len(models)} موديل من المزوّد."), fg=OK_C)
        else:
            self.model_hint.config(text=shape(f"{error} — القايمة الاحتياطية شغالة."), fg=WARN_C)

    def _engine_changed(self) -> None:
        state = "readonly" if self.engine.get() == "windows" else "disabled"
        try:
            self.voice_combo.config(state=state)
        except Exception:
            pass

    def _collect(self) -> dict:
        cfg = dict(self.cfg)
        cfg["provider"] = self._current_provider()
        cfg["base_url"] = (
            sanitize_value(self.base_url.get())
            or providers.by_id(cfg["provider"])["base_url"]
            or config.DEFAULTS["base_url"]
        )
        cfg["api_key"] = sanitize_value(self.api_key.get())
        cfg["model"] = sanitize_value(self.model.get() or "")
        cfg["vision"] = bool(self.vision.get())
        cfg["ask_before_send"] = False
        cfg["voice_engine"] = self.engine.get()
        idx = self.voice_combo.current()
        if 0 <= idx < len(self.voices):
            cfg["voice_name"] = self.voices[idx]["name"]
        cfg["voice_force_english"] = bool(self.force_en.get())
        cfg["voice_rate"] = int(self.rate.get())
        cfg["tts_model"] = self.tts_model.get().strip() or "tts-1"
        cfg["tts_voice"] = self.tts_voice.get().strip() or "alloy"
        try:
            cfg["tts_speed"] = float(self.tts_speed.get())
        except ValueError:
            cfg["tts_speed"] = 1.0
        return cfg

    def test_connection(self) -> None:
        cfg = self._collect()
        self.test_lbl.config(text=shape("بختبر…"), fg=MUTED)
        self.test_btn.config(state="disabled")

        def work():
            try:
                client = LLMClient(cfg)
                msg = client.chat([{"role": "user", "content": "رد بكلمة واحدة: تمام"}])
                text = (msg.get("content") or "").strip()[:60]
                out = ("ok", f"الاتصال شغال. الموديل رد: {text or 'بدون نص'}")
            except LLMError as exc:
                out = ("err", str(exc))
            except Exception as exc:  # noqa: BLE001
                out = ("err", f"خطأ غير متوقع: {exc}")
            self.after(0, lambda: self._test_done(*out))

        threading.Thread(target=work, daemon=True).start()

    def _test_done(self, kind: str, text: str) -> None:
        self.test_btn.config(state="normal")
        self.test_lbl.config(text=shape(text), fg=OK_C if kind == "ok" else ERR_C)

    def preview(self) -> None:
        cfg = self._collect()
        self.test_lbl.config(text=shape("بسمعك العينة…"), fg=MUTED)

        def work():
            note = voice_mod.preview_voice(cfg)
            self.after(0, lambda: self.test_lbl.config(text=shape(note), fg=MUTED))

        threading.Thread(target=work, daemon=True).start()

    def save(self) -> None:
        cfg = self._collect()
        if not cfg["api_key"]:
            messagebox.showwarning("رفيق", shape("مفتاح الـAPI مطلوب."), parent=self)
            return
        if not cfg["model"]:
            messagebox.showwarning("رفيق", shape("اختار موديل من القايمة أو دوس «جيب الموديلات»."), parent=self)
            return
        config.save(cfg)
        self.app.cfg.clear()
        self.app.cfg.update(config.load())
        self.app.voice.update(self.app.cfg)
        threading.Thread(target=preconnect, args=(self.app.cfg,), daemon=True).start()
        self.app._refresh_header()
        self.app._set_status("الإعدادات اتحفظت.")
        self.destroy()


class CapabilitiesDialog(tk.Toplevel):
    """شاشة «فحص القدرات»: كل أداة، طريقة تأكيدها، آخر نتيجة، فحص ذاتي، وسيناريوهات."""

    SCENARIOS = (
        ("١. افتح برنامج واكتب فيه", "افتح المفكرة واكتب فيه: تجربة رفيق"),
        ("٢. دوّر على ملف", "دور على ملف اسمه تقرير في التنزيلات"),
        ("٣. شغّل لينك", "شغل لينك https://example.com"),
        ("٤. اقرا الشاشة", "اقرا الشاشة وقولي إيه اللي مفتوح"),
        ("٥. اكتب في النافذة النشطة", "اكتب في النافذة النشطة: تجربة رفيق"),
    )

    def __init__(self, app: RafiqApp) -> None:
        super().__init__(app.root)
        self.app = app
        self.store = capabilities.CapabilityStore()
        self.title("فحص القدرات")
        self.configure(bg=BG)
        # ارتفاع مناسب لشاشات 768 (اللابتوبات الصغيرة) عشان زرار «انسخ اللوج» يبان
        self.geometry("900x660")
        self.transient(app.root)
        self._q: queue.Queue = queue.Queue()
        self._running = False

        tk.Label(self, text=shape("فحص القدرات"), font=FONT_TITLE, bg=BG, fg=FG, anchor="e").pack(
            fill="x", padx=16, pady=(12, 2)
        )
        tk.Label(
            self,
            text=shape("كل أداة، طريقة تأكيد نتيجتها، وآخر نتيجة. «مش متجربة» يعني محتاجة تجربة حقيقية على شاشتك."),
            font=FONT_UI, bg=BG, fg=MUTED, anchor="e", justify="right", wraplength=700,
        ).pack(fill="x", padx=16)

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=16, pady=8)
        self.run_btn = app._button(top, "افحص الآن", self.run_self_check, ACCENT, width=14)
        self.run_btn.pack(side="right")
        self.summary = tk.Label(top, text="", font=FONT_UI, bg=BG, fg=FG, anchor="e", justify="right")
        self.summary.pack(side="right", padx=10, fill="x", expand=True)

        # الأزرار والسيناريوهات بتتحجز من تحت الأول، والقايمة بتاخد اللي فاضل
        foot = tk.Frame(self, bg=BG)
        foot.pack(side="bottom", fill="x", padx=16, pady=8)
        app._button(foot, "انسخ اللوج", self.copy_log, OK_C, width=14).pack(side="right")
        app._button(foot, "تحديث", self.refresh, PANEL, width=10).pack(side="right", padx=8)
        app._button(foot, "إغلاق", self.destroy, PANEL, width=10).pack(side="left")
        self.note = tk.Label(self, text="", font=FONT_UI, bg=BG, fg=MUTED, anchor="e")
        self.note.pack(side="bottom", fill="x", padx=16)

        scen = tk.Frame(self, bg=BG)
        scen.pack(side="bottom", fill="x", padx=16, pady=(4, 0))
        tk.Label(scen, text=shape("سيناريوهات جاهزة"), font=("Segoe UI", 11, "bold"), bg=BG, fg=FG, anchor="e").pack(
            fill="x"
        )
        grid = tk.Frame(scen, bg=BG)
        grid.pack(fill="x", pady=2)
        for index, (label, prompt) in enumerate(self.SCENARIOS):
            btn = tk.Button(
                grid, text=shape(label), command=lambda p=prompt: self._run_scenario(p),
                bg=PANEL, fg=FG, font=FONT_UI, relief="flat", padx=8, pady=3, cursor="hand2",
                activebackground=ACCENT, activeforeground="white", anchor="e", justify="right",
            )
            btn.grid(row=index // 2, column=index % 2, sticky="ew", padx=2, pady=2)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=16, pady=4)
        self.text = tk.Text(
            wrap, wrap="word", bg=PANEL, fg=FG, font=("Segoe UI", 10), relief="flat",
            padx=12, pady=10, spacing3=4, height=8,
        )
        sb = ttk.Scrollbar(wrap, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set, state="disabled")
        sb.pack(side="left", fill="y")
        self.text.pack(side="right", fill="both", expand=True)
        self.text.tag_configure("name", foreground=FG, font=("Segoe UI", 10, "bold"), justify="right")
        self.text.tag_configure("how", foreground=MUTED, justify="right")
        self.text.tag_configure("ok", foreground=OK_C, justify="right")
        self.text.tag_configure("err", foreground=ERR_C, justify="right")
        self.text.tag_configure("idle", foreground=MUTED, justify="right")
        self.text.tag_configure("head", foreground=FG, font=("Segoe UI", 11, "bold"), justify="right")

        self.refresh()
        self.after(150, self._pump)

    # ------------------------------ العرض ------------------------------
    def refresh(self) -> None:
        caps = capabilities.all_caps()
        ok = fail = untested = 0
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for cap in caps:
            entry = self.store.get(cap.id)
            if not entry:
                untested += 1
                tag = "idle"
            elif entry.get("ok"):
                ok += 1
                tag = "ok"
            else:
                fail += 1
                tag = "err"
            self.text.insert("end", shape(cap.label) + "\n", "name")
            self.text.insert("end", shape("التأكيد: " + cap.how) + "\n", "how")
            self.text.insert("end", shape(self.store.line_ar(entry, cap.kind)) + "\n", tag)
        self.text.configure(state="disabled")
        self.summary.config(
            text=shape(
                f"نجحت {ok} · فشلت {fail} · مش متجربة {untested} (إجمالي {len(caps)} قدرة)"
            )
        )

    # ------------------------------ الفحص ------------------------------
    def run_self_check(self) -> None:
        if self._running:
            return
        self._running = True
        self.run_btn.config(state="disabled")
        self.summary.config(text=shape("بيفحص… (بيفتح المفكرة ويكتب فيها ويقفلها)"))
        self.note.config(text="")
        cfg = dict(self.app.cfg)

        def progress(cap_id: str, ok: bool, ms: int, err: str) -> None:
            self._q.put(("item", cap_id, ok, ms, err))

        def work() -> None:
            try:
                ok_count, fail_count = capabilities.run_self_check(cfg, self.store, progress)
                self._q.put(("done", ok_count, fail_count, ""))
            except Exception as exc:  # noqa: BLE001
                self._q.put(("done", 0, 0, str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _pump(self) -> None:
        try:
            while True:
                item = self._q.get_nowait()
                if item[0] == "item":
                    self.refresh()
                elif item[0] == "done":
                    self._running = False
                    self.run_btn.config(state="normal")
                    self.refresh()
                    if item[3]:
                        self.note.config(text=shape(f"الفحص وقع: {item[3]}"), fg=ERR_C)
                    else:
                        self.note.config(
                            text=shape(f"خلص الفحص: نجح {item[1]} وفشل {item[2]}."), fg=MUTED
                        )
        except queue.Empty:
            pass
        try:
            if self.winfo_exists():
                self.after(150, self._pump)
        except Exception:
            pass

    def _run_scenario(self, prompt: str) -> None:
        self.app.run_prompt(prompt)
        self.app.root.lift()
        self.app._set_status("شغّلت السيناريو: " + prompt)

    # ------------------------------ اللوج ------------------------------
    def log_text(self) -> str:
        lines = ["== قدرات رفيق =="]
        for cap in capabilities.all_caps():
            entry = self.store.get(cap.id)
            status = self.store.status_ar(entry)
            if entry and not entry.get("ok"):
                status += f" ({entry.get('err', '')})"
            lines.append(f"- {cap.label}: {status}")
        lines.append("")
        lines.append("== آخر ٨٠ حركة ==")
        for row in self.app.log.recent(80):
            lines.append(
                f"{row.get('time', '')} {row.get('status', '')} {row.get('tool', '')}: "
                f"{str(row.get('detail', '')).replace(chr(10), ' ')[:160]}"
            )
        lines.append("")
        lines.append("== تشخيص الموديل ==")
        for row in self.app.diag.tail():
            lines.append(
                f"{row.get('time', '')} | {row.get('model', '')} | {row.get('status')} | "
                f"{row.get('kind', '')} | {row.get('snippet', '')}"
            )
        return "\n".join(lines)

    def copy_log(self) -> None:
        text = self.log_text()
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.note.config(text=shape(f"اللوج اتنسخ ({len(text)} حرف) — ابعته لمحمد."), fg=OK_C)
        except Exception as exc:  # noqa: BLE001
            self.note.config(text=shape(f"مش قادر أنسخ: {exc}"), fg=ERR_C)


def smoke(png_main: str, png_caps: str, report_path: str) -> int:
    """فحص واجهة بدون تفاعل: يصوّر الشاشة الرئيسية وشاشة فحص القدرات (بيتشغل في الـCI)."""
    import os as _os
    import threading as _threading
    import time as _time
    import traceback

    def _watchdog() -> None:
        _time.sleep(120)
        print("ui-smoke watchdog: forcing exit")
        _os._exit(3)

    _threading.Thread(target=_watchdog, daemon=True).start()

    lines: list = []
    ok = True
    root = None
    try:
        root = tk.Tk()
        root.geometry("960x700+0+0")
        app = RafiqApp(root, first_run_check=False)
        for child in list(root.winfo_children()):
            if isinstance(child, tk.Toplevel):
                child.destroy()
        for _ in range(25):
            root.update()
            _time.sleep(0.04)
        lines.append(f"arabic_libs: {arabic_mod.libraries_ok()}")
        lines.extend(textui.report_lines())
        lines.append(f"display_sample_hex: {shape('فحص القدرات').encode('unicode_escape').decode()}")
        try:
            from PIL import ImageGrab

            ImageGrab.grab().save(png_main)
            lines.append("main_shot: ok")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"main_shot_failed: {type(exc).__name__}: {exc}")

        dialog = CapabilitiesDialog(app)
        dialog.geometry("900x660+0+0")
        dialog.lift()
        for _ in range(25):
            root.update()
            _time.sleep(0.04)
        try:
            from PIL import ImageGrab

            ImageGrab.grab().save(png_caps)
            lines.append("caps_shot: ok")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"caps_shot_failed: {type(exc).__name__}: {exc}")
        rows = len(capabilities.all_caps())
        lines.append(f"caps_rows: {rows}")
        lines.append(f"dialog_size: {dialog.winfo_width()}x{dialog.winfo_height()}")
        lines.append(f"scenarios: {len(dialog.SCENARIOS)}")
        lines.append(f"summary: {dialog.summary.cget('text').encode('unicode_escape').decode()}")
        lines.append(f"rows_rendered: {dialog.text.index('end-1c')}")
        lines.append(f"log_chars: {len(dialog.log_text())}")
        lines.append(f"ui_smoke: {'ok' if ok and rows >= 20 else 'broken'}")
    except Exception:  # noqa: BLE001
        ok = False
        lines.append("ui_smoke: broken")
        lines.append("traceback:")
        lines.extend(traceback.format_exc().splitlines())
    try:
        if root is not None:
            root.destroy()
    except Exception:
        pass
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    _os._exit(0 if ok else 1)


def text_probe(png_path: str, report_path: str) -> int:
    """تجربة مضبوطة: نفس الجملة في Label وButton، مرة بعد display() ومرة من غيرها.

    الغرض: نعرف بأنهي طريقة كل widget بيرسم بيها العربي — بالصورة مش بالتخمين.
    """
    import time as _time

    from .arabic import display as _display

    textui.install()
    samples = [
        "٢. دوّر على ملف",
        "● مش متجربة — دوس «افحص الآن»",
        "التأكيد: قراءة الوقت (قراءة مباشرة)",
    ]
    root = tk.Tk()
    root.geometry("900x520+0+0")
    root.configure(bg=BG)
    lines = []
    for sample in samples:
        for kind in ("label", "button"):
            for mode in ("display", "raw", "raw+rlm"):
                row = tk.Frame(root, bg=BG)
                row.pack(fill="x", padx=10, pady=2)
                tk.Label(row, text=f"{kind}/{mode}:", font=("Consolas", 9), bg=BG, fg=MUTED, width=16,
                         anchor="w").pack(side="left")
                if kind == "label":
                    widget = tk.Label(row, font=FONT_CHAT, bg=PANEL, fg=FG, anchor="e", padx=6, pady=3)
                else:
                    widget = tk.Button(row, font=FONT_UI, bg=PANEL, fg=FG, relief="flat", padx=6, pady=3)
                widget.pack(side="right", fill="x", expand=True)
                if mode == "display":
                    value = _display(sample)
                elif mode == "raw+rlm":
                    value = "\u200f" + sample
                else:
                    value = sample
                widget.tk.call(widget._w, "configure", "-text", value)
                lines.append(f"{kind}/{mode}: orig={sample[:30]!r} shown_hex={value[:60].encode('unicode_escape').decode()}")
    for _ in range(30):
        root.update()
        _time.sleep(0.03)
    try:
        from PIL import ImageGrab

        ImageGrab.grab().save(png_path)
        lines.append("probe_shot: ok")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"probe_shot_failed: {type(exc).__name__}: {exc}")
    try:
        root.destroy()
    except Exception:
        pass
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    import os as _os

    _os._exit(0)

def launch() -> int:
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except Exception:
        pass
    RafiqApp(root)
    root.mainloop()
    return 0
