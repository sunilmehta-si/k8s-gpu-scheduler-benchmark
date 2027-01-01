#!/usr/bin/env bash
# Install KAI Scheduler from its OCI Helm chart (chart tags have no leading v) and wait for its components.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
require_kind_context
require_matching_pins KAI_VERSION KAI_CHART_SHA256
# helm pull writes the chart layer as it is in the registry, so its SHA-256 is the layer's digest; install that file.
dir="$(mktemp -d)"
helm pull oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler --version "$KAI_VERSION" -d "$dir"
chart="$dir/kai-scheduler-$KAI_VERSION.tgz"
got="$( (sha256sum "$chart" 2>/dev/null || shasum -a 256 "$chart") | cut -d' ' -f1)"
if [[ "$got" != "$KAI_CHART_SHA256" ]]; then
  echo "refusing the kai-scheduler $KAI_VERSION chart: its SHA-256 is $got, cluster/versions.env pins $KAI_CHART_SHA256" >&2
  exit 1
fi
helm upgrade -i kai-scheduler "$chart" -n kai-scheduler --create-namespace --wait --timeout 5m
kubectl -n kai-scheduler wait --for=condition=Available deployment --all --timeout=300s
echo "kai-scheduler $KAI_VERSION ready"
