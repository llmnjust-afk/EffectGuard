#!/usr/bin/env bash
#
# sync_watchdog.sh — periodic incremental sync for P0-1/P0-2 experiments
#
# Every SYNC_INTERVAL seconds, commits and pushes incremental experiment
# results (and any changed code files) from both worktrees to their respective
# branches (exp/p01, exp/p02). When no benchmark process is running, does a
# final sync + P0-2 analysis, pushes, and exits.
#
# Secret-safety: pre-commit fixed-string scan aborts on any secret match.
# Per-commit identity: effectguard-bot (never global git config).
#
# Usage: nohup bash experiment_tools/sync_watchdog.sh [SYNC_INTERVAL] &
#   SYNC_INTERVAL default = 300 (5 min)

set -euo pipefail

SYNC_INTERVAL="${1:-300}"
P01_DIR="/tmp/work/effectguard-p01"
P02_DIR="/tmp/work/effectguard-p02"
API_KEY_FILE="/data/lab/secrets/API_Key"
PAT_FILE="/data/lab/secrets/PAT"
COMMIT_AUTHOR_NAME="effectguard-bot"
COMMIT_AUTHOR_EMAIL="bot@effectguard.local"

log() { printf '[watchdog %s] %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2; }

setup_askpass() {
  cat > /tmp/askpass_pat.sh <<'ASKPASS_EOF'
#!/usr/bin/env bash
cat /data/lab/secrets/PAT
ASKPASS_EOF
  chmod 700 /tmp/askpass_pat.sh
  export GIT_ASKPASS=/tmp/askpass_pat.sh
}

scan_secrets() {
  local diff="$1" label="$2"
  [[ -n "$diff" ]] || return 0
  printf '%s' "$diff" | grep -qFf "$API_KEY_FILE" && { log "ABORT: API key in diff ($label)"; return 1; }
  printf '%s' "$diff" | grep -qFf "$PAT_FILE"    && { log "ABORT: PAT in diff ($label)"; return 1; }
  return 0
}

sync_worktree() {
  local dir="$1" branch="$2" label="$3"
  cd "$dir"
  git add -A 2>/dev/null || true
  local diff
  diff="$(git diff --cached)" || return 0
  [[ -n "$diff" ]] || { log "$label: nothing to sync"; return 0; }
  scan_secrets "$diff" "$label" || return 1
  GIT_AUTHOR_NAME="$COMMIT_AUTHOR_NAME" GIT_AUTHOR_EMAIL="$COMMIT_AUTHOR_EMAIL" \
  GIT_COMMITTER_NAME="$COMMIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$COMMIT_AUTHOR_EMAIL" \
    git commit -m "sync: incremental $label results + code [auto-watchdog]" >/dev/null
  git push origin "$branch" >/dev/null 2>&1 || { log "$label: push failed (will retry next cycle)"; return 0; }
  log "$label: synced $(git rev-parse --short HEAD) to $branch"
}

benchmarks_running() {
  local n
  n="$(ps aux 2>/dev/null | grep -E 'multi_model_benchmark' | grep -v grep | wc -l)"
  [[ "$n" -gt 0 ]]
}

run_p02_analysis() {
  local out="$P02_DIR/experiment_results/p02_stronger_adaptive/full/gpt-4o"
  if [[ -f "$out/benchmark_results.json" ]]; then
    cd "$P02_DIR"
    python3 -m experiment_tools.analyze_p02 "$out" > "$out/p02_analysis.txt" 2>&1 || true
    log "P0-2 analysis written"
  fi
}

# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
setup_askpass
log "watchdog started (interval=${SYNC_INTERVAL}s)"

ITER=0
while true; do
  ITER=$((ITER + 1))
  log "--- cycle $ITER ---"

  # Sync both worktrees (incremental results + code changes)
  sync_worktree "$P01_DIR" "exp/p01" "P0-1" || true
  sync_worktree "$P02_DIR" "exp/p02" "P0-2" || true

  # Check if experiments are done
  if ! benchmarks_running; then
    log "no benchmark processes running — final sync"
    run_p02_analysis
    sync_worktree "$P01_DIR" "exp/p01" "P0-1-final" || true
    sync_worktree "$P02_DIR" "exp/p02" "P0-2-final" || true
    log "all experiments finished. watchdog exiting."
    break
  fi

  log "benchmarks still running — sleeping ${SYNC_INTERVAL}s"
  sleep "$SYNC_INTERVAL"
done

log "watchdog done."
