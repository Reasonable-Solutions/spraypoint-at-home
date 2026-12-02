#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
OUT_DIR="${2:-/var/lib/spraypoint-campaigns/results}"
mkdir -p "$OUT_DIR/logs"

STATUS_FILE="$OUT_DIR/status.tsv"
if [ ! -f "$STATUS_FILE" ]; then
  printf "campaign\tstatus\tduration_s\tfinished_at\n" > "$STATUS_FILE"
fi

echo "[$(date -Is)] Starting Campaign 11 (RoCEv2 BTH FlowCut + Collision-Escape on Linux 7.x) in $REPO_DIR -> $OUT_DIR"

FLAKE_REF="path:${REPO_DIR}"
export NIX_CONFIG="experimental-features = nix-command flakes"

echo "[$(date -Is)] Pre-building shared spraypointd + flowlet-bpf + roce-bench..."
nix build --no-link "${FLAKE_REF}#spraypointd" "${FLAKE_REF}#flowlet-bpf" "${FLAKE_REF}#roce-bench"

run_aggregate() {
  if command -v python3 >/dev/null 2>&1; then
    python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_REPORT.md" || true
    python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/ROCE_REPORT.md" || true
  else
    nix develop "${FLAKE_REF}" -c python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_REPORT.md" || true
    nix develop "${FLAKE_REF}" -c python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/ROCE_REPORT.md" || true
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

# 3 concurrent 8-vCPU VMs = 24 / 32 Xeon threads, 48 / 256 GiB RAM on sokk-02.
run_pool 3 \
  campaign-11-roce-seed1 \
  campaign-11-roce-seed3 \
  campaign-11-roce-seed4 \
  campaign-11-roce-fct-16 \
  campaign-11-roce-32-d6

echo "[$(date -Is)] Campaign 11 RoCEv2 finished! Report: $OUT_DIR/ROCE_REPORT.md"
