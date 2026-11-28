#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
OUT_DIR="${2:-/var/lib/spraypoint-campaigns/results}"
mkdir -p "$OUT_DIR/logs"

STATUS_FILE="$OUT_DIR/status.tsv"
if [ ! -f "$STATUS_FILE" ]; then
  printf "campaign\tstatus\tduration_s\tfinished_at\n" > "$STATUS_FILE"
fi

echo "[$(date -Is)] Starting sokk-02 overnight campaigns in $REPO_DIR -> $OUT_DIR"

FLAKE_REF="path:${REPO_DIR}"
export NIX_CONFIG="experimental-features = nix-command flakes"

# Pre-build shared binaries once so parallel KVM workers never contend on Cargo.
echo "[$(date -Is)] Pre-building shared spraypointd + flowlet-bpf..."
nix build --no-link "${FLAKE_REF}#spraypointd" "${FLAKE_REF}#flowlet-bpf"

run_aggregate() {
  if command -v python3 >/dev/null 2>&1; then
    python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_REPORT.md" || true
  else
    nix develop "${FLAKE_REF}" -c python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_REPORT.md" || true
  fi
}

run_one() {
  local name="$1"
  local log="$OUT_DIR/logs/${name}.log"
  local out="$OUT_DIR/${name}"
  if [ -e "$out/results/spraypoint-results/results.json" ]; then
    echo "[$(date -Is)] SKIP $name (already completed)"
    return 0
  fi
  local t0
  t0=$(date +%s)
  echo "[$(date -Is)] START $name"
  if nix build "${FLAKE_REF}#${name}" -L -o "$out" >"$log" 2>&1; then
    local dt=$(( $(date +%s) - t0 ))
    echo "[$(date -Is)] PASS  $name (${dt}s)"
    printf "%s\tPASS\t%d\t%s\n" "$name" "$dt" "$(date -Is)" >> "$STATUS_FILE"
  else
    local dt=$(( $(date +%s) - t0 ))
    echo "[$(date -Is)] FAIL  $name (${dt}s) -- see $log"
    printf "%s\tFAIL\t%d\t%s\n" "$name" "$dt" "$(date -Is)" >> "$STATUS_FILE"
  fi
}

run_pool() {
  local max_jobs="$1"
  shift
  local pids=()
  for name in "$@"; do
    while [ "${#pids[@]}" -ge "$max_jobs" ]; do
      wait -n || true
      local alive=()
      for p in "${pids[@]}"; do
        if kill -0 "$p" 2>/dev/null; then
          alive+=("$p")
        fi
      done
      pids=("${alive[@]}")
    done
    run_one "$name" &
    pids+=("$!")
  done
  for p in "${pids[@]}"; do
    wait "$p" || true
  done
  run_aggregate
}

# Wave 1 (8 vCPUs each, 3 concurrent = 24 vCPUs): Core multi-seed + Topology + FCT + Failure + Degree + AQM
run_pool 3 \
  campaign-2-expander-16 \
  campaign-2-clos-16-4 \
  campaign-2-clos-16-6 \
  campaign-2-fattree-k6 \
  campaign-4-fct-expander \
  campaign-4-fct-clos \
  campaign-5-failure-16 \
  campaign-5-failure-32 \
  campaign-1-seed1 \
  campaign-1-seed3 \
  campaign-1-seed4 \
  campaign-1-seed5 \
  campaign-1-seed6 \
  campaign-3-scale-32 \
  campaign-2-clos-32-6 \
  campaign-7-deg4 \
  campaign-7-deg8 \
  campaign-6-aqm-ce250 \
  campaign-6-aqm-ce500 \
  campaign-6-aqm-ce1000 \
  campaign-6-aqm-ce2000 \
  campaign-6-aqm-codel

# Wave 2 (12 vCPUs each, 2 concurrent = 24 vCPUs): High-BDP + 64-router fabric
run_pool 2 \
  campaign-6-bdp-100m \
  campaign-6-bdp-250m \
  campaign-3-scale-64

# Wave 3 (16 vCPUs / 48 GB RAM, solo for clean non-contended measurements): 128-router levels=2 fabric!
run_pool 1 \
  campaign-3-scale-128

echo "[$(date -Is)] All overnight campaigns finished! Report: $OUT_DIR/CAMPAIGN_REPORT.md"
