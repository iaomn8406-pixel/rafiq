"""قايمة المزوّدين المتوافقين مع OpenAI: العنوان الجاهز + موديلات احتياطية + جلب الموديلات."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

PROVIDERS = [
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1", "o4-mini"],
    },
    {
        "id": "gemini",
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "models": [
            "openai/gpt-4o-mini",
            "google/gemini-2.0-flash-001",
            "anthropic/claude-3.5-sonnet",
            "meta-llama/llama-3.3-70b-instruct",
        ],
    },
    {
        "id": "groq",
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "openai/gpt-oss-20b"],
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    {
        "id": "mistral",
        "label": "Mistral",
        "base_url": "https://api.mistral.ai/v1",
        "models": ["mistral-large-latest", "mistral-small-latest", "open-mistral-nemo"],
    },
    {
        "id": "together",
        "label": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "models": [
            "meta-llama/Llama-3.3-70B-Instruct-Turbo",
            "Qwen/Qwen2.5-72B-Instruct-Turbo",
            "mistralai/Mixtral-8x7B-Instruct-v0.1",
        ],
    },
    {
        "id": "ollama",
        "label": "مزوّد محلي (Ollama)",
        "base_url": "http://localhost:11434/v1",
        "models": ["llama3.1", "qwen2.5", "mistral", "gemma2"],
    },
    {
        "id": "custom",
        "label": "مخصص (أكتب العنوان بنفسي)",
        "base_url": "",
        "models": [],
    },
]


class ProviderError(Exception):
    """خطأ في جلب الموديلات، برسالة عربية."""


def by_id(provider_id: str) -> dict:
    for p in PROVIDERS:
        if p["id"] == provider_id:
            return p
    return PROVIDERS[0]


def guess_id(base_url: str) -> str:
    """يعرف المزوّد من العنوان المحفوظ (لو المستخدم جمّد إعدادات قديمة)."""
    url = (base_url or "").rstrip("/").lower()
    for p in PROVIDERS:
        if p["base_url"] and p["base_url"].rstrip("/").lower() == url:
            return p["id"]
    return "custom" if url else PROVIDERS[0]["id"]


def fallback_models(provider_id: str) -> list:
    return list(by_id(provider_id).get("models") or [])


def fetch_models(base_url: str, api_key: str, timeout: int = 20) -> list:
    """يقرأ /models من المزود ويرجع أسماء الموديلات مرتبة."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise ProviderError("العنوان فاضي. اختار مزوّد أو أكتب العنوان في وضع «مخصص».")
    if base.endswith("/models"):
        url = base
    else:
        url = base + "/models"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ProviderError("المفتاح مرفوض (401). اتأكد إن المفتاح صح وإنه لنفس المزوّد.") from exc
        if exc.code == 404:
            raise ProviderError("المزود مش عنده قايمة موديلات على /models. استخدم القايمة الاحتياطية.") from exc
        raise ProviderError(f"المزود رجّع خطأ {exc.code} وقت جلب الموديلات.") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"مش قادر أوصل للمزود: {exc.reason}") from exc
    except TimeoutError as exc:
        raise ProviderError("المزود اتأخر في الرد. جرب تاني.") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProviderError("رد المزود مش JSON صالح.") from exc

    items = data.get("data") if isinstance(data, dict) else data
    if isinstance(data, dict) and items is None:
        items = data.get("models")
    models = []
    for item in items or []:
        if isinstance(item, str):
            models.append(item)
        elif isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
            if name:
                models.append(str(name))
    models = sorted({m for m in models if m})
    if not models:
        raise ProviderError("المزود رجّع قايمة فاضية. استخدم القايمة الاحتياطية.")
    return models
