"""إعدادات البرنامج: قراءة وكتابة ملف الإعدادات في مجلد المستخدم."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "InstinctPilot"
CONFIG_PATH = APP_DIR / "config.json"
LOG_DIR = APP_DIR / "logs"
SHOT_DIR = APP_DIR / "screenshots"

DEFAULTS = {
    "provider": "openai",
    "base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "vision": True,
    "temperature": 0.2,
    "max_steps": 2,
    "confirm_dangerous": False,
    "ask_before_send": False,
    "model_summary": False,
    "stream": True,
    "max_tokens": 512,
    "shell_timeout": 60,
    "request_timeout": 120,
    "max_retries": 2,
    "retry_backoff": 1.2,
    "parse_request": True,     # يفهم الجملة كلها الأول ويسأل سؤال واحد لو فيه جزء مش واضح
    "repeat_limit": 2,         # نفس الخطوة مش بتتكرر أكتر من كده
    # الصوت
    "voice_engine": "windows",   # windows | api | off
    "voice_name": "",
    "voice_rate": 0,
    "voice_force_english": False,
    "tts_model": "tts-1",
    "tts_voice": "alloy",
    "tts_speed": 1.0,
    "muted": False,
}


def ensure_dirs() -> None:
    for d in (APP_DIR, LOG_DIR, SHOT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load() -> dict:
    """يرجع الإعدادات، مع القيم الافتراضية لأي مفتاح ناقص."""
    cfg = dict(DEFAULTS)
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULTS})
    except Exception:
        # ملف تالف: منكمل بالقيم الافتراضية بدل ما البرنامج يقع
        pass
    return cfg


def save(cfg: dict) -> None:
    ensure_dirs()
    clean = {k: cfg.get(k, DEFAULTS[k]) for k in DEFAULTS}
    CONFIG_PATH.write_text(
        json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def is_configured(cfg: dict) -> bool:
    return bool(str(cfg.get("api_key", "")).strip()) and bool(str(cfg.get("model", "")).strip())


def masked_key(key: str) -> str:
    key = str(key or "")
    if len(key) <= 8:
        return "—" if not key else "*" * len(key)
    return f"{key[:4]}…{key[-4:]}"
