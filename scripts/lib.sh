#!/usr/bin/env bash
# Sourced by the other scripts: export each pin in cluster/versions.env unless the environment already sets it.
set -euo pipefail
while IFS='=' read -r key value; do
  [[ -z "$key" || "$key" == \#* ]] && continue
  [ -n "${!key:-}" ] || export "$key=$value"
done < "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/cluster/versions.env"

# The install scripts change the whole cluster kubectl points at. Refuse anything but a kind cluster, so a forgotten
# context switch can't install schedulers into a real one. GSB_ALLOW_ANY_CONTEXT=1 overrides, for a test cluster.
require_kind_context() {
  local context
  context="$(kubectl config current-context 2>/dev/null || true)"
  if [[ "$context" != kind-* && "${GSB_ALLOW_ANY_CONTEXT:-}" != 1 ]]; then
    echo "refusing to install into context '${context:-none}': not a kind cluster (GSB_ALLOW_ANY_CONTEXT=1 overrides)" >&2
    exit 1
  fi
}

# fetch_checked URL SHA256: download URL to a new temporary file and print its path, only if the file's SHA-256 is the
# pinned one. Use it in an assignment (f="$(fetch_checked ...)"), so set -e stops the script when the check fails.
fetch_checked() {
  local url="$1" want="$2" out got
  out="$(mktemp)"
  curl -fsSL --retry 3 -o "$out" "$url"
  got="$( (sha256sum "$out" 2>/dev/null || shasum -a 256 "$out") | cut -d' ' -f1)"
  if [[ "$got" != "$want" ]]; then
    echo "refusing $url: its SHA-256 is $got, cluster/versions.env pins $want" >&2
    rm -f "$out"
    return 1
  fi
  echo "$out"
}
