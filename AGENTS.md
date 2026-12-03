# Huntsman — Agent Guide

`CLAUDE.md` symlinks `AGENTS.md` — always edit `AGENTS.md`.

Open-source (Apache-2.0), self-hosted Go web scraper that renders JavaScript with Lightpanda, strips ads/trackers/cookie banners, and serves a Firecrawl-compatible `/v1` HTTP API and `/mcp` server from a single Go binary with a SQLite queue/cache.

## Architectural Invariants

1. **Strictly OSS-clean:** public Apache-2.0 repository — never include private product details, internal tickets, credentials, or internal links.
2. **SSRF & robots safety by default:** block private, loopback, and link-local addresses at dial time unless `HUNTSMAN_ALLOW_PRIVATE=true`; obey `robots.txt` unless `HUNTSMAN_OBEY_ROBOTS=false`.
3. **Fail loudly on unknown API fields:** reject unknown JSON request fields so typos return client errors.
4. **Firecrawl `/v1` API compatibility:** preserve `/v1/scrape`, `/v1/batch`, `/v1/jobs/{id}`, `/v1/crawl`, `/v1/crawl/{id}`, `/mcp`, and `/health` response fields and status codes.
5. **Single binary + SQLite:** do not add Redis, Playwright, or Chrome runtime requirements.
6. **Releases use root `pnpm release` scripts:** release the server/image via `pnpm release` (or `make release`), and SDKs via `pnpm release:sdk:rust`, `pnpm release:sdk:ts`, `pnpm release:sdk:python`, `pnpm release:sdk:go`, or `pnpm release:sdks` (all SDK scripts support `--dry-run`) — never tag releases or hand-edit `CHANGELOG.md` (`git-cliff` derives versions/changelogs from Conventional Commits). Deploy `site/` via `pnpm release:site`.
7. **No code comments:** `python3 scripts/check-comments.py` (`scripts/comments-baseline.json`) bans non-directive comments across `.go`, `.py`, `.sh`, `.ts`, `.js`, `.mjs`, `.rs`. Keep only shebangs and compiler/linter directives (`//go:embed`, `//go:generate`, `//go:build`, `# shellcheck`, `# noqa`, `@ts-expect-error`). Record architectural decisions in `docs/adr/`.

## Repository Layout

```
src/cmd/huntsman/   HTTP & MCP server entry point
src/internal/       Scraper engine, SSRF dialer, robots, SQLite queue/cache
sdks/               Official client SDKs (typescript, python, rust, go)
benchmark/          Speed, memory & accuracy benchmarks
dataset/            URL benchmark datasets & `eval.py` scorer
docs/adr/           Architecture Decision Records
site/               `huntsman.tulipfarm.ai` Astro landing page, `install.sh`, `install.md`
packaging/          `huntsman` CLI wrapper for release archives
scripts/            package.sh, release.sh, release-sdk-*.sh, release-sdks.sh, check-comments.py
```

## Commands

Prerequisites: Go (version in `go.mod`), Docker (for full Lightpanda suite).

```sh
gofmt -l .                                                 # format with `gofmt -w .`
python3 scripts/check-comments.py                          # no-comments check
go build ./...
go vet ./...
go test ./...                                              # unit tests (browser tests skip without browser)
HUNTSMAN_TEST_BROWSER=/path/to/lightpanda go test ./...    # full suite with local Lightpanda
docker build --target test .                               # full suite with Lightpanda in Docker
```

## Git Workflow

Work in a feature branch and open a PR against `main`. Use Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`).
