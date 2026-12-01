# ADR 0002: Worker Pool Sizing and API Key Authentication

## Status

Accepted

## Context

Huntsman runs as a single self-hosted binary in containers and on laptops, and exposes an HTTP/MCP
API that may be shared across multiple clients.

1. **Default concurrency.** Over-provisioning browser workers causes OOM kills in memory-constrained
   containers, while under-provisioning leaves CPU cores idle.
2. **Key rotation and timing safety.** Operators rotating from a single `HUNTSMAN_TOKEN` to named
   `HUNTSMAN_TOKENS` could accidentally leave an old single token active, and early-exit token
   comparison could leak key positions via response timing.

## Decision

1. **Container-aware worker sizing (`src/cmd/huntsman/workers.go`).** Size the default browser pool
   at 16 workers per available CPU core (matching benchmark saturation at 16–22 pages/core), capped
   by available memory divided by 96 MB (providing headroom above the ~70 MB observed peak per
   worker). Memory limits take the smaller of physical memory and cgroup v1/v2 limits, ignoring
   cgroup v1's near-`2^63` sentinel for unlimited memory.
2. **Mutually exclusive token config and full-scan constant-time auth (`src/internal/engine/access.go`).**
   Reject configurations that set both `HUNTSMAN_TOKEN` and `HUNTSMAN_TOKENS` at startup. During
   request authentication, compare the `Authorization` header against every configured key using
   `crypto/subtle.ConstantTimeCompare` without returning early, and log only the key's name.

## Consequences

- Default container deployments scale to CPU/memory limits automatically without manual tuning.
- Key rotation fails loudly on misconfiguration and avoids timing side-channels across keys.
