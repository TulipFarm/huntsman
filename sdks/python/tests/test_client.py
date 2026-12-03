from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from huntsman_sdk import ErrorKind, HuntsmanClient, HuntsmanError

SAMPLE_DOC = {
    "markdown": "# Example\n\nHello world",
    "links": ["https://example.com/about"],
    "metadata": {
        "title": "Example",
        "sourceURL": "https://example.com/",
        "statusCode": 200,
        "fetchedAt": "2026-10-27T06:10:48Z",
        "engine": "lightpanda",
    },
}


class HuntsmanClientTest(unittest.TestCase):
    def test_validate_origin(self) -> None:
        for bad in (
            "not-a-url",
            "ftp://example.com",
            "https://user:pass@example.com",
            "https://example.com/api",
            "https://example.com?a=1",
        ):
            with self.assertRaises(ValueError):
                HuntsmanClient(bad)
        client = HuntsmanClient("https://huntsman.example.com/")
        self.assertEqual(client.endpoint, "https://huntsman.example.com")

    def test_from_env(self) -> None:
        self.assertIsNone(HuntsmanClient.from_env({}))
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token"
            token_path.write_text("file-secret\n", encoding="utf-8")
            client = HuntsmanClient.from_env(
                {
                    "HUNTSMAN_ENDPOINT": "https://huntsman.example.com",
                    "HUNTSMAN_TOKEN_FILE": str(token_path),
                }
            )
            self.assertIsNotNone(client)
            assert client is not None
            self.assertEqual(client.endpoint, "https://huntsman.example.com")

    def test_endpoints_and_polling(self) -> None:
        state: dict[str, Any] = {"job_polls": 0, "crawl_polls": 0, "health_auth": None}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, code: int, body: dict[str, Any], extra: dict[str, str] | None = None) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                if extra:
                    for k, v in extra.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path == "/health":
                    state["health_auth"] = self.headers.get("Authorization")
                    self._send(200, {"success": True})
                    return
                if self.path == "/v1/jobs/slow-1":
                    state["job_polls"] += 1
                    if state["job_polls"] == 1:
                        self._send(200, {"id": "slow-1", "status": "running", "cached": False})
                    else:
                        self._send(200, {"id": "slow-1", "status": "completed", "cached": False, "data": SAMPLE_DOC})
                    return
                if self.path == "/v1/jobs/huge":
                    self._send(200, {"id": "huge", "status": "completed", "data": {"markdown": "x" * 2048}})
                    return
                if self.path == "/v1/jobs/redir":
                    self.send_response(302)
                    self.send_header("Location", "/health")
                    self.end_headers()
                    return
                if self.path == "/v1/crawl/c-1":
                    state["crawl_polls"] += 1
                    if state["crawl_polls"] == 1:
                        self._send(200, {"id": "c-1", "status": "running", "total": 2, "completed": 0, "failed": 0, "jobs": []})
                    else:
                        self._send(
                            200,
                            {
                                "id": "c-1",
                                "status": "completed",
                                "total": 2,
                                "completed": 2,
                                "failed": 0,
                                "jobs": [{"id": "cj-1", "status": "completed", "cached": False, "data": SAMPLE_DOC}],
                                "next": 1,
                            },
                        )
                    return
                if self.path == "/v1/crawl/c-1?offset=1":
                    self._send(
                        200,
                        {
                            "id": "c-1",
                            "status": "completed",
                            "total": 2,
                            "completed": 2,
                            "failed": 0,
                            "jobs": [{"id": "cj-2", "status": "completed", "cached": False, "data": SAMPLE_DOC}],
                        },
                    )
                    return
                self._send(404, {"success": False, "error": "not found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.headers.get("Authorization") != "Bearer tok-1":
                    self._send(401, {"success": False, "error": "unauthorized"})
                    return
                if self.path == "/v1/scrape":
                    url = body["url"]
                    if url.endswith("/slow"):
                        self._send(202, {"success": True, "id": "slow-1", "status": "pending"})
                    elif url.endswith("/fail"):
                        self._send(422, {"success": False, "id": "fail-1", "error": "blocked"})
                    elif url.endswith("/full"):
                        self._send(429, {"success": False, "error": "queue is full"}, {"Retry-After": "2"})
                    else:
                        self._send(200, {"success": True, "cached": True, "data": SAMPLE_DOC})
                    return
                if self.path == "/v1/batch":
                    self._send(
                        202,
                        {
                            "success": True,
                            "jobs": [{"id": f"b-{i}", "status": "pending", "cached": False} for i in range(len(body["urls"]))],
                        },
                    )
                    return
                if self.path == "/v1/crawl":
                    self._send(202, {"success": True, "id": "c-1"})
                    return
                self._send(404, {"success": False, "error": "not found"})

        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = HuntsmanClient(f"http://127.0.0.1:{port}", token="tok-1", max_response_bytes=1024)
            health = client.health()
            self.assertTrue(health.success)
            self.assertIsNone(state["health_auth"])

            res = client.scrape("https://example.com", only_main_content=True, max_age=0)
            self.assertEqual(res.status, "completed")
            self.assertTrue(res.cached)
            assert res.data is not None
            self.assertEqual(res.data.metadata.title, "Example")

            waited = client.scrape_and_wait("https://example.com/slow", poll_interval=0.01)
            self.assertEqual(waited.status, "completed")
            self.assertEqual(waited.id, "slow-1")

            with self.assertRaises(HuntsmanError) as ctx:
                client.scrape("https://example.com/fail")
            self.assertEqual(ctx.exception.kind, ErrorKind.SCRAPE_FAILED)
            self.assertEqual(ctx.exception.job_id, "fail-1")
            self.assertFalse(ctx.exception.retryable)

            with self.assertRaises(HuntsmanError) as ctx:
                client.scrape("https://example.com/full")
            self.assertEqual(ctx.exception.kind, ErrorKind.RATE_LIMITED)
            self.assertEqual(ctx.exception.retry_after, 2.0)
            self.assertTrue(ctx.exception.retryable)

            with self.assertRaises(HuntsmanError) as ctx:
                client.get_job("huge")
            self.assertEqual(ctx.exception.kind, ErrorKind.RESPONSE_TOO_LARGE)

            with self.assertRaises(HuntsmanError) as ctx:
                client.get_job("redir")
            self.assertEqual(ctx.exception.kind, ErrorKind.UNREACHABLE)

            batch = client.batch(["https://example.com/a", "https://example.com/b"])
            self.assertEqual(len(batch.jobs), 2)

            started = client.crawl("https://example.com", limit=10, max_depth=1)
            self.assertEqual(started.id, "c-1")
            crawled = client.wait_for_crawl("c-1", poll_interval=0.01)
            self.assertEqual(crawled.status, "completed")
            self.assertEqual(len(crawled.jobs), 2)
            self.assertIsNone(crawled.next)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
