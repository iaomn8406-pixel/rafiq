"""اختبارات قايمة المزوّدين وجلب الموديلات."""
from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rafiq import providers  # noqa: E402


class MockModels(BaseHTTPRequestHandler):
    mode = "ok"
    auth_seen = []

    def do_GET(self):  # noqa: N802
        MockModels.auth_seen.append(self.headers.get("Authorization"))
        if not self.path.endswith("/models"):
            self.send_response(404)
            self.end_headers()
            return
        if MockModels.mode == "401":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"bad key"}')
            return
        if MockModels.mode == "garbage":
            body = b"<html>not json</html>"
        else:
            body = json.dumps(
                {"object": "list", "data": [{"id": "model-b"}, {"id": "model-a"}, {"id": "model-a"}]}
            ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class ProviderTests(unittest.TestCase):
    def test_every_provider_is_complete(self) -> None:
        for p in providers.PROVIDERS:
            self.assertIn("id", p)
            self.assertIn("label", p)
            self.assertIn("base_url", p)
            if p["id"] != "custom":
                self.assertTrue(p["base_url"].startswith("http"), p["id"])
                self.assertTrue(p["models"], f"{p['id']} محتاج قايمة احتياطية")

    def test_required_providers_present(self) -> None:
        ids = {p["id"] for p in providers.PROVIDERS}
        for expected in ("openai", "gemini", "openrouter", "groq", "deepseek", "mistral", "together", "ollama", "custom"):
            self.assertIn(expected, ids)

    def test_by_id_and_guess(self) -> None:
        self.assertEqual(providers.by_id("groq")["base_url"], "https://api.groq.com/openai/v1")
        self.assertEqual(providers.by_id("nope")["id"], "openai")
        self.assertEqual(providers.guess_id("https://api.openai.com/v1/"), "openai")
        self.assertEqual(providers.guess_id("https://my-llm.example.com/v1"), "custom")
        self.assertEqual(providers.fallback_models("custom"), [])


class FetchModelsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), MockModels)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        MockModels.mode = "ok"
        MockModels.auth_seen = []

    def test_reads_and_sorts_models(self) -> None:
        models = providers.fetch_models(self.base, "sk-test-123")
        self.assertEqual(models, ["model-a", "model-b"])
        self.assertEqual(MockModels.auth_seen[-1], "Bearer sk-test-123")

    def test_rejected_key(self) -> None:
        MockModels.mode = "401"
        with self.assertRaises(providers.ProviderError) as ctx:
            providers.fetch_models(self.base, "bad")
        self.assertIn("401", str(ctx.exception))

    def test_non_json_answer(self) -> None:
        MockModels.mode = "garbage"
        with self.assertRaises(providers.ProviderError):
            providers.fetch_models(self.base, "k")

    def test_empty_base_url(self) -> None:
        with self.assertRaises(providers.ProviderError):
            providers.fetch_models("", "k")

    def test_unreachable_provider(self) -> None:
        with self.assertRaises(providers.ProviderError):
            providers.fetch_models("http://127.0.0.1:9/v1", "k", timeout=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
