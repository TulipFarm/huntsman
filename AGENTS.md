# AGENTS.md — Huntsman

> Open-source (Apache-2.0), self-hosted Go web scraper that renders JavaScript with Lightpanda,
> strips ads/trackers/cookie banners, and serves a Firecrawl-compatible `/v1` HTTP API and an MCP
> server (`/mcp`) from a single Go binary with a SQLite queue/cache.

## Hard Rules

1. **Stay strictly OSS-clean.** This is a public Apache-2.0 repository. Never include private
   product details, internal tickets, credentials, or internal links.
2. **SSRF & network safety by default.** Private, loopback, and link-local addresses must stay
   blocked at dial time unless `HUNTSMAN_ALLOW_PRIVATE=true` is explicitly configured. Obey
   `robots.txt` by default (`HUNTSMAN_OBEY_ROBOTS=true`).
3. **Fail loudly on unknown API fields.** Reject unknown JSON request fields so typos surface as
   client errors instead of being silently ignored.
4. **Firecrawl `/v1` API compatibility.** Preserve `/v1/scrape`, `/v1/batch`, `/v1/jobs/{id}`,
   `/v1/crawl`, `/v1/crawl/{id}`, `/mcp`, and `/health` response shapes and status codes.
5. **No unnecessary runtime dependencies.** Keep Huntsman a single Go binary with SQLite — no
   Redis, Playwright, or Chrome requirements.
6. **Releases use `make release`.** Do not tag releases or hand-edit `CHANGELOG.md`; the release
   workflow generates changelog entries, multi-arch GHCR images, and release archives.
7. **No code comments; record architectural decisions in `docs/adr/`.** Non-directive comments are
   banned across repo-owned source files (`.go`, `.py`, `.sh`, `.ts`, `.js`, `.mjs`, `.rs`) and
   enforced by `scripts/check-comments.py` (`scripts/comments-baseline.json`). Preserve only
   shebangs and compiler/linter directives (`//go:embed`, `//go:generate`, `//go:build`,
   `# shellcheck`, `# noqa`, `@ts-expect-error`, etc.). Put non-obvious architectural decisions in
   `docs/adr/`.

## Repository Layout

| Path         | Purpose                                                                      |
| ------------ | ---------------------------------------------------------------------------- |
| `src/`       | Go scraper: `cmd/huntsman` (HTTP/MCP server) and `internal/engine`           |
| `benchmark/` | Speed, memory, and accuracy benchmarks                                       |
| `dataset/`   | URL benchmark datasets and `eval.py` scorer                                  |
| `docs/adr/`  | Architecture Decision Records                                                |
| `site/`      | `huntsman.tulipfarm.ai` Astro landing page, `install.sh`, and `install.md`   |
| `packaging/` | `huntsman` CLI wrapper shipped in release archives                           |
| `scripts/`   | `package.sh`, `release.sh`, and `check-comments.py`                          |

## Commands & Verification

Prerequisites: Go (version in `go.mod`, `1.27`), Docker (for full Lightpanda test suite).

```sh
go build ./...                                             # compile all Go packages
go vet ./...                                               # static checks
go test ./...                                              # unit tests (browser tests skip without browser)
HUNTSMAN_TEST_BROWSER=/path/to/lightpanda go test ./...    # full suite with local Lightpanda
docker build --target test .                               # full test suite with Lightpanda in Docker
```

Run `gofmt -w .` (or `gofmt -l .` to check) before committing Go changes.

## Git Workflow

Work in a feature branch and open a pull request against `main`. Follow Conventional Commits
(`feat:`, `fix:`, `docs:`, `chore:`) since `git-cliff` derives release versions and changelogs
from commit history.
