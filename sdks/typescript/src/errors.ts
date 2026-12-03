export const ERROR_KINDS = [
  "invalid_request",
  "unauthorized",
  "not_found",
  "scrape_failed",
  "rate_limited",
  "server_error",
  "response_too_large",
  "timeout",
  "unreachable",
  "invalid_response",
] as const;

export type HuntsmanErrorKind = (typeof ERROR_KINDS)[number];

export interface HuntsmanErrorOptions {
  kind: HuntsmanErrorKind;
  message: string;
  status?: number;
  jobId?: string;
  retryAfterMs?: number;
  cause?: unknown;
}

export class HuntsmanError extends Error {
  readonly kind: HuntsmanErrorKind;
  readonly status?: number;
  readonly jobId?: string;
  readonly retryAfterMs?: number;

  constructor(options: HuntsmanErrorOptions) {
    super(options.message, options.cause !== undefined ? { cause: options.cause } : undefined);
    this.name = "HuntsmanError";
    this.kind = options.kind;
    this.status = options.status;
    this.jobId = options.jobId;
    this.retryAfterMs = options.retryAfterMs;
  }

  get retryable(): boolean {
    return (
      this.kind === "rate_limited" ||
      this.kind === "timeout" ||
      this.kind === "unreachable" ||
      this.kind === "server_error"
    );
  }
}
