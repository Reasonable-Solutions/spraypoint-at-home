#!/usr/bin/env bash
set -euo pipefail

# Campaign 13 local Equivalent-Cost RoCEv2 runner (8 -> 16 nodes).
# Runs matched Clos / Fat-Tree vs. SprayPoint KVM derivations 2-wide on a 16-core host.

REPO_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
OUT_DIR="${2:-/tmp/spraypoint-c13-results}"
MAX_JOBS="${3:-2}"
mkdir -p "$OUT_DIR/logs"

STATUS_FILE="$OUT_DIR/status.tsv"
if [ ! -f "$STATUS_FILE" ]; then
  printf "campaign\tstatus\tduration_s\tfinished_at\n" > "$STATUS_FILE"
fi

FLAKE_REF="path:${REPO_DIR}"
export NIX_CONFIG="experimental-features = nix-command flakes"

echo "[$(date -Is)] Starting Campaign 13 (Iso-Cost RoCEv2 Showdown: 8 & 16 Hosts, Clos/Fat-Tree vs SprayPoint) in $REPO_DIR -> $OUT_DIR (jobs=${MAX_JOBS})"

echo "[$(date -Is)] Pre-building shared spraypointd + flowlet-bpf + roce-bench..."
nix build --no-link "${FLAKE_REF}#spraypointd" "${FLAKE_REF}#flowlet-bpf" "${FLAKE_REF}#roce-bench"

run_aggregate() {
  if command -v python3 >/dev/null 2>&1; then
    python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/ISOCOST_REPORT.md" || true
  else
    nix develop "${FLAKE_REF}" -c python "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/ISOCOST_REPORT.md" || true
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

run_pool "$MAX_JOBS" \
  campaign-13-isocost-sp-8-d4 \
  campaign-13-isocost-clos-8-2 \
  campaign-13-isocost-sp-8-d6 \
  campaign-13-isocost-clos-8-3 \
  campaign-13-isocost-fattree-k4 \
  campaign-13-isocost-sp-16-d4 \
  campaign-13-isocost-clos-16-2 \
  campaign-13-isocost-sp-16-d6 \
  campaign-13-isocost-clos-16-3 \
  campaign-13-isocost-sp-16-d8 \
  campaign-13-isocost-clos-16-4 \
  campaign-13-physring-sp-8-d4 \
  campaign-13-physring-sp-8-d6 \
  campaign-13-physring-sp-16-d4 \
  campaign-13-physring-sp-16-d6 \
  campaign-13-physring-sp-16-d8

echo "[$(date -Is)] Campaign 13 finished! Report: $OUT_DIR/ISOCOST_REPORT.md"
