#!/usr/bin/env bash
# Create a GitHub Release for the version already recorded in
# app_server/pyproject.toml. Does not bump the version or build the wheel
# (see scripts/build/build_wheel.sh).
#
# The release description is docs/releases/<version>.md: a short summary
# written for users. CHANGELOG.md keeps the full record of every change.
#
# Prerequisites:
#   - Version, the dated CHANGELOG.md heading and docs/releases/<version>.md
#     committed and pushed to origin/main
#   - gh authenticated with permission to create releases
#
# Usage (from anywhere):
#   ./scripts/publish_github_release.sh            # tag, push, create the release
#   ./scripts/publish_github_release.sh --dry-run  # run the checks and print the
#                                                  # notes; tags and publishes nothing

set -euo pipefail

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ -n "${1:-}" ]]; then
  echo "Usage: $0 [--dry-run]" >&2
  exit 2
fi

# python3 first: a plain `python` is often not on PATH.
PYTHON="${PYTHON:-$(command -v python3 || command -v python || true)}"
if [[ -z "${PYTHON}" ]]; then
  echo "ERROR: python3 not found. Set PYTHON to a Python 3.11+ interpreter." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

if ! command -v gh >/dev/null 2>&1; then
  echo "ERROR: gh CLI not found." >&2
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "ERROR: gh is not logged in. Run: gh auth login" >&2
  exit 1
fi

# --- Version from pyproject.toml (you set this; the script never increments) ---
VERSION="$("${PYTHON}" - <<'PY'
import tomllib
from pathlib import Path
path = Path("app_server/pyproject.toml")
print(tomllib.loads(path.read_text())["project"]["version"])
PY
)"

if [[ ! "${VERSION}" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo "ERROR: version '${VERSION}' is not X.Y.Z.W (LP version X.Y.Z + LPA increment W)." >&2
  exit 1
fi

TAG="v${VERSION}"
echo "Project version: ${VERSION}"
echo "Git tag:         ${TAG}"

# --- Guardrails (a dry run reports them as warnings, so it can preview a release branch) ---
fail() {
  if [[ "${DRY_RUN}" == 1 ]]; then
    echo "WARNING (would stop a real release): $1" >&2
  else
    echo "ERROR: $1" >&2
    exit 1
  fi
}

if [[ -n "$(git status --porcelain)" ]]; then
  git status --short
  fail "working tree is not clean. Commit or stash first."
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "${BRANCH}" != "main" ]]; then
  fail "must be on main (currently '${BRANCH}')."
fi

git fetch origin main --tags

LOCAL="$(git rev-parse HEAD)"
REMOTE="$(git rev-parse origin/main)"
if [[ "${LOCAL}" != "${REMOTE}" ]]; then
  fail "local HEAD (${LOCAL}) is not origin/main (${REMOTE}). Pull/push until they match."
fi

NOTES_FILE="docs/releases/${VERSION}.md"

"${PYTHON}" - "${VERSION}" "${NOTES_FILE}" <<'PY'
import re
import sys
from pathlib import Path

version, notes_path = sys.argv[1], Path(sys.argv[2])
changelog = Path("CHANGELOG.md").read_text()
# The release PR dates the heading: ### [2.4.4.0] — 2026-11-03
heading = re.compile(
    rf"^### \[{re.escape(version)}\](?:\s+[—–-].*)?\s*$",
    re.MULTILINE,
)
if not heading.search(changelog):
    sys.exit(
        f"ERROR: CHANGELOG.md has no heading '### [{version}] — YYYY-MM-DD'. "
        "Rename the .devN heading in the release PR first."
    )
if not notes_path.is_file() or not notes_path.read_text().strip():
    sys.exit(
        f"ERROR: {notes_path} is missing or empty. Write the release summary for "
        "users there in the release PR (see DEV.md, Cutting a release)."
    )
print(f"Release notes: {notes_path} ({len(notes_path.read_text().splitlines())} lines).")
PY

if [[ "${DRY_RUN}" == 1 ]]; then
  echo
  echo "----- ${NOTES_FILE} -----"
  cat "${NOTES_FILE}"
  echo "-------------------------"
  echo "Dry run: no tag created, nothing pushed, no release created."
  exit 0
fi

if git rev-parse -q --verify "refs/tags/${TAG}" >/dev/null; then
  EXISTING_SHA="$(git rev-parse "${TAG}^{commit}")"
  if [[ "${EXISTING_SHA}" != "${LOCAL}" ]]; then
    echo "ERROR: tag ${TAG} already exists and points at ${EXISTING_SHA}, not HEAD." >&2
    echo "Refusing to move the tag." >&2
    exit 1
  fi
  echo "Tag ${TAG} already exists locally and points at HEAD."
else
  git tag -a "${TAG}" -m "lightning-pose-app ${TAG}"
  echo "Created annotated tag ${TAG}."
fi

if git ls-remote --exit-code --tags origin "refs/tags/${TAG}" >/dev/null 2>&1; then
  echo "Tag ${TAG} already exists on origin."
else
  git push origin "refs/tags/${TAG}"
  echo "Pushed ${TAG} to origin."
fi

if gh release view "${TAG}" >/dev/null 2>&1; then
  echo "ERROR: GitHub Release ${TAG} already exists. Not overwriting." >&2
  exit 1
fi

gh release create "${TAG}" \
  --title "${TAG}" \
  --notes-file "${NOTES_FILE}"

echo
echo "GitHub Release ${TAG} created."
echo "PyPI publish is triggered by that release (see .github/workflows/publish.yml)."
echo "Watch: https://github.com/paninski-lab/lightning-pose-app/actions"
