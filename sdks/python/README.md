# `huntsman-sdk`

[![PyPI](https://img.shields.io/pypi/v/huntsman-sdk?style=flat-square&color=188038)](https://pypi.org/project/huntsman-sdk/)
[![Python >= 3.10](https://img.shields.io/badge/python-%3E%3D3.10-188038?style=flat-square)](https://www.python.org)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-0a0a0a?style=flat-square)](https://github.com/TulipFarm/huntsman/blob/main/LICENSE)

Python HTTP client SDK for [Huntsman](https://huntsman.tulipfarm.ai) — the self-hosted web scraper powered by Go and Lightpanda. Includes both synchronous (`HuntsmanClient`) and asynchronous (`AsyncHuntsmanClient`) clients with typed dataclasses.

[Huntsman Website](https://huntsman.tulipfarm.ai) · [Server & Docs](https://github.com/TulipFarm/huntsman) · [Issues](https://github.com/TulipFarm/huntsman/issues) · [TulipFarm](https://tulipfarm.ai)

## Install

```sh
pip install huntsman-sdk
```

Requires Python `>= 3.10`.

## Quick start

### Synchronous client

```python
import os
from huntsman_sdk import HuntsmanClient

client = HuntsmanClient(
    "http://127.0.0.1:8080",
    token=os.environ.get("HUNTSMAN_TOKEN"),
)

result = client.scrape_and_wait("https://example.com", only_main_content=True)
assert result.data is not None
print(result.data.metadata.title)
print(result.data.markdown)
```

### Asynchronous client

```python
import asyncio
import os
from huntsman_sdk import AsyncHuntsmanClient

async def main() -> None:
    async with AsyncHuntsmanClient(
        "http://127.0.0.1:8080",
        token=os.environ.get("HUNTSMAN_TOKEN"),
    ) as client:
        result = await client.scrape_and_wait("https://example.com", only_main_content=True)
        if result.data:
            print(result.data.markdown)

asyncio.run(main())
```

### Configure from environment variables

`from_env()` reads `HUNTSMAN_ENDPOINT` and `HUNTSMAN_TOKEN` (or `HUNTSMAN_TOKEN_FILE`), returning `None` if `HUNTSMAN_ENDPOINT` is unset:

```python
client = HuntsmanClient.from_env()
# or async:
async_client = AsyncHuntsmanClient.from_env()
```

## API Reference

### Client configuration

Both `HuntsmanClient` and `AsyncHuntsmanClient` accept:

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `endpoint` | `str` | required | HTTP(S) origin of your Huntsman server (no path, query, fragment, or credentials) |
| `token` | `str \| None` | `None` | Optional Bearer token for authenticated endpoints |
| `timeout` | `float` | `60.0` | Default request and polling timeout in seconds (`DEFAULT_TIMEOUT`) |
| `max_response_bytes` | `int` | `8388608` | Maximum response size in bytes, 8 MiB (`DEFAULT_MAX_RESPONSE_BYTES`) |

Redirects are disabled so Bearer tokens are never forwarded to another host.

### Methods

All methods are available on both `HuntsmanClient` (sync) and `AsyncHuntsmanClient` (`async`/`await`):

- **`health(*, timeout=None)`** → `HealthResult` — Checks `GET /health` without sending credentials.
- **`scrape(url, *, formats=None, wait_for=None, wait_selector=None, timeout=None, max_age=None, only_main_content=None, request_timeout=None)`** → `ScrapeResult` — Calls `POST /v1/scrape`. Returns `status="completed"` with `data: Document` or `status="pending"` with `id` when queued (`HTTP 202`).
- **`scrape_and_wait(url, *, poll_interval=0.25, **kwargs)`** → `ScrapeResult` — Calls `scrape()` and automatically polls `wait_for_job()` if queued. Raises `HuntsmanError` (`ErrorKind.SCRAPE_FAILED`) on failure.
- **`batch(urls, *, scrape_options=None, timeout=None)`** → `BatchResult` — Calls `POST /v1/batch`.
- **`get_job(job_id, *, timeout=None)`** → `Job` — Fetches job state via `GET /v1/jobs/{job_id}`.
- **`wait_for_job(job_id, *, poll_interval=0.25, timeout=None)`** → `Job` — Polls `get_job()` until `status` is `"completed"` or `"failed"`.
- **`crawl(url, *, limit=None, max_depth=None, scrape_options=None, timeout=None)`** → `CrawlStartResult` — Starts a crawl via `POST /v1/crawl` and returns `CrawlStartResult(id=...)`.
- **`get_crawl(crawl_id, *, offset=0, timeout=None)`** → `CrawlResult` — Fetches crawl progress and one page of jobs via `GET /v1/crawl/{crawl_id}`.
- **`wait_for_crawl(crawl_id, *, poll_interval=0.25, timeout=None)`** → `CrawlResult` — Polls `get_crawl()` until complete and follows all `next` pagination offsets.

### Batch scraping

```python
batch = client.batch(
    ["https://example.com", "https://example.org"],
    scrape_options={"onlyMainContent": True},
)

for job in batch.jobs:
    done = job if job.status == "completed" else client.wait_for_job(job.id)
    if done.data:
        print(done.data.metadata.source_url, len(done.data.markdown))
```

### Crawling a site

```python
started = client.crawl(
    "https://docs.example.com",
    limit=25,
    max_depth=2,
    scrape_options={"onlyMainContent": True},
)

crawl = client.wait_for_crawl(started.id, poll_interval=0.5, timeout=120.0)
for job in crawl.jobs:
    if job.status == "completed" and job.data:
        print(job.data.metadata.source_url, job.data.metadata.title)
```

### Error handling

All transport, HTTP, validation, and scrape errors raise `HuntsmanError`:

```python
from huntsman_sdk import ErrorKind, HuntsmanError

try:
    client.scrape_and_wait("https://example.com")
except HuntsmanError as err:
    print(err.kind, err.status, err)
    if err.retryable:
        # RATE_LIMITED, TIMEOUT, UNREACHABLE, or SERVER_ERROR
        print("Retry after (s):", err.retry_after)
    if err.kind == ErrorKind.SCRAPE_FAILED:
        print("Failed job:", err.job_id)
```

`ErrorKind` values: `INVALID_REQUEST`, `UNAUTHORIZED`, `NOT_FOUND`, `SCRAPE_FAILED`, `RATE_LIMITED`, `SERVER_ERROR`, `RESPONSE_TOO_LARGE`, `TIMEOUT`, `UNREACHABLE`, `INVALID_RESPONSE`.

## License

Apache-2.0. See [LICENSE](https://github.com/TulipFarm/huntsman/blob/main/LICENSE).

---

## More from TulipFarm

<p align="center">
  <a href="https://tulipfarm.ai">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://tulipfarm.ai/banners/tulipfarm-readme-footer-dark.svg" />
      <img src="https://tulipfarm.ai/banners/tulipfarm-readme-footer.svg" alt="TulipFarm — Build and run business operations with agents" width="100%" />
    </picture>
  </a>
</p>

| Project | Description |
| --- | --- |
| [**TulipFarm**](https://github.com/TulipFarm/tulipfarm) | Open-source workspace for business operations with agents, records, knowledge & workflows |
| [**Huntsman**](https://github.com/TulipFarm/huntsman) | Self-hosted Go + Lightpanda web scraper with Firecrawl-compatible API & MCP server |
| [**Keep**](https://github.com/TulipFarm/keep) | Open-source memory and knowledge server for AI agents, written in Rust |
| [**Spawnbox**](https://github.com/TulipFarm/spawnbox) | Self-hosted microVM sandboxes (Firecracker & gVisor) for AI agents, written in Rust |
| [**Sprõut**](https://github.com/TulipFarm/sprout) | Accessible React 19 + Base UI + Tailwind CSS 4 component library |
