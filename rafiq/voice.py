"""الصوت: أصوات ويندوز (SAPI) أو صوت من مزود عبر API، مع رجوع تلقائي لويندوز.

كل حاجة صوتية هنا عشان إدخال الصوت (ميكروفون) يبقى ملف تالت بعدين.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")

_PS_SPEAK = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $env:RAFIQ_VOICE
if ($v) { try { $s.SelectVoice($v) } catch {} }
$r = 0
[void][int]::TryParse($env:RAFIQ_RATE, [ref]$r)
$s.Rate = $r
$text = Get-Content -LiteralPath $env:RAFIQ_TEXT_FILE -Raw -Encoding UTF8
$s.Speak($text)
"""

_PS_LIST = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
foreach ($v in $s.GetInstalledVoices()) {
  if ($v.Enabled) { Write-Output ($v.VoiceInfo.Name + "|" + $v.VoiceInfo.Culture.Name) }
}
"""


def has_arabic(text: str) -> bool:
    return bool(ARABIC_RE.search(text or ""))


def _is_windows() -> bool:
    return os.name == "nt"


def _powershell(script: str, env: dict, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env={**os.environ, **env},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def list_windows_voices() -> list:
    """قايمة أصوات ويندوز المتاحة: [{'name','culture','arabic'}]."""
    if not _is_windows():
        return []
    try:
        out = _powershell(_PS_LIST, {}, timeout=30).stdout or ""
    except Exception:
        return []
    voices = []
    for line in out.splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        name, culture = line.split("|", 1)
        voices.append(
            {"name": name.strip(), "culture": culture.strip(), "arabic": culture.strip().lower().startswith("ar")}
        )
    return voices


def arabic_voice_name(voices: list) -> str:
    for v in voices:
        if v.get("arabic"):
            return v["name"]
    return ""


class Voice:
    """بينطق النص حسب إعدادات المستخدم."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._last_status = ""
        self._warned_no_arabic = False

    def update(self, cfg: dict) -> None:
        self.cfg = cfg

    @property
    def muted(self) -> bool:
        return bool(self.cfg.get("muted", False))

    def status_note(self) -> str:
        return self._last_status

    def say(self, text: str, preview: bool = False) -> str:
        """ينطق النص في الخلفية. يرجع وصف الحالة اللي بيتعرض في الواجهة."""
        text = (text or "").strip()
        if not text:
            return ""
        engine = str(self.cfg.get("voice_engine", "windows"))
        if engine == "off" and not preview:
            return "الصوت مقفول من الإعدادات."
        if self.muted and not preview:
            return "الصوت مكتوم."
        if engine == "api":
            status = self._say_api(text)
            if status == "ok":
                return "الصوت من الـAPI."
            self._last_status = f"صوت الـAPI مش متاح ({status}) — استخدمت صوت ويندوز."
            status = self._say_windows(text)
            return self._last_status if status != "ok" else self._last_status
        return self._say_windows(text)

    # ----------------------------- ويندوز -----------------------------
    def _say_windows(self, text: str) -> str:
        if not _is_windows():
            self._last_status = "أصوات ويندوز متاحة على ويندوز بس."
            return self._last_status
        voices = list_windows_voices()
        chosen = str(self.cfg.get("voice_name", "")).strip()
        culture = ""
        for v in voices:
            if v["name"] == chosen:
                culture = v["culture"]
                break
        if not chosen and voices:
            chosen = arabic_voice_name(voices) or voices[0]["name"]
            culture = next((v["culture"] for v in voices if v["name"] == chosen), "")

        if has_arabic(text) and culture and not culture.lower().startswith("ar"):
            if not bool(self.cfg.get("voice_force_english", False)):
                self._last_status = (
                    "مفيش صوت عربي متسطّب على الجهاز، فمقدرتش أنطق الرد العربي. "
                    "سطّب صوت عربي من إعدادات ويندوز (الوقت واللغة ← الكلام)."
                )
                self._warned_no_arabic = True
                return self._last_status

        tmp = Path(tempfile.gettempdir()) / "rafiq-speak.txt"
        try:
            tmp.write_text(text, encoding="utf-8")
        except Exception as exc:
            self._last_status = f"مش قادر أكتب نص الصوت: {exc}"
            return self._last_status

        self.stop()
        env = {
            "RAFIQ_TEXT_FILE": str(tmp),
            "RAFIQ_VOICE": chosen,
            "RAFIQ_RATE": str(int(self.cfg.get("voice_rate", 0) or 0)),
        }
        try:
            with self._lock:
                self._proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_SPEAK],
                    env={**os.environ, **env},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except Exception as exc:
            self._last_status = f"تعذر تشغيل الصوت: {exc}"
            return self._last_status
        self._last_status = "الصوت من ويندوز."
        return self._last_status

    # ------------------------------- API -------------------------------
    def _say_api(self, text: str) -> str:
        cfg = self.cfg
        base = str(cfg.get("base_url", "")).rstrip("/")
        key = str(cfg.get("api_key", ""))
        if not base or not key:
            return "مفيش مفتاح API"
        url = base + "/audio/speech"
        payload = {
            "model": cfg.get("tts_model", "tts-1"),
            "input": text,
            "voice": cfg.get("tts_voice", "alloy"),
            "speed": float(cfg.get("tts_speed", 1.0) or 1.0),
            "response_format": "wav",
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                audio = resp.read()
        except urllib.error.HTTPError as exc:
            return f"خطأ {exc.code}"
        except Exception as exc:
            return str(exc)[:80]
        if not audio or audio[:4] != b"RIFF":
            return "الرد مش ملف صوت"
        path = Path(tempfile.gettempdir()) / "rafiq-tts.wav"
        path.write_bytes(audio)
        self.stop()
        try:
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception as exc:
            return f"تعذر تشغيل الصوت: {exc}"
        return "ok"

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        if _is_windows():
            try:
                import winsound

                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass


def preview_voice(cfg: dict, text: str | None = None) -> str:
    """عينة قصيرة لزرار «اسمع عينة» في الإعدادات."""
    voice = Voice(cfg)
    sample = text or "أهلاً محمد، أنا رفيق. جاهز أنفذ اللي تقوله على الجهاز."
    return voice.say(sample, preview=True)


if __name__ == "__main__":  # pragma: no cover - تشخيص سريع
    print(json.dumps(list_windows_voices(), ensure_ascii=False, indent=2))
    print(sys.version)
