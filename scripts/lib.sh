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
