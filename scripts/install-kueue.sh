#!/usr/bin/env bash
# Install Kueue from its release manifest and wait for the controller (and its webhook) to be ready.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
require_kind_context
require_matching_pins KUEUE_VERSION KUEUE_MANIFEST_SHA256
manifest="$(fetch_checked "https://github.com/kubernetes-sigs/kueue/releases/download/$KUEUE_VERSION/manifests.yaml" \
  "$KUEUE_MANIFEST_SHA256")"
kubectl apply --server-side -f "$manifest"
kubectl -n kueue-system wait --for=condition=Available deployment/kueue-controller-manager --timeout=300s
echo "kueue $KUEUE_VERSION ready"
