#!/usr/bin/env bash
set -euo pipefail

repo=TulipFarm/huntsman
pkg_dir=sdks/rust
manifest="${pkg_dir}/Cargo.toml"
dry_run=false
yes=false

usage() {
  cat <<USAGE
Usage: scripts/release-sdk-rust.sh [--dry-run] [--yes]

Tests and publishes huntsman-rs from origin/main to crates.io,
tags huntsman-rs-vX.Y.Z, and creates a GitHub release.
USAGE
}

for arg in "$@"; do
  case "$arg" in
    --) ;;
    --dry-run) dry_run=true ;;
    -y | --yes) yes=true ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

command -v cargo >/dev/null || { echo "Install Rust/cargo first." >&2; exit 1; }

crate=$(awk '/^\[package\]/{in_pkg=1; next} /^\[/{in_pkg=0} in_pkg && /^name = /{gsub(/"/, "", $3); print $3; exit}' "$manifest")
version=$(awk '/^\[package\]/{in_pkg=1; next} /^\[/{in_pkg=0} in_pkg && /^version = /{gsub(/"/, "", $3); print $3; exit}' "$manifest")
[ -n "$crate" ] && [ -n "$version" ] || { echo "Could not read name/version from ${manifest}." >&2; exit 1; }
tag="${crate}-v${version}"

if ! $dry_run; then
  command -v gh >/dev/null || { echo "Install the GitHub CLI: https://cli.github.com" >&2; exit 1; }
  gh auth status --hostname github.com >/dev/null 2>&1 || { echo "Run gh auth login first." >&2; exit 1; }

  if [ -n "$(git status --porcelain)" ]; then
    echo "Working tree is not clean. Commit or stash changes before releasing." >&2
    exit 1
  fi

  remote=$(git remote -v | awk -v r="$repo" '{ u = tolower($2); sub(/\.git$/, "", u) }
    $3 == "(fetch)" && (u ~ ("[/:]" tolower(r) "$")) { print $1; exit }')
  [ -n "$remote" ] || { echo "No git remote points at $repo." >&2; exit 1; }
  git fetch --quiet --tags "$remote" main

  head=$(git rev-parse HEAD)
  main_sha=$(git rev-parse "$remote/main")
  if [ "$head" != "$main_sha" ]; then
    echo "HEAD (${head:0:7}) does not match ${remote}/main (${main_sha:0:7}). Check out main first." >&2
    exit 1
  fi

  if git rev-parse -q --verify "refs/tags/${tag}" >/dev/null; then
    echo "Tag ${tag} already exists. Bump ${manifest} version first." >&2
    exit 1
  fi

  code=$(git log -1 --format=%H --invert-grep --grep='^chore(release):' "$head")
  ci=$(gh run list --repo "$repo" --workflow ci.yml --commit "$code" --json status,conclusion \
    --jq 'if any(.[]; .conclusion == "success") then "success"
          elif any(.[]; .status != "completed") then "running"
          else "failed" end')
  case "$ci" in
    success) ;;
    running) echo "CI is still running on ${code:0:7}. Try again when it passes." >&2; exit 1 ;;
    *) echo "CI has not passed on ${code:0:7}: https://github.com/$repo/actions/workflows/ci.yml" >&2; exit 1 ;;
  esac
fi

echo "Checking and testing ${crate} v${version}..."
cargo fmt --manifest-path "$manifest" -- --check
cargo clippy --manifest-path "$manifest" --all-targets --locked -- -D warnings
cargo test --manifest-path "$manifest" --locked

echo "Dry-running cargo publish for ${crate} v${version}..."
if $dry_run; then
  cargo publish --manifest-path "$manifest" --dry-run --locked --allow-dirty
  echo "Dry run complete for ${crate} v${version}."
  exit 0
fi

cargo publish --manifest-path "$manifest" --dry-run --locked

notes=$(mktemp)
trap 'rm -f "$notes"' EXIT
prev_tag=$(git describe --tags --abbrev=0 --match "${crate}-v[0-9]*" "$head" 2>/dev/null || true)
range=${prev_tag:+$prev_tag..}$head

if command -v git-cliff >/dev/null; then
  git cliff --tag "$tag" --strip all "$range" --include-path "${pkg_dir}/**" > "$notes" || true
fi
if [ ! -s "$notes" ]; then
  {
    echo "### Changes"
    echo
    git log --format='- %s (%h)' "$range" -- "$pkg_dir"
  } > "$notes"
fi
cat >> "$notes" <<NOTES

### Install

\`\`\`sh
cargo add ${crate}@${version}
\`\`\`
NOTES

echo
echo "Releasing ${crate} v${version} (tag ${tag}) from ${head:0:7}:"
echo
sed 's/^/  /' "$notes"
echo

if ! $yes; then
  read -r -p "Publish ${crate} v${version} to crates.io and create GitHub release ${tag}? [y/N] " answer
  [[ $answer =~ ^[Yy]$ ]] || { echo "Cancelled."; exit 1; }
fi

cargo publish --manifest-path "$manifest" --locked
git tag --annotate "$tag" --message "${crate} v${version}"
git push "$remote" "refs/tags/${tag}"
gh release create "$tag" --repo "$repo" --verify-tag --title "${crate} v${version}" --notes-file "$notes"

echo "Released ${tag}"
echo "  https://crates.io/crates/${crate}/${version}"
echo "  https://github.com/${repo}/releases/tag/${tag}"
