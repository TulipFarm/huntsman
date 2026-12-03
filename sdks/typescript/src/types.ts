export type ScrapeFormat = "markdown";

export interface ScrapeOptions {
  formats?: ScrapeFormat[];
  waitFor?: number;
  waitSelector?: string;
  timeout?: number;
  maxAge?: number;
  onlyMainContent?: boolean;
}

export interface ScrapeRequest extends ScrapeOptions {
  url: string;
}

export interface Metadata {
  title: string;
  sourceURL: string;
  statusCode: number;
  fetchedAt: string;
  engine: string;
  htmlTokens?: number;
  markdownTokens?: number;
  description?: string;
  publishedTime?: string;
  publishedDate?: string;
}

export interface Document {
  markdown: string;
  links: string[];
  metadata: Metadata;
}

export type JobStatus = "pending" | "running" | "completed" | "failed" | (string & {});

export interface Job {
  id: string;
  status: JobStatus;
  data?: Document;
  error?: string;
  cached: boolean;
  crawlId?: string;
  depth?: number;
}

export interface CompletedScrapeResult {
  status: "completed";
  id?: string;
  cached: boolean;
  data: Document;
}

export interface PendingScrapeResult {
  status: "pending";
  id: string;
  cached: false;
}

export type ScrapeResult = CompletedScrapeResult | PendingScrapeResult;

export interface BatchRequest {
  urls: string[];
  scrapeOptions?: ScrapeOptions;
}

export interface BatchResult {
  jobs: Job[];
}

export interface CrawlRequest {
  url: string;
  limit?: number;
  maxDepth?: number;
  scrapeOptions?: ScrapeOptions;
}

export interface CrawlStartResult {
  id: string;
}

export interface CrawlResult {
  id: string;
  status: string;
  total: number;
  completed: number;
  failed: number;
  jobs: Job[];
  next?: number;
}

export interface HealthResult {
  success: true;
}

export interface CallOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  maxResponseBytes?: number;
}

export interface WaitOptions extends CallOptions {
  pollIntervalMs?: number;
}
