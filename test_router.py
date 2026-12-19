#!/usr/bin/env python3
"""Integration tests for Safe Router using local mock providers."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ["SAFE_ROUTER_TOKEN"] = "sr-test-token"
os.environ["MOCK_A_KEY"] = "key-a"
os.environ["MOCK_B_KEY"] = "key-b"
for var in list(os.environ):
    if "proxy" in var.lower():
        del os.environ[var]

import router as sr  # noqa: E402


def make_mock(mode):
    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = json.dumps({"object": "list", "data": []}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            auth = self.headers.get("Authorization", "")
            if mode == "rate_limited":
                body = json.dumps({"error": {"message": "slow down"}}).encode()
                self.send_response(429)
                self.send_header("Retry-After", "30")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if payload.get("stream"):
                chunks = [
                    b'data: {"choices":[{"delta":{"content":"MOCK"}}]}\n\n',
                    b'data: {"choices":[{"delta":{"content":"_OK"}}]}\n\n',
                    b"data: [DONE]\n\n",
                ]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(chunk)
                return
            body = json.dumps({
                "id": "chatcmpl-mock", "object": "chat.completion",
                "model": payload.get("model"),
                "choices": [{"index": 0,
                             "message": {"role": "assistant",
                                         "content": f"MOCK_OK auth={auth}"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 6,
                          "total_tokens": 11},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class SafeRouterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock_a = make_mock("rate_limited")
        cls.mock_b = make_mock("ok")
        config = sr.Config({
            "providers": [
                {"id": "mocka", "name": "Mock A",
                 "base_url": f"http://127.0.0.1:{cls.mock_a.server_port}/v1",
                 "api_key_env": "MOCK_A_KEY", "enabled": True, "models": ["m1"]},
                {"id": "mockb", "name": "Mock B",
                 "base_url": f"http://127.0.0.1:{cls.mock_b.server_port}/v1",
                 "api_key_env": "MOCK_B_KEY", "enabled": True, "models": ["m2"]},
                {"id": "nokey", "name": "No Key",
                 "base_url": "https://example.invalid/v1",
                 "api_key_env": "DEFINITELY_MISSING_KEY_XYZ",
                 "enabled": True, "models": ["m3"]},
            ],
            "combos": {"free-auto": ["mocka/m1", "mockb/m2"]},
            "upstream_timeout_seconds": 10,
            "cooldown_seconds_on_429": 30,
        })
        cls.tmp = tempfile.TemporaryDirectory()
        cls.router = sr.Router(config, Path(cls.tmp.name))
        cls.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), sr.make_handler(cls.router, "sr-test-token"))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.mock_a.shutdown()
        cls.mock_b.shutdown()
        cls.tmp.cleanup()

    def call(self, method, path, payload=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.getcode(), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def test_healthz_is_minimal(self):
        status, body = self.call("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "version": sr.VERSION})

    def test_models_requires_auth(self):
        status, _ = self.call("GET", "/v1/models")
        self.assertEqual(status, 401)
        status, body = self.call("GET", "/v1/models", token="sr-test-token")
        self.assertEqual(status, 200)
        ids = [m["id"] for m in json.loads(body)["data"]]
        self.assertIn("free-auto", ids)
        self.assertIn("mockb/m2", ids)

    def test_chat_requires_auth(self):
        status, _ = self.call("POST", "/v1/chat/completions",
                              {"model": "mockb/m2", "messages": []})
        self.assertEqual(status, 401)

    def test_fallback_after_429(self):
        status, body = self.call(
            "POST", "/v1/chat/completions",
            {"model": "free-auto",
             "messages": [{"role": "user", "content": "secret prompt text"}]},
            token="sr-test-token")
        self.assertEqual(status, 200)
        content = json.loads(body)["choices"][0]["message"]["content"]
        self.assertIn("MOCK_OK", content)
        self.assertIn("Bearer key-b", content)  # fell back to provider B
        # cooldown is now active for mocka/m1
        self.assertGreater(self.router.cooldown_remaining("mocka", "m1"), 0)

    def test_streaming(self):
        status, body = self.call(
            "POST", "/v1/chat/completions",
            {"model": "mockb/m2", "stream": True,
             "messages": [{"role": "user", "content": "hi"}]},
            token="sr-test-token")
        self.assertEqual(status, 200)
        self.assertIn(b"MOCK", body)
        self.assertIn(b"[DONE]", body)

    def test_missing_key_provider_is_skipped(self):
        status, body = self.call(
            "POST", "/v1/chat/completions",
            {"model": "nokey/m3", "messages": [{"role": "user", "content": "hi"}]},
            token="sr-test-token")
        self.assertEqual(status, 503)
        self.assertIn(b"DEFINITELY_MISSING_KEY_XYZ", body)

    def test_usage_log_has_no_prompt_content(self):
        log = Path(self.tmp.name, "usage.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("secret prompt text", log)
        self.assertIn('"provider": "mockb"', log)

    def test_dashboard_has_no_external_assets(self):
        status, body = self.call("GET", "/dashboard")
        self.assertEqual(status, 200)
        text = body.decode()
        # No external assets may load; the only external URL allowed is the
        # user-clicked support link.
        self.assertNotIn("<script src", text)
        self.assertNotIn("<link", text)
        self.assertNotIn("googletagmanager", text)
        self.assertEqual(text.count("https://"), text.count("https://coconala.com"))

    def test_pro_endpoints_require_license(self):
        for path in ("/api/pro/export.csv", "/api/pro/health"):
            status, body = self.call("GET", path, token="sr-test-token")
            self.assertEqual(status, 402)
            self.assertIn(b"pro_required", body)
        status, body = self.call("GET", "/api/license", token="sr-test-token")
        self.assertEqual(json.loads(body)["plan"], "free")
        status, _ = self.call("POST", "/api/license", {"key": "bogus.key"},
                              token="sr-test-token")
        self.assertEqual(status, 400)

    def test_remote_http_base_url_rejected(self):
        with self.assertRaises(ValueError):
            sr.validate_base_url("http://api.example.com/v1")
        with self.assertRaises(ValueError):
            sr.validate_base_url("https://169.254.169.254/latest/meta-data")
        self.assertEqual(
            sr.validate_base_url("http://127.0.0.1:11434/v1"),
            "http://127.0.0.1:11434/v1")


class LicenseTest(unittest.TestCase):
    """License issue/verify round-trip with a throwaway test keypair."""

    @classmethod
    def setUpClass(cls):
        import shutil
        import subprocess
        if not shutil.which("openssl"):
            raise unittest.SkipTest("openssl not available")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.private_key = Path(cls.tmp.name, "test-private.pem")
        subprocess.run(["openssl", "genrsa", "-out", str(cls.private_key), "2048"],
                       capture_output=True, check=True)
        modulus = subprocess.run(
            ["openssl", "rsa", "-in", str(cls.private_key), "-modulus", "-noout"],
            capture_output=True, check=True, text=True).stdout.strip().split("=", 1)[1]
        cls.original_modulus = sr.LICENSE_PUBLIC_MODULUS_HEX
        sr.LICENSE_PUBLIC_MODULUS_HEX = modulus

        sys.path.insert(0, str(Path(__file__).parent / "tools"))
        import issue_license
        cls.issue = staticmethod(issue_license.issue)

    @classmethod
    def tearDownClass(cls):
        sr.LICENSE_PUBLIC_MODULUS_HEX = cls.original_modulus
        cls.tmp.cleanup()

    def test_issue_and_verify(self):
        key = self.issue(self.private_key, "buyer@example.com", 0)
        payload = sr.verify_license(key)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["plan"], "pro")
        self.assertEqual(payload["name"], "buyer@example.com")
        self.assertIsNone(payload["exp"])

    def test_tampered_license_rejected(self):
        key = self.issue(self.private_key, "buyer@example.com", 0)
        payload_b64, signature_b64 = key.split(".", 1)
        forged_payload = sr._b64url_decode(payload_b64).replace(
            b"buyer@example.com", b"attacker@example.com")
        import base64
        forged = (base64.urlsafe_b64encode(forged_payload).decode().rstrip("=")
                  + "." + signature_b64)
        self.assertIsNone(sr.verify_license(forged))
        self.assertIsNone(sr.verify_license("not-a-license"))

    def test_expired_license_rejected(self):
        key = self.issue(self.private_key, "buyer@example.com", -1)
        # days<=0 means lifetime in the issuer, so craft expiry manually:
        import base64
        import subprocess
        import time as _time
        payload = json.dumps({"plan": "pro", "name": "x",
                              "exp": int(_time.time()) - 10}).encode()
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(self.private_key)],
            input=payload, capture_output=True, check=True).stdout
        expired = (base64.urlsafe_b64encode(payload).decode().rstrip("=") + "."
                   + base64.urlsafe_b64encode(signature).decode().rstrip("="))
        self.assertIsNone(sr.verify_license(expired))
        self.assertIsNotNone(sr.verify_license(key))


if __name__ == "__main__":
    unittest.main(verbosity=2)
