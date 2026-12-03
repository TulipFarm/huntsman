#!/usr/bin/env bash
set -euo pipefail

repo=TulipFarm/huntsman
pkg_dir=sdks/typescript
tag_prefix=huntsman-sdk-ts
dry_run=false
yes=false

usage() {
  cat <<USAGE
Usage: scripts/release-sdk-ts.sh [--dry-run] [--yes]

Builds, tests, and publishes @tulipfarm/huntsman-sdk from origin/main to npm,
tags ${tag_prefix}-vX.Y.Z, and creates a GitHub release.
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

command -v pnpm >/dev/null || { echo "Install pnpm first." >&2; exit 1; }
command -v node >/dev/null || { echo "Install Node.js first." >&2; exit 1; }

version=$(node -p "require('./${pkg_dir}/package.json').version")
pkg_name=$(node -p "require('./${pkg_dir}/package.json').name")
[ -n "$version" ] || { echo "Could not read version from ${pkg_dir}/package.json." >&2; exit 1; }
tag="${tag_prefix}-v${version}"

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
    echo "Tag ${tag} already exists. Bump ${pkg_dir}/package.json version first." >&2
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

echo "Building and testing ${pkg_name} v${version}..."
pnpm --dir "$pkg_dir" install --frozen-lockfile
pnpm --dir "$pkg_dir" run build
pnpm --dir "$pkg_dir" test

echo "Dry-running pnpm publish for ${pkg_name} v${version}..."
pnpm --dir "$pkg_dir" publish --dry-run --no-git-checks

if $dry_run; then
  echo "Dry run complete for ${pkg_name} v${version}."
  exit 0
fi

notes=$(mktemp)
trap 'rm -f "$notes"' EXIT
prev_tag=$(git describe --tags --abbrev=0 --match "${tag_prefix}-v[0-9]*" "$head" 2>/dev/null || true)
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
pnpm add ${pkg_name}@${version}
\`\`\`
NOTES

echo
echo "Releasing ${pkg_name} v${version} (tag ${tag}) from ${head:0:7}:"
echo
sed 's/^/  /' "$notes"
echo

if ! $yes; then
  read -r -p "Publish ${pkg_name} v${version} to npm and create GitHub release ${tag}? [y/N] " answer
  [[ $answer =~ ^[Yy]$ ]] || { echo "Cancelled."; exit 1; }
fi

pnpm --dir "$pkg_dir" publish --access public --no-git-checks
git tag --annotate "$tag" --message "${pkg_name} v${version}"
git push "$remote" "refs/tags/${tag}"
gh release create "$tag" --repo "$repo" --verify-tag --title "${pkg_name} v${version}" --notes-file "$notes"

echo "Released ${tag}"
echo "  https://www.npmjs.com/package/${pkg_name}/v/${version}"
echo "  https://github.com/${repo}/releases/tag/${tag}"
