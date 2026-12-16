"""Cloud configuration, limits, subprocess startup/PORT/shutdown tests."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from gemini_web2api.cloud import RateLimiter, cors_allow_origin, redact
from gemini_web2api.config import DEFAULT_CONFIG, apply_env_config, validate_config

REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    from tests._gateway_harness import TEST_KEY, GatewayHarnessMixin
except ImportError:  # pragma: no cover
    from _gateway_harness import TEST_KEY, GatewayHarnessMixin


class EnvConfigTests(unittest.TestCase):
    def _apply(self, env):
        config = dict(DEFAULT_CONFIG)
        with mock.patch.dict(os.environ, env, clear=False):
            # Ensure unrelated gateway vars do not leak in from the shell.
            for key in ("GATEWAY_API_KEYS", "GATEWAY_API_KEY", "REQUIRE_API_KEY",
                        "APP_ENV", "PORT", "HOST", "MAX_RETRIES"):
                if key not in env:
                    os.environ.pop(key, None)
            apply_env_config(config)
        return config

    def test_env_vars_are_applied(self):
        config = self._apply({
            "APP_NAME": "Aix Gemini Gateway",
            "APP_ENV": "production",
            "HOST": "0.0.0.0",
            "PORT": "10000",
            "GATEWAY_API_KEYS": "sk-aix-one-long-key-0123456789, sk-aix-two-long-key-0123456789",
            "REQUIRE_API_KEY": "true",
            "REQUEST_TIMEOUT": "120",
            "MAX_RETRIES": "2",
            "MAX_CONCURRENT_REQUESTS": "5",
            "RATE_LIMIT_PER_MINUTE": "9",
            "MAX_REQUEST_BYTES": "4096",
            "ALLOWED_ORIGINS": "https://example.com",
            "ENABLE_STREAMING": "true",
        })
        self.assertEqual(config["port"], 10000)
        self.assertEqual(config["api_keys"],
                         ["sk-aix-one-long-key-0123456789", "sk-aix-two-long-key-0123456789"])
        self.assertEqual(config["retry_attempts"], 3)  # 1 + MAX_RETRIES
        self.assertEqual(config["max_request_bytes"], 4096)
        self.assertEqual(config["allowed_origins"], ["https://example.com"])
        validate_config(config)

    def test_production_without_key_fails_validation(self):
        config = self._apply({
            "APP_ENV": "production",
            "REQUIRE_API_KEY": "true",
        })
        config["api_keys"] = []
        with self.assertRaises(ValueError) as ctx:
            validate_config(config)
        self.assertIn("GATEWAY_API_KEYS", str(ctx.exception))

    def test_production_short_key_fails_validation(self):
        config = self._apply({
            "APP_ENV": "production",
            "REQUIRE_API_KEY": "true",
            "GATEWAY_API_KEYS": "sk-short",
        })
        with self.assertRaises(ValueError):
            validate_config(config)

    def test_development_without_key_is_allowed(self):
        config = self._apply({"APP_ENV": "development", "REQUIRE_API_KEY": "false"})
        config["api_keys"] = []
        validate_config(config)  # must not raise


class HelperTests(unittest.TestCase):
    def test_rate_limiter_sliding_window(self):
        limiter = RateLimiter(limit_per_minute=2)
        self.assertTrue(limiter.allow("key:a")[0])
        self.assertTrue(limiter.allow("key:a")[0])
        allowed, retry_after = limiter.allow("key:a")
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry_after, 1)
        self.assertTrue(limiter.allow("key:b")[0])  # per-identity

    def test_rate_limiter_zero_disables(self):
        limiter = RateLimiter(limit_per_minute=0)
        for _ in range(5):
            self.assertTrue(limiter.allow("key:a")[0])

    def test_cors_deny_by_default(self):
        self.assertIsNone(cors_allow_origin("https://evil.example", []))
        self.assertEqual(
            cors_allow_origin("https://ok.example", ["https://ok.example"]),
            "https://ok.example")
        self.assertIsNone(cors_allow_origin("https://evil.example", ["https://ok.example"]))

    def test_redact_hides_secrets(self):
        out = redact("failed Bearer sk-aix-secret123 key=sk-aix-secret123")
        self.assertNotIn("sk-aix-secret123", out)


class LimitedGatewayTests(GatewayHarnessMixin, unittest.TestCase):
    gateway_rate = 2
    gateway_max_bytes = 1024

    def setUp(self):
        # Fresh limiter per test: buckets are per server+key by design,
        # so tests in this class must not consume each other's quota.
        self.server.rate_limiter = RateLimiter(self.gateway_rate)

    @mock.patch("gemini_web2api.server.generate", return_value="ok")
    def test_rate_limit_returns_429_with_retry_after(self, _generate):
        payload = {"model": "gemini-3.6-flash",
                   "messages": [{"role": "user", "content": "hi"}]}
        for _ in range(2):
            status, _, _, _ = self.post_json("/v1/chat/completions", payload,
                                             headers=self.auth())
            self.assertEqual(status, 200)
        status, headers, body, _ = self.post_json("/v1/chat/completions", payload,
                                                  headers=self.auth())
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "rate_limit_exceeded")
        self.assertIn("Retry-After", headers)

    @mock.patch("gemini_web2api.server.generate", return_value="ok")
    def test_oversized_body_returns_413(self, _generate):
        status, _, body, _ = self.post_json(
            "/v1/chat/completions",
            {"model": "gemini-3.6-flash",
             "messages": [{"role": "user", "content": "x" * 5000}]},
            headers=self.auth())
        self.assertEqual(status, 413)


class ConcurrencyTests(GatewayHarnessMixin, unittest.TestCase):
    gateway_max_concurrent = 1

    @mock.patch("gemini_web2api.server.generate")
    def test_second_concurrent_request_gets_503(self, generate):
        entered = threading.Event()
        release = threading.Event()

        def slow_generate(*args, **kwargs):
            entered.set()
            release.wait(timeout=10)
            return "slow ok"

        generate.side_effect = slow_generate
        result = {}

        def first_request():
            status, _, body, _ = self.post_json(
                "/v1/chat/completions",
                {"model": "gemini-3.6-flash",
                 "messages": [{"role": "user", "content": "first"}]},
                headers=self.auth())
            result["status"] = status
            result["body"] = body

        thread = threading.Thread(target=first_request, daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(timeout=5))
            status, _, body, _ = self.post_json(
                "/v1/chat/completions",
                {"model": "gemini-3.6-flash",
                 "messages": [{"role": "user", "content": "second"}]},
                headers=self.auth())
            self.assertEqual(status, 503)
        finally:
            release.set()
            thread.join(timeout=5)
        self.assertEqual(result.get("status"), 200)


def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class SubprocessStartupTests(unittest.TestCase):
    """Real process: dynamic $PORT binding + startup failure + shutdown."""

    def _env(self, **overrides):
        env = dict(os.environ)
        for key in ("GATEWAY_API_KEYS", "GATEWAY_API_KEY", "GEMINI_WEB2API_CONFIG"):
            env.pop(key, None)
        env.update(overrides)
        return env

    def test_production_without_key_exits_with_error(self):
        env = self._env(APP_ENV="production", REQUIRE_API_KEY="true")
        proc = subprocess.run(
            [sys.executable, "-u", "gemini_web2api.py", "--port", str(_free_port())],
            cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("GATEWAY_API_KEYS", proc.stderr)

    def test_dynamic_port_startup_health_and_shutdown(self):
        port = _free_port()
        env = self._env(
            APP_ENV="production", REQUIRE_API_KEY="true",
            GATEWAY_API_KEYS=TEST_KEY, HOST="127.0.0.1", PORT=str(port),
            LOG_LEVEL="INFO")
        proc = subprocess.Popen(
            [sys.executable, "-u", "gemini_web2api.py", "--port", str(port)],
            cwd=str(REPO_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            deadline = time.time() + 15
            health = None
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                    conn.request("GET", "/health")
                    resp = conn.getresponse()
                    health = json.loads(resp.read().decode())
                    conn.close()
                    if resp.status == 200:
                        break
                except OSError:
                    time.sleep(0.2)
            self.assertIsNotNone(health, "server did not become healthy on $PORT")
            self.assertEqual(health.get("status"), "healthy")

            # Unauthenticated model listing is rejected over the wire.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("GET", "/v1/models")
            self.assertEqual(conn.getresponse().status, 401)
            conn.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        self.assertIsNotNone(proc.poll())


class DeploymentFileTests(unittest.TestCase):
    def test_dockerfile_nonroot_and_port_aware(self):
        text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER appuser", text)
        self.assertNotIn("USER root", text)
        self.assertIn("${PORT:-8081}", text)
        self.assertIn("slim", text)

    def test_render_blueprint_shape(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed (requirements has runtime dep only)")
        data = yaml.safe_load((REPO_ROOT / "render.yaml").read_text(encoding="utf-8"))
        service = data["services"][0]
        self.assertEqual(service["name"], "aix-gemini-gateway")
        self.assertEqual(service["runtime"], "python")
        self.assertEqual(service["healthCheckPath"], "/health")
        self.assertIn("$PORT", service["startCommand"])
        keys = {v["key"]: v for v in service["envVars"]}
        self.assertEqual(keys["GATEWAY_API_KEYS"].get("sync"), False)
        self.assertNotIn("value", keys["GATEWAY_API_KEYS"])


if __name__ == "__main__":
    unittest.main()
