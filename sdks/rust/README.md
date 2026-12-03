# `huntsman-rs`

[![crates.io](https://img.shields.io/crates/v/huntsman-rs?style=flat-square&color=188038&logo=rust)](https://crates.io/crates/huntsman-rs)
[![docs.rs](https://img.shields.io/docsrs/huntsman-rs?style=flat-square)](https://docs.rs/huntsman-rs)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-0a0a0a?style=flat-square)](https://github.com/TulipFarm/huntsman/blob/main/LICENSE)

Async Rust HTTP client SDK for [Huntsman](https://huntsman.tulipfarm.ai) — the self-hosted web scraper powered by Go and Lightpanda. Built on `reqwest` (`rustls-tls`) and `tokio`.

[Huntsman Website](https://huntsman.tulipfarm.ai) · [Server & Docs](https://github.com/TulipFarm/huntsman) · [Issues](https://github.com/TulipFarm/huntsman/issues) · [TulipFarm](https://tulipfarm.ai)

## Install

```sh
cargo add huntsman-rs
```

Or add to `Cargo.toml` (MSRV: Rust `1.85`, edition `2024`):

```toml
[dependencies]
huntsman-rs = "0.1"
```

## Quick start

```rust
use huntsman_rs::{HuntsmanClient, HuntsmanConfig, ScrapeRequest, ScrapeResult, WaitOptions};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let config = HuntsmanConfig::new("http://127.0.0.1:8080")?
        .token(std::env::var("HUNTSMAN_TOKEN").unwrap_or_default());
    let client = HuntsmanClient::new(config)?;

    let mut req = ScrapeRequest::new("https://example.com");
    req.only_main_content = Some(true);

    if let ScrapeResult::Completed { data, .. } =
        client.scrape_and_wait(&req, WaitOptions::default()).await?
    {
        println!("{}", data.metadata.title);
        println!("{}", data.markdown);
    }
    Ok(())
}
```

### Configure from environment variables

`HuntsmanClient::from_env()` (and `HuntsmanConfig::from_env()`) reads `HUNTSMAN_ENDPOINT` and `HUNTSMAN_TOKEN` (or `HUNTSMAN_TOKEN_FILE`), returning `Ok(None)` when `HUNTSMAN_ENDPOINT` is unset:

```rust
use huntsman_rs::HuntsmanClient;

let client = HuntsmanClient::from_env()?
    .expect("HUNTSMAN_ENDPOINT must be set");
```

## API Reference

### `HuntsmanConfig`

| Builder method | Default | Description |
| --- | --- | --- |
| `HuntsmanConfig::new(endpoint)` | required | Validates an HTTP(S) origin (no path, query, fragment, or credentials) |
| `.token(token)` | `None` | Optional Bearer token (`Debug` output redacts the token) |
| `.connect_timeout(duration)` | `10s` (`DEFAULT_CONNECT_TIMEOUT`) | TCP/TLS connect timeout |
| `.timeout(duration)` | `60s` (`DEFAULT_TIMEOUT`) | Per-request timeout |
| `.max_response_bytes(limit)` | `8 MiB` (`DEFAULT_MAX_RESPONSE_BYTES`) | Maximum response body size |

Redirects are disabled (`reqwest::redirect::Policy::none()`) so credentials are never forwarded to another host.

### `HuntsmanClient` methods

- **`health(&self)`** → `Result<HealthResult>` — Checks `GET /health` without sending credentials.
- **`scrape(&self, req: &ScrapeRequest)`** → `Result<ScrapeResult>` — Calls `POST /v1/scrape`. Returns `ScrapeResult::Completed { id, cached, data }` or `ScrapeResult::Pending { id }` when queued (`HTTP 202`).
- **`scrape_and_wait(&self, req: &ScrapeRequest, opts: WaitOptions)`** → `Result<ScrapeResult>` — Calls `scrape()` and automatically polls `wait_for_job()` if queued. Returns `Err(HuntsmanError { kind: ErrorKind::ScrapeFailed, .. })` if the job fails.
- **`batch(&self, req: &BatchRequest)`** → `Result<BatchResult>` — Calls `POST /v1/batch`.
- **`get_job(&self, id: &str)`** → `Result<Job>` — Fetches job state via `GET /v1/jobs/{id}`.
- **`wait_for_job(&self, id: &str, opts: WaitOptions)`** → `Result<Job>` — Polls `get_job()` until `"completed"` or `"failed"`.
- **`crawl(&self, req: &CrawlRequest)`** → `Result<CrawlStartResult>` — Starts a crawl via `POST /v1/crawl`.
- **`get_crawl(&self, id: &str, offset: u32)`** → `Result<CrawlResult>` — Fetches crawl status and a page of jobs via `GET /v1/crawl/{id}`.
- **`wait_for_crawl(&self, id: &str, opts: WaitOptions)`** → `Result<CrawlResult>` — Polls `get_crawl()` until complete and follows all `next` offsets to return every job.

`WaitOptions::default()` uses `poll_interval: 250ms` and `timeout: 60s`.

### Batch scraping

```rust
use huntsman_rs::{BatchRequest, ScrapeOptions, WaitOptions};

let batch = client
    .batch(&BatchRequest {
        urls: vec!["https://example.com".into(), "https://example.org".into()],
        scrape_options: Some(ScrapeOptions {
            only_main_content: Some(true),
            ..Default::default()
        }),
    })
    .await?;

for job in batch.jobs {
    let done = if job.status == "completed" {
        job
    } else {
        client.wait_for_job(&job.id, WaitOptions::default()).await?
    };
    if let Some(doc) = done.data {
        println!("{}: {} chars", doc.metadata.source_url, doc.markdown.len());
    }
}
```

### Crawling a site

```rust
use std::time::Duration;
use huntsman_rs::{CrawlRequest, ScrapeOptions, WaitOptions};

let mut req = CrawlRequest::new("https://docs.example.com");
req.limit = Some(25);
req.max_depth = Some(2);
req.scrape_options = Some(ScrapeOptions {
    only_main_content: Some(true),
    ..Default::default()
});

let started = client.crawl(&req).await?;
let crawl = client
    .wait_for_crawl(
        &started.id,
        WaitOptions {
            poll_interval: Duration::from_millis(500),
            timeout: Duration::from_secs(120),
        },
    )
    .await?;

for job in crawl.jobs {
    if let Some(doc) = job.data {
        println!("{} — {}", doc.metadata.source_url, doc.metadata.title);
    }
}
```

### Error handling

`HuntsmanError` exposes `kind: ErrorKind`, `message: String`, `status: Option<u16>`, `job_id: Option<String>`, `retry_after: Option<Duration>`, and `retryable() -> bool`:

```rust
use huntsman_rs::{ErrorKind, ScrapeRequest};

match client.scrape(&ScrapeRequest::new("https://example.com")).await {
    Ok(res) => println!("{res:?}"),
    Err(err) if err.retryable() => {
        eprintln!("Transient {:?} (retry after {:?}): {}", err.kind, err.retry_after, err.message);
    }
    Err(err) if err.kind == ErrorKind::ScrapeFailed => {
        eprintln!("Scrape failed (job {:?}): {}", err.job_id, err.message);
    }
    Err(err) => eprintln!("Error: {err}"),
}
```

`ErrorKind` variants: `InvalidRequest`, `Unauthorized`, `NotFound`, `ScrapeFailed`, `RateLimited`, `ServerError`, `ResponseTooLarge`, `Timeout`, `Unreachable`, `InvalidResponse`.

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
