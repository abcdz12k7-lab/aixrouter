"""Shared test harness: spins a real HTTP server on an ephemeral port.

Upstream Gemini calls are mocked in the individual tests
(``gemini_web2api.server.generate`` / ``generate_stream``), so the suite
is hermetic and never touches the network.
"""
import http.client
import json
import threading

from gemini_web2api.config import CONFIG
from gemini_web2api.server import GeminiHandler, ThreadedServer

TEST_KEY = "sk-aix-test-key-0123456789abcdef"
SECOND_KEY = "sk-aix-second-key-0123456789abcdef"


class GatewayHarnessMixin:
    # Class attributes tests may override before setUpClass runs.
    gateway_keys = [TEST_KEY]
    gateway_require = True
    gateway_rate = 0  # disabled unless a test opts in
    gateway_max_concurrent = 3
    gateway_max_bytes = 2097152

    @classmethod
    def setUpClass(cls):
        cls._saved_config = dict(CONFIG)
        CONFIG.update({
            "api_keys": list(cls.gateway_keys),
            "require_api_key": cls.gateway_require,
            "rate_limit_per_minute": cls.gateway_rate,
            "max_concurrent_requests": cls.gateway_max_concurrent,
            "max_request_bytes": cls.gateway_max_bytes,
            "allowed_origins": [],
            "enable_streaming": True,
            "enable_tool_calling": True,
            "log_requests": False,
            "default_model": "gemini-3.6-flash",
        })
        cls.server = ThreadedServer(("127.0.0.1", 0), GeminiHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        CONFIG.clear()
        CONFIG.update(cls._saved_config)

    def request(self, method, path, body=None, headers=None, raw=None, timeout=10):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        hdrs = dict(headers or {})
        if raw is not None:
            payload = raw if isinstance(raw, bytes) else str(raw).encode()
        elif body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode()
            hdrs.setdefault("Content-Type", "application/json")
        else:
            payload = None
        connection.request(method, path, body=payload, headers=hdrs)
        response = connection.getresponse()
        data = response.read()
        response_headers = dict(response.getheaders())
        status = response.status
        connection.close()
        return status, response_headers, data

    def get_json(self, path, headers=None):
        status, hdrs, data = self.request("GET", path, headers=headers)
        return status, hdrs, json.loads(data.decode()) if data else None

    def post_json(self, path, body, headers=None):
        status, hdrs, data = self.request("POST", path, body=body, headers=headers)
        parsed = None
        if data:
            try:
                parsed = json.loads(data.decode())
            except (ValueError, UnicodeDecodeError):
                parsed = None  # SSE streams etc. -- raw bytes still returned
        return status, hdrs, parsed, data

    def auth(self, key=TEST_KEY):
        return {"Authorization": f"Bearer {key}"}
