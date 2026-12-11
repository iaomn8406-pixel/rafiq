"""طبقة الموديل: أي مزود متوافق مع OpenAI (base_url + api_key + model)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request


class LLMError(Exception):
    """خطأ في الاتصال بالموديل، برسالة عربية مفهومة."""


class LLMClient:
    def __init__(self, cfg: dict) -> None:
        self.base_url = str(cfg.get("base_url", "")).rstrip("/")
        self.api_key = str(cfg.get("api_key", ""))
        self.model = str(cfg.get("model", ""))
        self.temperature = float(cfg.get("temperature", 0.2))
        self.timeout = int(cfg.get("request_timeout", 120))

    @property
    def endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def chat(self, messages: list, tools: list | None = None) -> dict:
        """يبعت المحادثة ويرجع message من الموديل (نص أو tool_calls)."""
        if not self.api_key:
            raise LLMError("مفيش مفتاح API. افتح الإعدادات وحط المفتاح الأول.")
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:600]
            except Exception:
                pass
            raise LLMError(_http_message(exc.code, body)) from exc
        except urllib.error.URLError as exc:
            raise LLMError(
                f"مش قادر أوصل للمزود ({self.base_url}). اتأكد من الإنترنت ومن عنوان base_url.\n{exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise LLMError("المزود اتأخر في الرد. جرب تاني أو زوّد request_timeout.") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError("رد المزود مش JSON صالح. اتأكد إن base_url صح.") from exc

        if isinstance(data, dict) and data.get("error"):
            msg = data["error"]
            if isinstance(msg, dict):
                msg = msg.get("message", "")
            raise LLMError(f"المزود رفض الطلب: {msg}")

        try:
            return data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("رد المزود مفيهوش choices. اتأكد إن المزود متوافق مع OpenAI.") from exc


def _http_message(code: int, body: str) -> str:
    if code == 401:
        return "المفتاح غلط أو منتهي (401). راجع المفتاح في الإعدادات."
    if code == 403:
        return f"المزود رفض الوصول (403). يمكن المفتاح مش مسموح له بالموديل ده.\n{body}"
    if code == 404:
        return f"العنوان أو الموديل مش موجود (404). راجع base_url واسم الموديل.\n{body}"
    if code == 429:
        return "تجاوزت حد الاستخدام أو الرصيد (429). استنى شوية أو راجع حسابك عند المزود."
    if code >= 500:
        return f"المزود عنده مشكلة مؤقتة ({code}). جرب تاني بعد شوية.\n{body}"
    return f"المزود رجّع خطأ {code}.\n{body}"


def image_message(text: str, image_data_url: str) -> dict:
    """رسالة user فيها نص + صورة (للموديلات اللي بتشوف)."""
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ],
    }
