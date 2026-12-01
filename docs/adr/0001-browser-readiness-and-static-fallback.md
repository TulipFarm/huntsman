# ADR 0001: Browser Readiness Tracking and Static Fallback

## Status

Accepted

## Context

Huntsman renders JavaScript-heavy pages using Lightpanda over CDP, but modern sites present three
recurring challenges:

1. **Unbounded background activity.** Single-page applications run polling timers, analytics
   beacons, long-polling streams, and router link prefetches that prevent naive network-idle checks
   from ever settling.
2. **Bot protection and client-side failures.** Some sites block or misroute Lightpanda's browser
   fingerprint, serve bot challenges on 2xx/4xx responses, or crash in client-side JS frameworks.
3. **Lightpanda CDP behavior.** Lightpanda allows one browser context per CDP connection, downloads
   an entire PDF before reporting its response, leaves `Response.MimeType` empty, and reports a
   script-triggered navigation during load as a `Shutdown` error.

## Decision

1. **In-page readiness tracker (`src/internal/engine/tracker.js`).** Inject a lightweight script
   that tracks only content-producing work: timers with delay `<= 1000ms` and callback chain depth
   `<= 4`, requests open `< 3000ms`, non-prefetch `fetch`/`XHR` (excluding URLs matching links on
   the current document), `postMessage` hops (used by schedulers such as React), and DOM mutations.
   Readiness resolves on `waitSelector`, or once tracked work is empty and quiet for `readySettle`,
   bounded by `settleLimit` and `networkGrace`. Pages where the tracker cannot run (e.g. plain text)
   fall back to a fixed quiet period; HTTP 4xx/5xx pages are extracted immediately without waiting
   for scripts.
2. **Quarter-deadline budget for static fallback (`src/internal/engine/browser.go`, `static.go`).**
   Cap the browser render context to 3/4 of the request deadline so hung Lightpanda renders leave
   time for `fetchStatic`, which fetches raw HTML using Chrome's TLS/HTTP2 fingerprint and applies
   the same main-content stripping rules. Fall back when the browser render fails, returns a bot
   challenge, or hits a client-side framework crash screen (unless a `waitSelector` was requested).
3. **Direct PDF fetch (`src/internal/engine/pdf.go`).** Fetch `.pdf` URLs directly before invoking
   Lightpanda to avoid buffering the whole file in the browser first, and guard the PDF parser with
   `recover()` against panics on malformed inputs.
4. **CDP session and event handling.** Pre-warm one spare CDP session per browser worker. Subscribe
   to network events before navigating, track `finished` request IDs independently because CDP event
   streams can arrive out of order, fall back to the main frame document when `history.replaceState`
   changes the URL, read `Content-Type` headers when `Response.MimeType` is empty, and follow
   `Shutdown` navigation errors via `waitForDocument`.

## Consequences

- Pages with polling, analytics, or router prefetches settle quickly instead of timing out.
- Sites that block headless browser fingerprints still return clean Markdown via the static path.
- If Lightpanda fixes `Response.MimeType` or `Shutdown` navigation reporting in future releases,
  those compatibility paths can be simplified.
