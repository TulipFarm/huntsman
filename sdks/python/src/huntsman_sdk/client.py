from __future__ import annotations

import asyncio
import email.utils
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

from .errors import ErrorKind, HuntsmanError
from .types import (
    BatchResult,
    CrawlResult,
    CrawlStartResult,
    Document,
    HealthResult,
    Job,
    ScrapeResult,
)

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore[assignment]

DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
DEFAULT_POLL_INTERVAL = 0.25

SyncTransport = Callable[
    [str, str, dict[str, str], bytes | None, float, int],
    tuple[int, dict[str, str], str],
]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise HuntsmanError(ErrorKind.UNREACHABLE, f"redirects are not allowed (HTTP {code})", status=code)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _validate_origin(raw: str) -> str:
    parsed = urllib.parse.urlsplit(raw.strip())
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query != ""
        or parsed.fragment != ""
        or parsed.path not in ("", "/")
    ):
        raise ValueError(
            "endpoint must be an HTTP(S) origin without credentials, query, fragment, or path"
        )
    return f"{parsed.scheme}://{parsed.netloc}"


def _clean_scrape_options(
    *,
    formats: list[str] | None = None,
    wait_for: int | None = None,
    wait_selector: str | None = None,
    timeout: int | None = None,
    max_age: int | None = None,
    only_main_content: bool | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if formats is not None:
        out["formats"] = formats
    if wait_for is not None:
        out["waitFor"] = wait_for
    if wait_selector is not None:
        out["waitSelector"] = wait_selector
    if timeout is not None:
        out["timeout"] = timeout
    if max_age is not None:
        out["maxAge"] = max_age
    if only_main_content is not None:
        out["onlyMainContent"] = only_main_content
    return out


def _status_to_kind(status: int) -> ErrorKind:
    if status == 400:
        return ErrorKind.INVALID_REQUEST
    if status == 401:
        return ErrorKind.UNAUTHORIZED
    if status == 404:
        return ErrorKind.NOT_FOUND
    if status == 422:
        return ErrorKind.SCRAPE_FAILED
    if status == 429:
        return ErrorKind.RATE_LIMITED
    if status >= 500:
        return ErrorKind.SERVER_ERROR
    return ErrorKind.INVALID_REQUEST


def _parse_retry_after(headers: Mapping[str, str]) -> float | None:
    raw = None
    for k, v in headers.items():
        if k.lower() == "retry-after":
            raw = v.strip()
            break
    if not raw:
        return None
    try:
        secs = float(raw)
        if secs >= 0:
            return secs
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return None


def _decode_response(status: int, headers: Mapping[str, str], text: str) -> Any:
    try:
        parsed = json.loads(text) if text else None
    except json.JSONDecodeError as exc:
        if not (200 <= status < 300):
            raise HuntsmanError(
                _status_to_kind(status),
                f"HTTP {status}",
                status=status,
                retry_after=_parse_retry_after(headers),
            ) from exc
        raise HuntsmanError(
            ErrorKind.INVALID_RESPONSE,
            f"non-JSON response ({status})",
            status=status,
        ) from exc

    if not (200 <= status < 300):
        err_obj = parsed if isinstance(parsed, dict) else {}
        message = str(err_obj.get("error") or f"HTTP {status}")
        job_id = err_obj.get("id") if isinstance(err_obj.get("id"), str) else None
        raise HuntsmanError(
            _status_to_kind(status),
            message,
            status=status,
            job_id=job_id,
            retry_after=_parse_retry_after(headers),
        )
    return parsed


def _read_bounded_urllib(resp: Any, max_bytes: int, status: int) -> str:
    content_length = resp.headers.get("Content-Length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HuntsmanError(
                    ErrorKind.RESPONSE_TOO_LARGE,
                    f"response exceeded {max_bytes} bytes",
                    status=status,
                )
        except ValueError:
            pass
    data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HuntsmanError(
            ErrorKind.RESPONSE_TOO_LARGE,
            f"response exceeded {max_bytes} bytes",
            status=status,
        )
    return data.decode("utf-8", errors="replace")


def _urllib_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
    max_bytes: int,
) -> tuple[int, dict[str, str], str]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            text = _read_bounded_urllib(resp, max_bytes, resp.status)
            return resp.status, resp_headers, text
    except HuntsmanError:
        raise
    except urllib.error.HTTPError as err:
        try:
            resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
            text = _read_bounded_urllib(err, max_bytes, err.code)
            return err.code, resp_headers, text
        finally:
            err.close()
    except TimeoutError as err:
        raise HuntsmanError(ErrorKind.TIMEOUT, str(err)) from err
    except urllib.error.URLError as err:
        kind = ErrorKind.TIMEOUT if isinstance(err.reason, TimeoutError) else ErrorKind.UNREACHABLE
        raise HuntsmanError(kind, str(err.reason)) from err


def _parse_scrape_result(status: int, parsed: Any) -> ScrapeResult:
    if not isinstance(parsed, dict):
        raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected scrape response", status=status)
    if status == 202 or parsed.get("status") == "pending":
        job_id = parsed.get("id")
        if not isinstance(job_id, str) or not job_id:
            raise HuntsmanError(
                ErrorKind.INVALID_RESPONSE,
                "pending scrape response missing job id",
                status=status,
            )
        return ScrapeResult(status="pending", id=job_id, cached=False, data=None)
    data = parsed.get("data")
    if parsed.get("success") is not True or not isinstance(data, dict):
        raise HuntsmanError(
            ErrorKind.INVALID_RESPONSE,
            str(parsed.get("error") or "unexpected scrape response"),
            status=status,
        )
    job_id = parsed.get("id") if isinstance(parsed.get("id"), str) and parsed.get("id") else None
    return ScrapeResult(
        status="completed",
        id=job_id,
        cached=bool(parsed.get("cached", False)),
        data=Document.from_dict(data),
    )


def _read_env_config(env: Mapping[str, str] | None) -> tuple[str, str | None] | None:
    source = env if env is not None else os.environ
    endpoint = (source.get("HUNTSMAN_ENDPOINT") or "").strip()
    if not endpoint:
        return None
    token = (source.get("HUNTSMAN_TOKEN") or "").strip()
    if not token:
        token_file = (source.get("HUNTSMAN_TOKEN_FILE") or "").strip()
        if token_file:
            token = Path(token_file).read_text(encoding="utf-8").strip()
    return endpoint, token or None


class HuntsmanClient:
    def __init__(
        self,
        endpoint: str,
        *,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        transport: SyncTransport | None = None,
    ) -> None:
        self.endpoint = _validate_origin(endpoint)
        self._token = token.strip() if token and token.strip() else None
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes
        self._transport = transport or _urllib_transport

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> HuntsmanClient | None:
        cfg = _read_env_config(env)
        if cfg is None:
            return None
        endpoint, token = cfg
        return cls(endpoint, token=token, **kwargs)

    def health(self, *, timeout: float | None = None) -> HealthResult:
        status, parsed = self._request("GET", "/health", None, False, timeout)
        if not isinstance(parsed, dict) or parsed.get("success") is not True:
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected health response", status=status)
        return HealthResult(success=True)

    def scrape(
        self,
        url: str,
        *,
        formats: list[str] | None = None,
        wait_for: int | None = None,
        wait_selector: str | None = None,
        timeout: int | None = None,
        max_age: int | None = None,
        only_main_content: bool | None = None,
        request_timeout: float | None = None,
    ) -> ScrapeResult:
        payload: dict[str, Any] = {
            "url": url,
            **_clean_scrape_options(
                formats=formats,
                wait_for=wait_for,
                wait_selector=wait_selector,
                timeout=timeout,
                max_age=max_age,
                only_main_content=only_main_content,
            ),
        }
        status, parsed = self._request("POST", "/v1/scrape", payload, True, request_timeout)
        return _parse_scrape_result(status, parsed)

    def scrape_and_wait(
        self,
        url: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        **kwargs: Any,
    ) -> ScrapeResult:
        res = self.scrape(url, **kwargs)
        if res.status == "completed":
            return res
        assert res.id is not None
        job = self.wait_for_job(res.id, poll_interval=poll_interval, timeout=kwargs.get("request_timeout"))
        if job.status == "failed" or job.data is None:
            raise HuntsmanError(
                ErrorKind.SCRAPE_FAILED,
                job.error or "scrape failed",
                status=422,
                job_id=job.id,
            )
        return ScrapeResult(status="completed", id=job.id, cached=job.cached, data=job.data)

    def batch(
        self,
        urls: list[str],
        *,
        scrape_options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> BatchResult:
        payload: dict[str, Any] = {"urls": urls}
        if scrape_options:
            payload["scrapeOptions"] = scrape_options
        status, parsed = self._request("POST", "/v1/batch", payload, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("jobs"), list):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected batch response", status=status)
        return BatchResult(jobs=[Job.from_dict(j) for j in parsed["jobs"]])

    def get_job(self, job_id: str, *, timeout: float | None = None) -> Job:
        status, parsed = self._request(
            "GET", f"/v1/jobs/{urllib.parse.quote(job_id, safe='')}", None, True, timeout
        )
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected job response", status=status)
        return Job.from_dict(parsed)

    def wait_for_job(
        self,
        job_id: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = None,
    ) -> Job:
        deadline = time.monotonic() + (timeout if timeout is not None else self._timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HuntsmanError(ErrorKind.TIMEOUT, "timed out waiting for job")
            job = self.get_job(job_id, timeout=remaining)
            if job.status in ("completed", "failed"):
                return job
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

    def crawl(
        self,
        url: str,
        *,
        limit: int | None = None,
        max_depth: int | None = None,
        scrape_options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CrawlStartResult:
        payload: dict[str, Any] = {"url": url}
        if limit is not None:
            payload["limit"] = limit
        if max_depth is not None:
            payload["maxDepth"] = max_depth
        if scrape_options:
            payload["scrapeOptions"] = scrape_options
        status, parsed = self._request("POST", "/v1/crawl", payload, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected crawl response", status=status)
        return CrawlStartResult(id=parsed["id"])

    def get_crawl(self, crawl_id: str, *, offset: int = 0, timeout: float | None = None) -> CrawlResult:
        path = f"/v1/crawl/{urllib.parse.quote(crawl_id, safe='')}"
        if offset > 0:
            path += f"?offset={offset}"
        status, parsed = self._request("GET", path, None, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected crawl status response", status=status)
        return CrawlResult.from_dict(parsed)

    def wait_for_crawl(
        self,
        crawl_id: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = None,
    ) -> CrawlResult:
        deadline = time.monotonic() + (timeout if timeout is not None else self._timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HuntsmanError(ErrorKind.TIMEOUT, "timed out waiting for crawl")
            page = self.get_crawl(crawl_id, offset=0, timeout=remaining)
            if page.status in ("completed", "failed"):
                jobs = list(page.jobs)
                next_offset = page.next
                while next_offset is not None:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise HuntsmanError(ErrorKind.TIMEOUT, "timed out fetching crawl pages")
                    more = self.get_crawl(crawl_id, offset=next_offset, timeout=rem)
                    jobs.extend(more.jobs)
                    next_offset = more.next
                return CrawlResult(
                    id=page.id,
                    status=page.status,
                    total=page.total,
                    completed=page.completed,
                    failed=page.failed,
                    jobs=jobs,
                    next=None,
                )
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        authenticate: bool,
        timeout: float | None,
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json"}
        body: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        if authenticate and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        status, resp_headers, text = self._transport(
            method,
            f"{self.endpoint}{path}",
            headers,
            body,
            timeout if timeout is not None else self._timeout,
            self._max_response_bytes,
        )
        return status, _decode_response(status, resp_headers, text)


class AsyncHuntsmanClient:
    def __init__(
        self,
        endpoint: str,
        *,
        token: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        http_client: Any | None = None,
    ) -> None:
        if httpx is None and http_client is None:
            raise RuntimeError("httpx is required for AsyncHuntsmanClient")
        self.endpoint = _validate_origin(endpoint)
        self._token = token.strip() if token and token.strip() else None
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=False,
        )

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> AsyncHuntsmanClient | None:
        cfg = _read_env_config(env)
        if cfg is None:
            return None
        endpoint, token = cfg
        return cls(endpoint, token=token, **kwargs)

    async def __aenter__(self) -> AsyncHuntsmanClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def health(self, *, timeout: float | None = None) -> HealthResult:
        status, parsed = await self._request("GET", "/health", None, False, timeout)
        if not isinstance(parsed, dict) or parsed.get("success") is not True:
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected health response", status=status)
        return HealthResult(success=True)

    async def scrape(
        self,
        url: str,
        *,
        formats: list[str] | None = None,
        wait_for: int | None = None,
        wait_selector: str | None = None,
        timeout: int | None = None,
        max_age: int | None = None,
        only_main_content: bool | None = None,
        request_timeout: float | None = None,
    ) -> ScrapeResult:
        payload: dict[str, Any] = {
            "url": url,
            **_clean_scrape_options(
                formats=formats,
                wait_for=wait_for,
                wait_selector=wait_selector,
                timeout=timeout,
                max_age=max_age,
                only_main_content=only_main_content,
            ),
        }
        status, parsed = await self._request("POST", "/v1/scrape", payload, True, request_timeout)
        return _parse_scrape_result(status, parsed)

    async def scrape_and_wait(
        self,
        url: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        **kwargs: Any,
    ) -> ScrapeResult:
        res = await self.scrape(url, **kwargs)
        if res.status == "completed":
            return res
        assert res.id is not None
        job = await self.wait_for_job(res.id, poll_interval=poll_interval, timeout=kwargs.get("request_timeout"))
        if job.status == "failed" or job.data is None:
            raise HuntsmanError(
                ErrorKind.SCRAPE_FAILED,
                job.error or "scrape failed",
                status=422,
                job_id=job.id,
            )
        return ScrapeResult(status="completed", id=job.id, cached=job.cached, data=job.data)

    async def batch(
        self,
        urls: list[str],
        *,
        scrape_options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> BatchResult:
        payload: dict[str, Any] = {"urls": urls}
        if scrape_options:
            payload["scrapeOptions"] = scrape_options
        status, parsed = await self._request("POST", "/v1/batch", payload, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("jobs"), list):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected batch response", status=status)
        return BatchResult(jobs=[Job.from_dict(j) for j in parsed["jobs"]])

    async def get_job(self, job_id: str, *, timeout: float | None = None) -> Job:
        status, parsed = await self._request(
            "GET", f"/v1/jobs/{urllib.parse.quote(job_id, safe='')}", None, True, timeout
        )
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected job response", status=status)
        return Job.from_dict(parsed)

    async def wait_for_job(
        self,
        job_id: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = None,
    ) -> Job:
        deadline = time.monotonic() + (timeout if timeout is not None else self._timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HuntsmanError(ErrorKind.TIMEOUT, "timed out waiting for job")
            job = await self.get_job(job_id, timeout=remaining)
            if job.status in ("completed", "failed"):
                return job
            await asyncio.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

    async def crawl(
        self,
        url: str,
        *,
        limit: int | None = None,
        max_depth: int | None = None,
        scrape_options: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CrawlStartResult:
        payload: dict[str, Any] = {"url": url}
        if limit is not None:
            payload["limit"] = limit
        if max_depth is not None:
            payload["maxDepth"] = max_depth
        if scrape_options:
            payload["scrapeOptions"] = scrape_options
        status, parsed = await self._request("POST", "/v1/crawl", payload, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected crawl response", status=status)
        return CrawlStartResult(id=parsed["id"])

    async def get_crawl(self, crawl_id: str, *, offset: int = 0, timeout: float | None = None) -> CrawlResult:
        path = f"/v1/crawl/{urllib.parse.quote(crawl_id, safe='')}"
        if offset > 0:
            path += f"?offset={offset}"
        status, parsed = await self._request("GET", path, None, True, timeout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("id"), str):
            raise HuntsmanError(ErrorKind.INVALID_RESPONSE, "unexpected crawl status response", status=status)
        return CrawlResult.from_dict(parsed)

    async def wait_for_crawl(
        self,
        crawl_id: str,
        *,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        timeout: float | None = None,
    ) -> CrawlResult:
        deadline = time.monotonic() + (timeout if timeout is not None else self._timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HuntsmanError(ErrorKind.TIMEOUT, "timed out waiting for crawl")
            page = await self.get_crawl(crawl_id, offset=0, timeout=remaining)
            if page.status in ("completed", "failed"):
                jobs = list(page.jobs)
                next_offset = page.next
                while next_offset is not None:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise HuntsmanError(ErrorKind.TIMEOUT, "timed out fetching crawl pages")
                    more = await self.get_crawl(crawl_id, offset=next_offset, timeout=rem)
                    jobs.extend(more.jobs)
                    next_offset = more.next
                return CrawlResult(
                    id=page.id,
                    status=page.status,
                    total=page.total,
                    completed=page.completed,
                    failed=page.failed,
                    jobs=jobs,
                    next=None,
                )
            await asyncio.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None,
        authenticate: bool,
        timeout: float | None,
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json"}
        content: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            content = json.dumps(payload).encode("utf-8")
        if authenticate and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            async with self._client.stream(
                method,
                f"{self.endpoint}{path}",
                headers=headers,
                content=content,
                timeout=timeout if timeout is not None else self._timeout,
            ) as resp:
                if 300 <= resp.status_code < 400:
                    raise HuntsmanError(
                        ErrorKind.UNREACHABLE,
                        f"redirects are not allowed (HTTP {resp.status_code})",
                        status=resp.status_code,
                    )
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > self._max_response_bytes:
                        raise HuntsmanError(
                            ErrorKind.RESPONSE_TOO_LARGE,
                            f"response exceeded {self._max_response_bytes} bytes",
                            status=resp.status_code,
                        )
                    chunks.append(chunk)
                text = b"".join(chunks).decode("utf-8", errors="replace")
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status_code, _decode_response(resp.status_code, resp_headers, text)
        except HuntsmanError:
            raise
        except Exception as exc:
            if httpx is not None and isinstance(exc, httpx.TimeoutException):
                raise HuntsmanError(ErrorKind.TIMEOUT, str(exc)) from exc
            raise HuntsmanError(ErrorKind.UNREACHABLE, str(exc)) from exc
