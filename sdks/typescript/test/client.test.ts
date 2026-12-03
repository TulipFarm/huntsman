import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { HuntsmanClient, HuntsmanError } from "../src/index.ts";

async function listen(
  t: test.TestContext,
  handler: (req: IncomingMessage, res: ServerResponse) => void | Promise<void>,
): Promise<string> {
  const server = createServer((req, res) => {
    void Promise.resolve(handler(req, res)).catch((err) => {
      res.statusCode = 500;
      res.end(String(err));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(async () => {
    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
  });
  const addr = server.address();
  assert.ok(addr && typeof addr === "object");
  return `http://127.0.0.1:${addr.port}`;
}

async function readJson(req: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  return chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : undefined;
}

const sampleDoc = {
  markdown: "# Example\n\nHello world",
  links: ["https://example.com/about"],
  metadata: {
    title: "Example",
    sourceURL: "https://example.com/",
    statusCode: 200,
    fetchedAt: "2026-10-27T06:10:48Z",
    engine: "lightpanda",
  },
};

test("validates endpoint origin", () => {
  assert.throws(() => new HuntsmanClient({ endpoint: "not-a-url" }));
  assert.throws(() => new HuntsmanClient({ endpoint: "ftp://example.com" }));
  assert.throws(() => new HuntsmanClient({ endpoint: "https://user:pass@example.com" }));
  assert.throws(() => new HuntsmanClient({ endpoint: "https://example.com/api" }));
  assert.throws(() => new HuntsmanClient({ endpoint: "https://example.com?a=1" }));
  const client = new HuntsmanClient({ endpoint: "https://huntsman.example.com/" });
  assert.equal(client.endpoint, "https://huntsman.example.com");
});

test("fromEnv reads endpoint, token, and token file", (t) => {
  assert.equal(HuntsmanClient.fromEnv({}), null);
  const dir = mkdtempSync(join(tmpdir(), "huntsman-sdk-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const tokenFile = join(dir, "token");
  writeFileSync(tokenFile, "file-secret\n");
  const client = HuntsmanClient.fromEnv({
    HUNTSMAN_ENDPOINT: "https://huntsman.example.com",
    HUNTSMAN_TOKEN_FILE: tokenFile,
  });
  assert.ok(client);
  assert.equal(client.endpoint, "https://huntsman.example.com");
});

test("health skips auth and scrape sends bearer token with redirect error", async () => {
  const calls: Array<{ url: string; init: RequestInit | undefined }> = [];
  const client = new HuntsmanClient({
    endpoint: "https://huntsman.example.com",
    token: "secret-123",
    fetch: async (input, init) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      calls.push({ url, init });
      if (url.endsWith("/health")) {
        return Response.json({ success: true });
      }
      return Response.json({ success: true, id: "j1", cached: false, data: sampleDoc });
    },
  });

  const health = await client.health();
  assert.deepEqual(health, { success: true });
  const scrape = await client.scrape({
    url: "https://example.com",
    formats: ["markdown"],
    onlyMainContent: true,
    timeout: 20000,
    maxAge: 0,
  });
  assert.equal(scrape.status, "completed");
  assert.equal(scrape.id, "j1");
  assert.equal(scrape.data.markdown, sampleDoc.markdown);

  assert.equal(calls.length, 2);
  const [healthCall, scrapeCall] = calls;
  assert.equal((healthCall.init?.headers as Record<string, string>).authorization, undefined);
  assert.equal(healthCall.init?.redirect, "error");
  assert.equal((scrapeCall.init?.headers as Record<string, string>).authorization, "Bearer secret-123");
  assert.equal(scrapeCall.init?.redirect, "error");
  assert.deepEqual(JSON.parse(String(scrapeCall.init?.body)), {
    url: "https://example.com",
    formats: ["markdown"],
    onlyMainContent: true,
    timeout: 20000,
    maxAge: 0,
  });
});

test("handles pending 202, scrapeAndWait, batch, crawl, and pagination", async (t) => {
  let jobPolls = 0;
  let crawlPolls = 0;
  const endpoint = await listen(t, async (req, res) => {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    res.setHeader("content-type", "application/json");
    if (req.method === "POST" && url.pathname === "/v1/scrape") {
      const body = (await readJson(req)) as { url: string };
      if (body.url.endsWith("/slow")) {
        res.writeHead(202).end(JSON.stringify({ success: true, id: "slow-1", status: "pending" }));
        return;
      }
      if (body.url.endsWith("/fail")) {
        res.writeHead(422).end(JSON.stringify({ success: false, id: "fail-1", error: "blocked" }));
        return;
      }
      res.end(JSON.stringify({ success: true, cached: true, data: sampleDoc }));
      return;
    }
    if (req.method === "GET" && url.pathname === "/v1/jobs/slow-1") {
      jobPolls += 1;
      if (jobPolls === 1) {
        res.end(JSON.stringify({ id: "slow-1", status: "running", cached: false }));
        return;
      }
      res.end(JSON.stringify({ id: "slow-1", status: "completed", cached: false, data: sampleDoc }));
      return;
    }
    if (req.method === "POST" && url.pathname === "/v1/batch") {
      const body = (await readJson(req)) as { urls: string[] };
      res.writeHead(202).end(
        JSON.stringify({
          success: true,
          jobs: body.urls.map((_, i) => ({ id: `b-${i}`, status: "pending", cached: false })),
        }),
      );
      return;
    }
    if (req.method === "POST" && url.pathname === "/v1/crawl") {
      res.writeHead(202).end(JSON.stringify({ success: true, id: "c-1" }));
      return;
    }
    if (req.method === "GET" && url.pathname === "/v1/crawl/c-1") {
      const offset = Number(url.searchParams.get("offset") ?? "0");
      if (offset === 0) {
        crawlPolls += 1;
        if (crawlPolls === 1) {
          res.end(
            JSON.stringify({
              id: "c-1",
              status: "running",
              total: 2,
              completed: 0,
              failed: 0,
              jobs: [],
            }),
          );
          return;
        }
        res.end(
          JSON.stringify({
            id: "c-1",
            status: "completed",
            total: 2,
            completed: 2,
            failed: 0,
            jobs: [{ id: "cj-1", status: "completed", cached: false, data: sampleDoc }],
            next: 1,
          }),
        );
        return;
      }
      res.end(
        JSON.stringify({
          id: "c-1",
          status: "completed",
          total: 2,
          completed: 2,
          failed: 0,
          jobs: [{ id: "cj-2", status: "completed", cached: false, data: sampleDoc }],
        }),
      );
      return;
    }
    res.writeHead(404).end(JSON.stringify({ success: false, error: "not found" }));
  });

  const client = new HuntsmanClient({ endpoint });

  const cached = await client.scrape({ url: "https://example.com" });
  assert.equal(cached.status, "completed");
  assert.equal(cached.cached, true);
  assert.equal(cached.id, undefined);

  const pending = await client.scrape({ url: "https://example.com/slow" });
  assert.deepEqual(pending, { status: "pending", id: "slow-1", cached: false });

  const waited = await client.scrapeAndWait({ url: "https://example.com/slow" }, { pollIntervalMs: 10 });
  assert.equal(waited.status, "completed");
  assert.equal(waited.id, "slow-1");
  assert.equal(jobPolls, 2);

  await assert.rejects(
    () => client.scrape({ url: "https://example.com/fail" }),
    (err: unknown) => {
      assert.ok(err instanceof HuntsmanError);
      assert.equal(err.kind, "scrape_failed");
      assert.equal(err.status, 422);
      assert.equal(err.jobId, "fail-1");
      assert.equal(err.retryable, false);
      return true;
    },
  );

  const batch = await client.batch({ urls: ["https://example.com/a", "https://example.com/b"] });
  assert.equal(batch.jobs.length, 2);

  const started = await client.crawl({ url: "https://example.com", limit: 10, maxDepth: 1 });
  assert.equal(started.id, "c-1");
  const crawl = await client.waitForCrawl("c-1", { pollIntervalMs: 10 });
  assert.equal(crawl.status, "completed");
  assert.equal(crawl.jobs.length, 2);
  assert.equal(crawl.next, undefined);
});

test("enforces maxResponseBytes and parses 429 Retry-After", async (t) => {
  const endpoint = await listen(t, (req, res) => {
    if (req.url === "/v1/jobs/huge") {
      res.setHeader("content-type", "application/json");
      res.end(JSON.stringify({ id: "huge", status: "completed", cached: false, data: { markdown: "x".repeat(4096) } }));
      return;
    }
    res.setHeader("content-type", "application/json");
    res.setHeader("retry-after", "2");
    res.writeHead(429).end(JSON.stringify({ success: false, error: "queue is full; retry later" }));
  });

  const client = new HuntsmanClient({ endpoint, maxResponseBytes: 512 });

  await assert.rejects(
    () => client.getJob("huge"),
    (err: unknown) => err instanceof HuntsmanError && err.kind === "response_too_large",
  );

  await assert.rejects(
    () => client.scrape({ url: "https://example.com" }),
    (err: unknown) => {
      assert.ok(err instanceof HuntsmanError);
      assert.equal(err.kind, "rate_limited");
      assert.equal(err.status, 429);
      assert.equal(err.retryAfterMs, 2000);
      assert.equal(err.retryable, true);
      return true;
    },
  );
});
