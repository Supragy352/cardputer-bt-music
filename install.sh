#!/usr/bin/env bash
# Install or update BT Music on the CardputerZero from the latest GitHub release.
# Private repo: export GH_TOKEN=<token with read access> first (or have `gh` logged in).
set -euo pipefail
REPO="${REPO:-Supragy352/cardputer-bt-music}"
TOKEN="${GH_TOKEN:-${GITHUB_TOKEN:-}}"
if [[ -z "$TOKEN" ]] && command -v gh >/dev/null 2>&1; then
  TOKEN="$(gh auth token 2>/dev/null || true)"
fi
AUTH=()
[[ -n "$TOKEN" ]] && AUTH=(-H "Authorization: Bearer $TOKEN")

api="https://api.github.com/repos/$REPO/releases/latest"
json="$(curl -fsSL "${AUTH[@]}" -H "Accept: application/vnd.github+json" "$api")" || {
  echo "Could not read $api (private repo? set GH_TOKEN)" >&2; exit 1; }

# Pick the arm64 .deb asset: its API url (works for private repos) and file name.
read -r asset_url asset_name < <(python3 -c '
import json, sys
for a in json.load(sys.stdin).get("assets", []):
    if a["name"].endswith("_arm64.deb"):
        print(a["url"], a["name"]); break
' <<<"$json")
[[ -n "${asset_url:-}" ]] || { echo "No .deb in the latest release of $REPO" >&2; exit 1; }

tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
echo "Downloading $asset_name"
curl -fL --progress-bar "${AUTH[@]}" -H "Accept: application/octet-stream" "$asset_url" -o "$tmp/$asset_name"
chmod 644 "$tmp/$asset_name"
sudo apt-get install -y "$tmp/$asset_name"
echo "Installed. Open it from the launcher."
