#!/usr/bin/env bash
set -euo pipefail

# Campaign 12 mega-scale RoCEv2 runner for dual-socket 96-core EPYC
# (192 physical cores / 384 threads / ~1.5 TiB RAM, NixOS / Nix daemon).
#
# Runs KVM NixOS VM derivations in NUMA-friendly waves so 32..80-vCPU VMs
# never thrash across dual-socket Infinity Fabric or oversubscribe physical cores.

REPO_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
OUT_DIR="${2:-/var/lib/spraypoint-campaigns/c12-results}"
mkdir -p "$OUT_DIR/logs"

STATUS_FILE="$OUT_DIR/status.tsv"
if [ ! -f "$STATUS_FILE" ]; then
  printf "campaign\tstatus\tduration_s\tfinished_at\n" > "$STATUS_FILE"
fi

FLAKE_REF="path:${REPO_DIR}"
export NIX_CONFIG="experimental-features = nix-command flakes"

NPROC="$(nproc 2>/dev/null || echo 32)"
echo "[$(date -Is)] Starting Campaign 12 (Mega-Scale RoCEv2: Radix d=16/32 Pruning, 64..256 Routers, 64/128-Rank AllReduce + MoE All-to-All, & Clos/Fat-Tree Showdown)"
echo "[$(date -Is)] Host threads=${NPROC}, repo=${REPO_DIR}, out=${OUT_DIR}"

echo "[$(date -Is)] Pre-building shared spraypointd + flowlet-bpf + roce-bench..."
nix build --no-link "${FLAKE_REF}#spraypointd" "${FLAKE_REF}#flowlet-bpf" "${FLAKE_REF}#roce-bench"

run_aggregate() {
  if command -v python3 >/dev/null 2>&1; then
    python3 "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_12_REPORT.md" || true
  else
    nix develop "${FLAKE_REF}" -c python "$REPO_DIR/scripts/aggregate_campaigns.py" "$OUT_DIR" "$OUT_DIR/CAMPAIGN_12_REPORT.md" || true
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

# Scale concurrency automatically to host physical core count:
# On dual 96-core EPYC (NPROC >= 192):
#   Wave 1 (32..48 vCPU jobs): 4 concurrent VMs (~144..160 vCPUs, ~260 GiB RAM)
#   Wave 2 (64..80 vCPU mega-jobs): 2 concurrent VMs (1 per 96-core socket, ~144 vCPUs, ~392 GiB RAM)
if [ "$NPROC" -ge 160 ]; then
  MED_JOBS=4
  MEGA_JOBS=2
elif [ "$NPROC" -ge 64 ]; then
  MED_JOBS=2
  MEGA_JOBS=1
else
  MED_JOBS=1
  MEGA_JOBS=1
fi

echo "[$(date -Is)] Wave 1 (concurrency=${MED_JOBS}): 64..128-switch Radix, Scale, Collectives & Clos/Fat-Tree..."
run_pool "$MED_JOBS" \
  campaign-12-scale-64-d8 \
  campaign-12-clos-64-8 \
  campaign-12-fattree-k8 \
  campaign-12-radix-64-d16 \
  campaign-12-collectives-64 \
  campaign-12-clos-collectives-64 \
  campaign-12-scale-128-d6 \
  campaign-12-scale-128-d8 \
  campaign-12-radix-128-d16

echo "[$(date -Is)] Wave 2 (concurrency=${MEGA_JOBS}, 1 VM per 96-core socket): 128/d=32 (2048 links), 128-rank Collectives, Clos(128,16), & 256-router Scale..."
run_pool "$MEGA_JOBS" \
  campaign-12-radix-128-d32 \
  campaign-12-collectives-128 \
  campaign-12-clos-128-16 \
  campaign-12-scale-256-d8

echo "[$(date -Is)] Campaign 12 finished! Report: $OUT_DIR/CAMPAIGN_12_REPORT.md"
