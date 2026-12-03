# `@tulipfarm/huntsman-sdk`

[![npm](https://img.shields.io/npm/v/@tulipfarm/huntsman-sdk?style=flat-square&color=188038)](https://www.npmjs.com/package/@tulipfarm/huntsman-sdk)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-0a0a0a?style=flat-square)](https://github.com/TulipFarm/huntsman/blob/main/LICENSE)
[![Node >= 20](https://img.shields.io/badge/node-%3E%3D20-188038?style=flat-square)](https://nodejs.org)

Zero-dependency TypeScript & JavaScript HTTP client SDK for [Huntsman](https://huntsman.tulipfarm.ai) — the self-hosted web scraper powered by Go and Lightpanda.

[Huntsman Website](https://huntsman.tulipfarm.ai) · [Server & Docs](https://github.com/TulipFarm/huntsman) · [Issues](https://github.com/TulipFarm/huntsman/issues) · [TulipFarm](https://tulipfarm.ai)

## Install

```sh
pnpm add @tulipfarm/huntsman-sdk
# or
npm install @tulipfarm/huntsman-sdk
```

Requires Node.js `>= 20` (uses the built-in `fetch` API and `AbortSignal`).

## Quick start

```ts
import { HuntsmanClient } from "@tulipfarm/huntsman-sdk";

const client = new HuntsmanClient({
  endpoint: "http://127.0.0.1:8080",
  token: process.env.HUNTSMAN_TOKEN,
});

const result = await client.scrapeAndWait({
  url: "https://example.com",
  onlyMainContent: true,
});

console.log(result.data.metadata.title);
console.log(result.data.markdown);
```

### Configure from environment variables

`HuntsmanClient.fromEnv()` reads `HUNTSMAN_ENDPOINT` and `HUNTSMAN_TOKEN` (or `HUNTSMAN_TOKEN_FILE`), returning `null` if `HUNTSMAN_ENDPOINT` is unset:

```ts
const client = HuntsmanClient.fromEnv();
if (!client) {
  throw new Error("Set HUNTSMAN_ENDPOINT to connect to Huntsman");
}
```

## API Reference

### `new HuntsmanClient(options)`

| Option | Type | Default | Description |
| --- | --- | --- | --- |
| `endpoint` | `string \| URL` | required | HTTP(S) origin of your Huntsman server (no path, query, fragment, or credentials) |
| `token` | `string` | `undefined` | Optional Bearer token for authenticated endpoints |
| `timeoutMs` | `number` | `60000` | Default request and wait timeout in milliseconds (`DEFAULT_TIMEOUT_MS`) |
| `maxResponseBytes` | `number` | `8388608` | Maximum response body size in bytes, 8 MiB (`DEFAULT_MAX_RESPONSE_BYTES`) |
| `fetch` | `typeof fetch` | `globalThis.fetch` | Custom `fetch` implementation |

Redirects are disabled (`redirect: "error"`) so credentials are never forwarded to another host.

### Methods

All methods accept an optional `CallOptions` (`{ signal?, timeoutMs?, maxResponseBytes? }`). Polling methods (`scrapeAndWait`, `waitForJob`, `waitForCrawl`) accept `WaitOptions`, which adds `pollIntervalMs` (default `250`, `DEFAULT_POLL_INTERVAL_MS`).

- **`health(options?)`** → `Promise<HealthResult>` — Checks `GET /health` without sending credentials.
- **`scrape(request, options?)`** → `Promise<ScrapeResult>` — Calls `POST /v1/scrape`. Returns either `{ status: "completed", cached, data, id? }` or `{ status: "pending", id, cached: false }` when queued (`HTTP 202`).
- **`scrapeAndWait(request, options?)`** → `Promise<CompletedScrapeResult>` — Calls `scrape()` and automatically polls `waitForJob()` if the server queues the request. Throws `HuntsmanError` (`kind: "scrape_failed"`) if the job fails.
- **`batch(request, options?)`** → `Promise<BatchResult>` — Calls `POST /v1/batch` with `{ urls, scrapeOptions? }`.
- **`getJob(id, options?)`** → `Promise<Job>` — Fetches a single job via `GET /v1/jobs/:id`.
- **`waitForJob(id, options?)`** → `Promise<Job>` — Polls `getJob()` until `status` is `"completed"` or `"failed"`.
- **`crawl(request, options?)`** → `Promise<CrawlStartResult>` — Starts a crawl via `POST /v1/crawl` with `{ url, limit?, maxDepth?, scrapeOptions? }` and returns `{ id }`.
- **`getCrawl(id, offset?, options?)`** → `Promise<CrawlResult>` — Fetches crawl progress and a page of jobs via `GET /v1/crawl/:id`.
- **`waitForCrawl(id, options?)`** → `Promise<CrawlResult>` — Polls `getCrawl()` until complete and automatically follows `next` offsets to return all jobs.

### Scrape options

`ScrapeOptions` can be passed directly on `ScrapeRequest`, or inside `scrapeOptions` on `BatchRequest` and `CrawlRequest`:

| Field | Type | Description |
| --- | --- | --- |
| `formats` | `("markdown")[]` | Output formats to extract |
| `waitFor` | `number` | Extra wait time in milliseconds after load |
| `waitSelector` | `string` | CSS selector to wait for before extracting |
| `timeout` | `number` | Server-side scrape timeout in milliseconds |
| `maxAge` | `number` | Cache TTL override in milliseconds (`0` bypasses cache) |
| `onlyMainContent` | `boolean` | Strip navigation, footers, and chrome |

### Batch scraping

```ts
const { jobs } = await client.batch({
  urls: ["https://example.com", "https://example.org"],
  scrapeOptions: { onlyMainContent: true },
});

const completed = await Promise.all(
  jobs.map((job) =>
    job.status === "completed" ? job : client.waitForJob(job.id),
  ),
);
```

### Crawling a site

```ts
const { id } = await client.crawl({
  url: "https://docs.example.com",
  limit: 25,
  maxDepth: 2,
  scrapeOptions: { onlyMainContent: true },
});

const crawl = await client.waitForCrawl(id, {
  pollIntervalMs: 500,
  timeoutMs: 120_000,
});

for (const job of crawl.jobs) {
  if (job.status === "completed" && job.data) {
    console.log(job.data.metadata.sourceURL, job.data.markdown.length);
  }
}
```

### Error handling

All transport, HTTP, validation, and scrape failures throw `HuntsmanError`:

```ts
import { HuntsmanError } from "@tulipfarm/huntsman-sdk";

try {
  await client.scrapeAndWait({ url: "https://example.com" });
} catch (err) {
  if (err instanceof HuntsmanError) {
    console.error(err.kind, err.status, err.message);
    if (err.retryable) {
      // rate_limited, timeout, unreachable, or server_error
      console.log("Retry after (ms):", err.retryAfterMs);
    }
  }
}
```

`HuntsmanError.kind` is one of: `invalid_request`, `unauthorized`, `not_found`, `scrape_failed`, `rate_limited`, `server_error`, `response_too_large`, `timeout`, `unreachable`, `invalid_response`.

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
