import { readFileSync } from "node:fs";
import { HuntsmanError, type HuntsmanErrorKind } from "./errors.ts";
import type {
  BatchRequest,
  BatchResult,
  CallOptions,
  CompletedScrapeResult,
  CrawlRequest,
  CrawlResult,
  CrawlStartResult,
  HealthResult,
  Job,
  ScrapeOptions,
  ScrapeRequest,
  ScrapeResult,
  WaitOptions,
} from "./types.ts";

export const DEFAULT_TIMEOUT_MS = 60_000;
export const DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024;
export const DEFAULT_POLL_INTERVAL_MS = 250;

export interface HuntsmanClientOptions {
  endpoint: string | URL;
  token?: string;
  timeoutMs?: number;
  maxResponseBytes?: number;
  fetch?: typeof globalThis.fetch;
}

function validateOrigin(raw: string | URL): string {
  const input = typeof raw === "string" ? raw.trim() : raw.href;
  let url: URL;
  try {
    url = new URL(input);
  } catch {
    throw new Error("endpoint must be a valid HTTP(S) origin");
  }
  if (
    (url.protocol !== "http:" && url.protocol !== "https:") ||
    url.username !== "" ||
    url.password !== "" ||
    url.search !== "" ||
    url.hash !== "" ||
    url.pathname !== "/"
  ) {
    throw new Error(
      "endpoint must be an HTTP(S) origin without credentials, query, fragment, or path",
    );
  }
  return url.origin;
}

function cleanScrapeOptions(options?: ScrapeOptions): Record<string, unknown> {
  if (!options) return {};
  const out: Record<string, unknown> = {};
  if (options.formats !== undefined) out.formats = options.formats;
  if (options.waitFor !== undefined) out.waitFor = options.waitFor;
  if (options.waitSelector !== undefined) out.waitSelector = options.waitSelector;
  if (options.timeout !== undefined) out.timeout = options.timeout;
  if (options.maxAge !== undefined) out.maxAge = options.maxAge;
  if (options.onlyMainContent !== undefined) out.onlyMainContent = options.onlyMainContent;
  return out;
}

function parseRetryAfterMs(header: string | null): number | undefined {
  if (!header) return undefined;
  const seconds = Number(header.trim());
  if (Number.isFinite(seconds) && seconds >= 0) {
    return Math.round(seconds * 1000);
  }
  const dateMs = Date.parse(header);
  if (!Number.isNaN(dateMs)) {
    return Math.max(0, dateMs - Date.now());
  }
  return undefined;
}

function isAbortOrTimeout(err: unknown): boolean {
  return err instanceof Error && (err.name === "TimeoutError" || err.name === "AbortError");
}

function statusToKind(status: number): HuntsmanErrorKind {
  switch (status) {
    case 400:
      return "invalid_request";
    case 401:
      return "unauthorized";
    case 404:
      return "not_found";
    case 422:
      return "scrape_failed";
    case 429:
      return "rate_limited";
    default:
      return status >= 500 ? "server_error" : "invalid_request";
  }
}

async function readBoundedText(response: Response, maxBytes: number): Promise<string> {
  const lengthHeader = response.headers.get("content-length");
  if (lengthHeader !== null) {
    const length = Number(lengthHeader);
    if (Number.isFinite(length) && length > maxBytes) {
      await response.body?.cancel().catch(() => {});
      throw new HuntsmanError({
        kind: "response_too_large",
        message: `response exceeded ${maxBytes} bytes`,
        status: response.status,
      });
    }
  }
  if (!response.body) {
    const text = await response.text();
    if (Buffer.byteLength(text, "utf8") > maxBytes) {
      throw new HuntsmanError({
        kind: "response_too_large",
        message: `response exceeded ${maxBytes} bytes`,
        status: response.status,
      });
    }
    return text;
  }
  const chunks: Uint8Array[] = [];
  let total = 0;
  for await (const chunk of response.body as AsyncIterable<Uint8Array>) {
    total += chunk.byteLength;
    if (total > maxBytes) {
      await response.body.cancel().catch(() => {});
      throw new HuntsmanError({
        kind: "response_too_large",
        message: `response exceeded ${maxBytes} bytes`,
        status: response.status,
      });
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

async function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) {
    throw new HuntsmanError({ kind: "timeout", message: "request aborted", cause: signal.reason });
  }
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new HuntsmanError({ kind: "timeout", message: "request aborted", cause: signal?.reason }));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

export class HuntsmanClient {
  readonly endpoint: string;
  private readonly token?: string;
  private readonly timeoutMs: number;
  private readonly maxResponseBytes: number;
  private readonly fetchImpl: typeof globalThis.fetch;

  constructor(options: HuntsmanClientOptions) {
    this.endpoint = validateOrigin(options.endpoint);
    this.token = options.token?.trim() || undefined;
    this.timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    this.maxResponseBytes = options.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES;
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
  }

  static fromEnv(
    env: Record<string, string | undefined> = process.env,
    overrides?: Omit<HuntsmanClientOptions, "endpoint" | "token">,
  ): HuntsmanClient | null {
    const endpoint = env.HUNTSMAN_ENDPOINT?.trim();
    if (!endpoint) return null;
    let token = env.HUNTSMAN_TOKEN?.trim();
    if (!token && env.HUNTSMAN_TOKEN_FILE?.trim()) {
      token = readFileSync(env.HUNTSMAN_TOKEN_FILE.trim(), "utf8").trim();
    }
    return new HuntsmanClient({
      ...overrides,
      endpoint,
      token: token || undefined,
    });
  }

  async health(options?: CallOptions): Promise<HealthResult> {
    const { body } = await this.requestJson("GET", "/health", undefined, false, options);
    if (!body || typeof body !== "object" || (body as { success?: unknown }).success !== true) {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected health response",
      });
    }
    return { success: true };
  }

  async scrape(request: ScrapeRequest, options?: CallOptions): Promise<ScrapeResult> {
    const payload: Record<string, unknown> = {
      url: request.url,
      ...cleanScrapeOptions(request),
    };
    const { status, body } = await this.requestJson("POST", "/v1/scrape", payload, true, options);
    if (!body || typeof body !== "object") {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected scrape response",
        status,
      });
    }
    const obj = body as Record<string, unknown>;
    if (status === 202 || obj.status === "pending") {
      if (typeof obj.id !== "string" || !obj.id) {
        throw new HuntsmanError({
          kind: "invalid_response",
          message: "pending scrape response missing job id",
          status,
        });
      }
      return { status: "pending", id: obj.id, cached: false };
    }
    if (obj.success !== true || !obj.data || typeof obj.data !== "object") {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: typeof obj.error === "string" ? obj.error : "unexpected scrape response",
        status,
      });
    }
    const result: CompletedScrapeResult = {
      status: "completed",
      cached: Boolean(obj.cached),
      data: obj.data as CompletedScrapeResult["data"],
    };
    if (typeof obj.id === "string" && obj.id) {
      result.id = obj.id;
    }
    return result;
  }

  async scrapeAndWait(request: ScrapeRequest, options?: WaitOptions): Promise<CompletedScrapeResult> {
    const result = await this.scrape(request, options);
    if (result.status === "completed") {
      return result;
    }
    const job = await this.waitForJob(result.id, options);
    if (job.status === "failed" || !job.data) {
      throw new HuntsmanError({
        kind: "scrape_failed",
        message: job.error || "scrape failed",
        status: 422,
        jobId: job.id,
      });
    }
    return {
      status: "completed",
      id: job.id,
      cached: job.cached,
      data: job.data,
    };
  }

  async batch(request: BatchRequest, options?: CallOptions): Promise<BatchResult> {
    const payload: Record<string, unknown> = { urls: request.urls };
    const scrapeOptions = cleanScrapeOptions(request.scrapeOptions);
    if (Object.keys(scrapeOptions).length > 0) {
      payload.scrapeOptions = scrapeOptions;
    }
    const { status, body } = await this.requestJson("POST", "/v1/batch", payload, true, options);
    if (!body || typeof body !== "object" || !Array.isArray((body as { jobs?: unknown }).jobs)) {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected batch response",
        status,
      });
    }
    return { jobs: (body as { jobs: Job[] }).jobs };
  }

  async getJob(id: string, options?: CallOptions): Promise<Job> {
    const { status, body } = await this.requestJson(
      "GET",
      `/v1/jobs/${encodeURIComponent(id)}`,
      undefined,
      true,
      options,
    );
    if (!body || typeof body !== "object" || typeof (body as { id?: unknown }).id !== "string") {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected job response",
        status,
      });
    }
    return body as Job;
  }

  async waitForJob(id: string, options?: WaitOptions): Promise<Job> {
    const interval = options?.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    const deadlineSignal = this.composeSignal(options);
    while (true) {
      const job = await this.getJob(id, { ...options, signal: deadlineSignal });
      if (job.status === "completed" || job.status === "failed") {
        return job;
      }
      await sleep(interval, deadlineSignal);
    }
  }

  async crawl(request: CrawlRequest, options?: CallOptions): Promise<CrawlStartResult> {
    const payload: Record<string, unknown> = { url: request.url };
    if (request.limit !== undefined) payload.limit = request.limit;
    if (request.maxDepth !== undefined) payload.maxDepth = request.maxDepth;
    const scrapeOptions = cleanScrapeOptions(request.scrapeOptions);
    if (Object.keys(scrapeOptions).length > 0) {
      payload.scrapeOptions = scrapeOptions;
    }
    const { status, body } = await this.requestJson("POST", "/v1/crawl", payload, true, options);
    if (!body || typeof body !== "object" || typeof (body as { id?: unknown }).id !== "string") {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected crawl response",
        status,
      });
    }
    return { id: (body as { id: string }).id };
  }

  async getCrawl(id: string, offset = 0, options?: CallOptions): Promise<CrawlResult> {
    const query = offset > 0 ? `?offset=${encodeURIComponent(String(offset))}` : "";
    const { status, body } = await this.requestJson(
      "GET",
      `/v1/crawl/${encodeURIComponent(id)}${query}`,
      undefined,
      true,
      options,
    );
    if (!body || typeof body !== "object" || typeof (body as { id?: unknown }).id !== "string") {
      throw new HuntsmanError({
        kind: "invalid_response",
        message: "unexpected crawl status response",
        status,
      });
    }
    return body as CrawlResult;
  }

  async waitForCrawl(id: string, options?: WaitOptions): Promise<CrawlResult> {
    const interval = options?.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    const deadlineSignal = this.composeSignal(options);
    while (true) {
      const page = await this.getCrawl(id, 0, { ...options, signal: deadlineSignal });
      if (page.status === "completed" || page.status === "failed") {
        const jobs = [...page.jobs];
        let next = page.next;
        while (next !== undefined) {
          const more = await this.getCrawl(id, next, { ...options, signal: deadlineSignal });
          jobs.push(...more.jobs);
          next = more.next;
        }
        return { ...page, jobs, next: undefined };
      }
      await sleep(interval, deadlineSignal);
    }
  }

  private composeSignal(options?: CallOptions): AbortSignal {
    const timeout = AbortSignal.timeout(options?.timeoutMs ?? this.timeoutMs);
    return options?.signal ? AbortSignal.any([options.signal, timeout]) : timeout;
  }

  private async requestJson(
    method: string,
    path: string,
    payload: Record<string, unknown> | undefined,
    authenticate: boolean,
    options?: CallOptions,
  ): Promise<{ status: number; body: unknown }> {
    const headers: Record<string, string> = { accept: "application/json" };
    if (payload !== undefined) {
      headers["content-type"] = "application/json";
    }
    if (authenticate && this.token) {
      headers.authorization = `Bearer ${this.token}`;
    }
    const signal = this.composeSignal(options);
    const maxBytes = options?.maxResponseBytes ?? this.maxResponseBytes;
    let response: Response;
    try {
      response = await this.fetchImpl(new URL(path, this.endpoint), {
        method,
        headers,
        body: payload !== undefined ? JSON.stringify(payload) : undefined,
        redirect: "error",
        signal,
      });
    } catch (err) {
      if (isAbortOrTimeout(err)) {
        throw new HuntsmanError({
          kind: "timeout",
          message: err instanceof Error ? err.message : "request timed out",
          cause: err,
        });
      }
      throw new HuntsmanError({
        kind: "unreachable",
        message: err instanceof Error ? err.message : "request failed",
        cause: err,
      });
    }

    const text = await readBoundedText(response, maxBytes);
    let parsed: unknown;
    try {
      parsed = text ? JSON.parse(text) : undefined;
    } catch (err) {
      if (!response.ok) {
        throw new HuntsmanError({
          kind: statusToKind(response.status),
          message: `HTTP ${response.status}`,
          status: response.status,
          retryAfterMs: parseRetryAfterMs(response.headers.get("retry-after")),
          cause: err,
        });
      }
      throw new HuntsmanError({
        kind: "invalid_response",
        message: `non-JSON response (${response.status})`,
        status: response.status,
        cause: err,
      });
    }

    if (!response.ok) {
      const errObj = parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : {};
      const message = typeof errObj.error === "string" && errObj.error ? errObj.error : `HTTP ${response.status}`;
      const jobId = typeof errObj.id === "string" && errObj.id ? errObj.id : undefined;
      throw new HuntsmanError({
        kind: statusToKind(response.status),
        message,
        status: response.status,
        jobId,
        retryAfterMs: parseRetryAfterMs(response.headers.get("retry-after")),
      });
    }

    return { status: response.status, body: parsed };
  }
}
