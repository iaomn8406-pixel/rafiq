"""طبقة الموديل: أي مزود متوافق مع OpenAI، مع إعادة محاولة ورسائل خطأ فيها السبب الحقيقي."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524}
TOOLS_HINTS = (
    "tool",
    "function",
    "tool_choice",
    "tools",
    "unsupported",
    "not support",
    "does not support",
    "invalid parameter",
    "unrecognized",
)


class LLMError(Exception):
    """خطأ في الموديل، مع نوعه عشان الوكيل يعرف يعمل إيه."""

    def __init__(self, message: str, *, kind: str = "error", status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retryable = retryable


class LLMClient:
    def __init__(self, cfg: dict, diag=None) -> None:
        self.base_url = str(cfg.get("base_url", "")).rstrip("/")
        self.api_key = str(cfg.get("api_key", ""))
        self.model = str(cfg.get("model", ""))
        self.temperature = float(cfg.get("temperature", 0.2))
        self.timeout = int(cfg.get("request_timeout", 120))
        self.max_retries = int(cfg.get("max_retries", 2))
        self.backoff = float(cfg.get("retry_backoff", 1.2))
        self.diag = diag

    @property
    def endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    # ------------------------------ العام ------------------------------
    def chat(self, messages: list, tools: list | None = None, retries: int | None = None) -> dict:
        """يبعت المحادثة ويرجع message، مع إعادة محاولة للأخطاء المؤقتة والرد الفاضي."""
        attempts = (self.max_retries if retries is None else retries) + 1
        last: LLMError | None = None
        for attempt in range(attempts):
            started = time.time()
            try:
                message = self._once(messages, tools)
            except LLMError as exc:
                last = exc
                self._record(exc.status, exc.kind, str(exc), attempt + 1, started)
                if not exc.retryable or attempt == attempts - 1:
                    raise
                time.sleep(self.backoff * (2**attempt))
                continue
            self._record(200, "ok", _snippet(message), attempt + 1, started)
            return message
        raise last or LLMError("فشل الطلب للموديل.")

    def _once(self, messages: list, tools: list | None) -> dict:
        if not self.api_key:
            raise LLMError("مفيش مفتاح API. افتح الإعدادات وحط المفتاح الأول.", kind="auth")
        payload = {"model": self.model, "messages": messages, "temperature": self.temperature}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            raise self._http_error(exc.code, body, bool(tools)) from exc
        except urllib.error.URLError as exc:
            raise LLMError(
                f"مش قادر أوصل للمزود ({self.base_url}). اتأكد من الإنترنت ومن عنوان المزود.\n{exc.reason}",
                kind="network",
                retryable=True,
            ) from exc
        except TimeoutError as exc:
            raise LLMError(
                "المزود اتأخر في الرد. جرب تاني أو زوّد request_timeout من الإعدادات.",
                kind="timeout",
                retryable=True,
            ) from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LLMError(
                "رد المزود مش JSON صالح. غالبًا عنوان المزود غلط أو الصفحة مش API.",
                kind="format",
            ) from exc

        if isinstance(data, dict) and data.get("error"):
            raise LLMError(f"المزود رفض الطلب: {_error_text(data['error'])}", kind="provider")

        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("رد المزود مفيهوش choices. اتأكد إن المزود متوافق مع OpenAI.", kind="format") from exc

        if not (message.get("content") or "").strip() and not message.get("tool_calls"):
            raise LLMError(
                "الموديل رجّع رد فاضي (من غير نص ومن غير أداة). أعدت المحاولة.",
                kind="empty",
                retryable=True,
            )
        return message

    def _http_error(self, code: int, body: str, sent_tools: bool) -> LLMError:
        detail = _error_text(_try_json(body))
        low = (body or "").lower()
        if sent_tools and code in (400, 404, 422, 501) and any(hint in low for hint in TOOLS_HINTS):
            return LLMError(
                "المزود ده مش بيدعم الأدوات (tool calling) بالشكل القياسي."
                + (f"\n{detail}" if detail else ""),
                kind="tools_unsupported",
                status=code,
            )
        if code == 401:
            return LLMError(
                "المفتاح غلط أو منتهي (401)." + (f"\n{detail}" if detail else ""), kind="auth", status=code
            )
        if code == 403:
            return LLMError(
                "المزود رفض الوصول (403). يمكن المفتاح مش مسموح له بالموديل ده."
                + (f"\n{detail}" if detail else ""),
                kind="auth",
                status=code,
            )
        if code == 404:
            return LLMError(
                "العنوان أو الموديل مش موجود (404). راجع عنوان المزود واسم الموديل."
                + (f"\n{detail}" if detail else ""),
                kind="not_found",
                status=code,
            )
        if code == 429:
            return LLMError(
                "تجاوزت حد الاستخدام أو الرصيد (429). استنى شوية أو راجع حسابك عند المزود."
                + (f"\n{detail}" if detail else ""),
                kind="rate_limit",
                status=code,
                retryable=True,
            )
        if code >= 500:
            return LLMError(
                f"المزود عنده مشكلة مؤقتة ({code}). جربت تاني." + (f"\n{detail}" if detail else ""),
                kind="server",
                status=code,
                retryable=True,
            )
        return LLMError(
            f"المزود رجّع خطأ {code}." + (f"\n{detail}" if detail else ""),
            kind="http",
            status=code,
            retryable=code in RETRYABLE_STATUS,
        )


    def _record(self, status, kind: str, snippet: str, attempt: int, started: float) -> None:
        if not self.diag:
            return
        try:
            self.diag.add(
                status=status,
                kind=kind,
                snippet=snippet,
                model=self.model,
                step=attempt,
                note=f"{int((time.time() - started) * 1000)}ms",
            )
        except Exception:
            pass


def _snippet(message: dict) -> str:
    """أول 200 حرف من رد الموديل، أو أسماء الأدوات اللي طلبها."""
    text = (message.get("content") or "").strip()
    if text:
        return text[:200]
    calls = message.get("tool_calls") or []
    names = [(c.get("function") or {}).get("name", "?") for c in calls]
    return "tool_calls: " + ", ".join(names)


def _try_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def _error_text(err) -> str:
    """يطلع نص الخطأ الحقيقي من رد المزود بأي شكل."""
    if err is None:
        return ""
    if isinstance(err, str):
        return err.strip()[:600]
    if isinstance(err, dict):
        for key in ("message", "error", "detail", "msg"):
            if err.get(key):
                return _error_text(err[key])
        return json.dumps(err, ensure_ascii=False)[:600]
    if isinstance(err, list) and err:
        return _error_text(err[0])
    return str(err)[:600]


def image_message(text: str, image_data_url: str) -> dict:
    """رسالة user فيها نص + صورة (للموديلات اللي بتشوف)."""
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ],
    }
