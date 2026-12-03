# Huntsman Go SDK

[![Go Reference](https://pkg.go.dev/badge/github.com/tulipfarm/huntsman/sdks/go.svg)](https://pkg.go.dev/github.com/tulipfarm/huntsman/sdks/go)
[![Go >= 1.24](https://img.shields.io/badge/go-%3E%3D1.24-188038?style=flat-square&logo=go&logoColor=white)](https://go.dev)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-0a0a0a?style=flat-square)](https://github.com/TulipFarm/huntsman/blob/main/LICENSE)

Zero-dependency Go HTTP client SDK for [Huntsman](https://huntsman.tulipfarm.ai) — the self-hosted web scraper powered by Go and Lightpanda. Uses only the Go standard library.

[Huntsman Website](https://huntsman.tulipfarm.ai) · [Server & Docs](https://github.com/TulipFarm/huntsman) · [Issues](https://github.com/TulipFarm/huntsman/issues) · [TulipFarm](https://tulipfarm.ai)

## Install

```sh
go get github.com/tulipfarm/huntsman/sdks/go
```

Requires Go `>= 1.24`.

## Quick start

```go
package main

import (
	"context"
	"fmt"
	"log"
	"os"

	huntsman "github.com/tulipfarm/huntsman/sdks/go"
)

func main() {
	client, err := huntsman.NewClient(
		"http://127.0.0.1:8080",
		huntsman.WithToken(os.Getenv("HUNTSMAN_TOKEN")),
	)
	if err != nil {
		log.Fatal(err)
	}

	res, err := client.ScrapeAndWait(context.Background(), huntsman.ScrapeRequest{
		URL:             "https://example.com",
		OnlyMainContent: huntsman.Bool(true),
	}, nil)
	if err != nil {
		log.Fatal(err)
	}

	fmt.Println(res.Data.Metadata.Title)
	fmt.Println(res.Data.Markdown)
}
```

### Configure from environment variables

`huntsman.FromEnv()` reads `HUNTSMAN_ENDPOINT` and `HUNTSMAN_TOKEN` (or `HUNTSMAN_TOKEN_FILE`), returning `(nil, nil)` if `HUNTSMAN_ENDPOINT` is unset:

```go
client, err := huntsman.FromEnv()
if err != nil {
	log.Fatal(err)
}
if client == nil {
	log.Fatal("HUNTSMAN_ENDPOINT is not set")
}
```

## API Reference

### Client options

`NewClient(endpoint string, opts ...Option)` validates that `endpoint` is an HTTP(S) origin without path, query, fragment, or credentials, and rejects HTTP redirects by default so Bearer tokens are never forwarded to another host.

| Option | Default | Description |
| --- | --- | --- |
| `WithToken(token)` | none | Bearer token sent on authenticated requests |
| `WithTimeout(d)` | `60s` (`DefaultTimeout`) | Default HTTP client timeout |
| `WithMaxResponseBytes(n)` | `8 MiB` (`DefaultMaxResponseBytes`) | Maximum response body size in bytes |
| `WithHTTPClient(hc)` | internal `*http.Client` | Custom `*http.Client` |

### Methods

All methods accept a `context.Context` for cancellation and deadlines. Polling methods accept an optional `*WaitOptions` (`&WaitOptions{PollInterval: ...}`, default `250ms` / `DefaultPollInterval`).

- **`Health(ctx)`** → `(HealthResult, error)` — Checks `GET /health` without sending credentials.
- **`Scrape(ctx, req)`** → `(ScrapeResult, error)` — Calls `POST /v1/scrape`. Returns `Status == "completed"` with `Data *Document`, or `Status == "pending"` with `ID` when queued (`HTTP 202`).
- **`ScrapeAndWait(ctx, req, opts)`** → `(ScrapeResult, error)` — Calls `Scrape` and polls `WaitForJob` if queued. Returns `*Error` with `Kind == ErrScrapeFailed` on failure.
- **`Batch(ctx, req)`** → `(BatchResult, error)` — Calls `POST /v1/batch`.
- **`GetJob(ctx, id)`** → `(Job, error)` — Fetches job state via `GET /v1/jobs/{id}`.
- **`WaitForJob(ctx, id, opts)`** → `(Job, error)` — Polls `GetJob` until `Status` is `"completed"` or `"failed"`.
- **`Crawl(ctx, req)`** → `(CrawlStartResult, error)` — Starts a crawl via `POST /v1/crawl`.
- **`GetCrawl(ctx, id, offset)`** → `(CrawlResult, error)` — Fetches crawl progress and a page of jobs via `GET /v1/crawl/{id}`.
- **`WaitForCrawl(ctx, id, opts)`** → `(CrawlResult, error)` — Polls `GetCrawl` until complete and follows all `Next` offsets to collect every job.

Pointer helpers `huntsman.Bool(v)` and `huntsman.Int64(v)` are provided for optional fields (`OnlyMainContent`, `MaxAge`).

### Batch scraping

```go
batch, err := client.Batch(ctx, huntsman.BatchRequest{
	URLs: []string{"https://example.com", "https://example.org"},
	ScrapeOptions: &huntsman.ScrapeOptions{
		OnlyMainContent: huntsman.Bool(true),
	},
})
if err != nil {
	log.Fatal(err)
}

for _, job := range batch.Jobs {
	if job.Status != "completed" {
		job, err = client.WaitForJob(ctx, job.ID, nil)
		if err != nil {
			log.Fatal(err)
		}
	}
	if job.Data != nil {
		fmt.Println(job.Data.Metadata.SourceURL, len(job.Data.Markdown))
	}
}
```

### Crawling a site

```go
started, err := client.Crawl(ctx, huntsman.CrawlRequest{
	URL:      "https://docs.example.com",
	Limit:    25,
	MaxDepth: 2,
	ScrapeOptions: &huntsman.ScrapeOptions{
		OnlyMainContent: huntsman.Bool(true),
	},
})
if err != nil {
	log.Fatal(err)
}

crawl, err := client.WaitForCrawl(ctx, started.ID, &huntsman.WaitOptions{
	PollInterval: 500 * time.Millisecond,
})
if err != nil {
	log.Fatal(err)
}

for _, job := range crawl.Jobs {
	if job.Status == "completed" && job.Data != nil {
		fmt.Println(job.Data.Metadata.SourceURL, job.Data.Metadata.Title)
	}
}
```

### Error handling

API and transport errors return `*huntsman.Error` (checkable with `errors.As`):

```go
var herr *huntsman.Error
if errors.As(err, &herr) {
	fmt.Printf("kind=%s status=%d msg=%s\n", herr.Kind, herr.Status, herr.Message)
	if herr.Retryable() {
		// ErrRateLimited, ErrTimeout, ErrUnreachable, or ErrServerError
		fmt.Println("retry after:", herr.RetryAfter)
	}
}
```

`ErrorKind` constants: `ErrInvalidRequest`, `ErrUnauthorized`, `ErrNotFound`, `ErrScrapeFailed`, `ErrRateLimited`, `ErrServerError`, `ErrResponseTooLarge`, `ErrTimeout`, `ErrUnreachable`, `ErrInvalidResponse`.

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
