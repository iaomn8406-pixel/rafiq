"""طبقة الموديل: أي مزود متوافق مع OpenAI، مع إعادة محاولة ورسائل خطأ فيها السبب الحقيقي."""
from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

_CONNECTIONS: dict = {}
_CONN_LOCK = threading.Lock()
_TOOLS_JSON_CACHE: dict = {}


def _tools_json(tools) -> str:
    """سكيما الأدوات بتتحول لـJSON مرة واحدة وتتخزن (مش كل لفة)."""
    key = id(tools)
    cached = _TOOLS_JSON_CACHE.get(key)
    if cached is None:
        cached = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
        _TOOLS_JSON_CACHE[key] = cached
    return cached


def _build_body(payload: dict, tools) -> bytes:
    if not tools:
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")
    head = {k: v for k, v in payload.items() if k != "tools"}
    prefix = json.dumps(head, ensure_ascii=False)
    body = prefix[:-1] + ',"tools":' + _tools_json(tools) + ',"tool_choice":"auto"}'
    return body.encode("utf-8")


def _connection(scheme: str, netloc: str, timeout: float):
    key = (scheme, netloc)
    with _CONN_LOCK:
        conn = _CONNECTIONS.get(key)
        if conn is None:
            cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = cls(netloc, timeout=timeout)
            _CONNECTIONS[key] = conn
    conn.timeout = timeout
    return conn


def _drop_connection(scheme: str, netloc: str) -> None:
    with _CONN_LOCK:
        conn = _CONNECTIONS.pop((scheme, netloc), None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def _request(url: str, headers: dict, body: bytes, timeout: float):
    """POST على اتصال متبقّي مفتوح (keep-alive)، مع إعادة محاولة واحدة لو الاتصال اتقفل."""
    parts = urlparse(url)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    last_error = None
    for attempt in (1, 2):
        conn = _connection(parts.scheme, parts.netloc, timeout)
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, data
        except (http.client.HTTPException, OSError) as exc:
            last_error = exc
            _drop_connection(parts.scheme, parts.netloc)
            if attempt == 2:
                break
    raise last_error  # type: ignore[misc]


def preconnect(cfg: dict) -> bool:
    """يفتح اتصال TCP/TLS للمزود من بداية التشغيل بدل أول طلب."""
    base = str(cfg.get("base_url", "")).rstrip("/")
    if not base:
        return False
    parts = urlparse(base)
    scheme = parts.scheme or "https"
    if not parts.netloc:
        return False
    try:
        conn = _connection(scheme, parts.netloc, float(cfg.get("request_timeout", 120)))
        conn.connect()
        return True
    except Exception:
        _drop_connection(scheme, parts.netloc)
        return False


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
        self.max_tokens = int(cfg.get("max_tokens", 512) or 0)
        self.backoff = float(cfg.get("retry_backoff", 1.2))
        self.diag = diag

    @property
    def endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    # ------------------------------ العام ------------------------------
    def chat(
        self,
        messages: list,
        tools: list | None = None,
        retries: int | None = None,
        on_delta=None,
        on_tool_ready=None,
    ) -> dict:
        """يبعت المحادثة ويرجع message، مع إعادة محاولة للأخطاء المؤقتة والرد الفاضي."""
        attempts = (self.max_retries if retries is None else retries) + 1
        last: LLMError | None = None
        for attempt in range(attempts):
            started = time.time()
            try:
                if on_delta is not None or on_tool_ready is not None:
                    message = self._stream_once(messages, tools, on_delta, on_tool_ready)
                else:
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
        if self.max_tokens:
            payload["max_tokens"] = int(self.max_tokens)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        try:
            status, data = _request(self.endpoint, headers, _build_body(payload, tools), self.timeout)
        except (http.client.HTTPException, OSError) as exc:
            raise LLMError(
                f"مش قادر أوصل للمزود ({self.base_url}). اتأكد من الإنترنت ومن عنوان المزود.\n{exc}",
                kind="network",
                retryable=True,
            ) from exc
        raw = data.decode("utf-8", "replace")
        if status >= 400:
            raise self._http_error(status, raw, bool(tools))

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

    def _stream_once(self, messages: list, tools: list | None, on_delta, on_tool_ready) -> dict:
        """نفس الطلب بس streaming: النص بيظهر أول بأول، وكل أداة تخلص معطياتها تتنفذ فورًا."""
        if not self.api_key:
            raise LLMError("مفيش مفتاح API. افتح الإعدادات وحط المفتاح الأول.", kind="auth")
        payload = {"model": self.model, "messages": messages, "temperature": self.temperature, "stream": True}
        if self.max_tokens:
            payload["max_tokens"] = int(self.max_tokens)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "text/event-stream",
        }
        parts = urlparse(self.endpoint)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        body = _build_body(payload, tools)
        try:
            conn = _connection(parts.scheme, parts.netloc, self.timeout)
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
        except (http.client.HTTPException, OSError) as exc:
            _drop_connection(parts.scheme, parts.netloc)
            raise LLMError(
                f"مش قادر أوصل للمزود ({self.base_url}).\n{exc}", kind="network", retryable=True
            ) from exc

        if resp.status >= 400:
            raw = resp.read().decode("utf-8", "replace")
            raise self._http_error(resp.status, raw, bool(tools))

        ctype = (resp.getheader("Content-Type") or "").lower()
        if "text/event-stream" not in ctype:
            # مزود مش بيعمل streaming (بيرجع JSON عادي): نقراه عادي بدل ما نفشل
            raw = resp.read().decode("utf-8", "replace")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise LLMError("رد المزود مش JSON صالح.", kind="format") from exc
            if isinstance(data, dict) and data.get("error"):
                raise LLMError(f"المزود رفض الطلب: {_error_text(data['error'])}", kind="provider")
            try:
                message = data["choices"][0]["message"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError("رد المزود مفيهوش choices.", kind="format") from exc
            if not (message.get("content") or "").strip() and not message.get("tool_calls"):
                raise LLMError("الموديل رجّع رد فاضي.", kind="empty", retryable=True)
            return message

        content_parts: list = []
        calls: dict = {}
        finished: set = set()

        def finalize(index: int) -> None:
            if index in finished or index not in calls:
                return
            finished.add(index)
            slot = calls[index]
            if on_tool_ready and slot["name"]:
                try:
                    on_tool_ready(index, slot["name"], slot["arguments"])
                except Exception:
                    pass

        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data in ("[DONE]", ""):
                    # منقفلش القراءة هنا: لازم نقرا لآخر الرد عشان الاتصال يفضل صالح
                    continue
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk, dict) and chunk.get("error"):
                    raise LLMError(f"المزود رفض الطلب: {_error_text(chunk['error'])}", kind="provider")
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or choices[0].get("message") or {}
                text = delta.get("content")
                if text:
                    content_parts.append(text)
                    if on_delta:
                        try:
                            on_delta(text)
                        except Exception:
                            pass
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0) or 0)
                    slot = calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] = fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
                    for other in sorted(calls):
                        if other < idx:
                            finalize(other)
        except LLMError:
            raise
        except (http.client.HTTPException, OSError) as exc:
            _drop_connection(parts.scheme, parts.netloc)
            raise LLMError(f"الاتصال بالمزود اتقطع وسط الرد: {exc}", kind="network", retryable=True) from exc

        for idx in sorted(calls):
            finalize(idx)

        content = "".join(content_parts).strip()
        tool_calls = [
            {
                "id": calls[i]["id"] or f"call_{i}",
                "type": "function",
                "function": {"name": calls[i]["name"], "arguments": calls[i]["arguments"] or "{}"},
            }
            for i in sorted(calls)
            if calls[i]["name"]
        ]
        message = {"role": "assistant", "content": content or None}
        if tool_calls:
            message["tool_calls"] = tool_calls
        if not content and not tool_calls:
            raise LLMError("الموديل رجّع رد فاضي (من غير نص ومن غير أداة). أعدت المحاولة.", kind="empty", retryable=True)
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
