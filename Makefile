.PHONY: release changelog lint

# make release [BUMP=auto|patch|minor|major|X.Y.Z]: release origin/main from GitHub Actions.
BUMP ?= auto
release:
	@scripts/release.sh $(BUMP)

# Preview the unreleased changelog section (needs git-cliff).
changelog:
	@git cliff --unreleased --bump --strip header

lint:
	@test -z "$$(gofmt -l .)" || (gofmt -l . && exit 1)
	@go vet ./...
	@python3 scripts/check-comments.py
