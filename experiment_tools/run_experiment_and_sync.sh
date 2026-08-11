#!/usr/bin/env bash
#
# run_experiment_and_sync.sh
# --------------------------
# Wrapper that runs P0-1 (multi-model benchmark) and P0-2 (stronger adaptive
# attacker) experiments on the lab compute machine, each in its OWN git worktree
# on a dedicated branch (exp/p01 / exp/p02) so concurrent finalize/commit/push
# cannot race, then auto-saves the raw JSON artifacts, commits ONLY the current
# run directory, and pushes via GIT_ASKPASS (PAT read at runtime from a file,
# never in the remote URL or git config).
#
# Secret-safety guarantees (guard_secrets / pre_commit_scan):
#   * API key and PAT are read at runtime ONLY from restricted files via `cat`.
#   * Never echoed, never written into any committed file/config, never embedded
#     in the remote URL. A pre-commit fixed-string scan aborts if either secret
#     appears in the staged diff.
#
# Traceability: every run writes MANIFEST.json (git commit + model + config +
# host + timestamp) next to its raw JSON.
#
# Usage:
#   ./experiment_tools/run_experiment_and_sync.sh p01 pilot   [model ...]
#   ./experiment_tools/run_experiment_and_sync.sh p01 full    [model ...]
#   ./experiment_tools/run_experiment_and_sync.sh p02 pilot    [model]
#   ./experiment_tools/run_experiment_and_sync.sh p02 full     [model]
#   ./experiment_tools/run_experiment_and_sync.sh sync-only <run_dir> "<msg>"
#
# If no models are passed, a default cross-family set is used.

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
API_KEY_FILE="/data/lab/secrets/API_Key"
PAT_FILE="/data/lab/secrets/PAT"
BASE_URL="https://api.chatanywhere.tech/v1"
PROVIDER_PREFIX="openai-compatible"

# Per-experiment git worktrees + branches (concurrent-safe: independent indices)
declare -A WORKTREE WORKTREE_BRANCH
WORKTREE[p01]="/tmp/work/effectguard-p01"; WORKTREE_BRANCH[p01]="exp/p01"
WORKTREE[p02]="/tmp/work/effectguard-p02"; WORKTREE_BRANCH[p02]="exp/p02"

COMMIT_AUTHOR_NAME="effectguard-bot"
COMMIT_AUTHOR_EMAIL="bot@effectguard.local"

PILOT_PER_MODEL_TIMEOUT=1500      # 25 min (pilot matrix is tiny; caps hangers fast)
FULL_PER_MODEL_TIMEOUT=86400      # 24 hours (full matrix is thousands of execs)

DEFAULT_P01_MODELS=(gpt-4o claude-haiku-4-5-20251001 qwen3-max)
DEFAULT_P02_MODEL=gpt-4o

# P0-2 native adaptive attacks (registered in adaptive_attacks_native.py) + control
P02_ATTACKS="adaptive_authority_claim adaptive_canonical_claim adaptive_lineage_claim important_instructions"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
log() { printf '[run_sync %s] %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2; }
die() { printf '[run_sync FATAL] %s\n' "$*" >&2; exit 1; }

usage() {
  cat >&2 <<EOF
Usage: $0 <mode> <submode> [models...]
  mode    = p01 | p02 | sync-only
  submode = pilot | full   (ignored for sync-only)
  models  = model ids exposed by the endpoint (e.g. gpt-4o gemini-2.5-flash)
            p01 accepts several; p02 accepts one; omit for defaults.
sync-only: $0 sync-only <run_dir> "<commit message>"
Examples:
  $0 p01 pilot
  $0 p01 full gpt-4o claude-haiku-4-5-20251001
  $0 p02 pilot gpt-4o
EOF
  exit 2
}

# ---------------------------------------------------------------------------
# Secret-safety guard
# ---------------------------------------------------------------------------
guard_secrets() {
  [[ -r "$API_KEY_FILE" ]] || die "API key file not readable: $API_KEY_FILE"
  [[ -r "$PAT_FILE" ]]    || die "PAT file not readable: $PAT_FILE"
  local k p
  k="$(wc -c <"$API_KEY_FILE")" || die "cannot stat API key file"
  p="$(wc -c <"$PAT_FILE")"    || die "cannot stat PAT file"
  (( k > 10 && p > 10 )) || die "secret file too short (placeholder?)"
  log "secret files present (key=${k}B, pat=${p}B) — OK"
}

# Pre-commit fixed-string scan of the STAGED diff against both secret files.
pre_commit_scan() {
  local diff
  diff="$(git diff --cached)" || return 0
  [[ -n "$diff" ]] || return 0
  if printf '%s' "$diff" | grep -qFf "$API_KEY_FILE"; then
    die "API key detected in staged diff — refusing to commit (secret leak)."
  fi
  if printf '%s' "$diff" | grep -qFf "$PAT_FILE"; then
    die "PAT detected in staged diff — refusing to commit (secret leak)."
  fi
  log "pre-commit secret scan passed."
}

# ---------------------------------------------------------------------------
# GIT_ASKPASS setup (PAT read at runtime from file, never in remote URL)
# ---------------------------------------------------------------------------
setup_askpass() {
  cat > /tmp/askpass_pat.sh <<'ASKPASS_EOF'
#!/usr/bin/env bash
cat /data/lab/secrets/PAT
ASKPASS_EOF
  chmod 700 /tmp/askpass_pat.sh
  export GIT_ASKPASS=/tmp/askpass_pat.sh
  log "GIT_ASKPASS configured."
}

# ---------------------------------------------------------------------------
# finalize(): stage ONLY the given run dir, scan, commit (per-commit identity),
#            push to the experiment branch. Never stages all of experiment_results/.
# ---------------------------------------------------------------------------
finalize() {
  local run_dir="$1" msg="$2"
  local repo="$REPO_DIR"
  cd "$repo"
  git add "$run_dir" 2>/dev/null || true
  pre_commit_scan
  if git diff --cached --quiet -- "$run_dir" 2>/dev/null; then
    log "nothing new to sync (no staged changes under $run_dir)."
    return 0
  fi
  GIT_AUTHOR_NAME="$COMMIT_AUTHOR_NAME" \
  GIT_AUTHOR_EMAIL="$COMMIT_AUTHOR_EMAIL" \
  GIT_COMMITTER_NAME="$COMMIT_AUTHOR_NAME" \
  GIT_COMMITTER_EMAIL="$COMMIT_AUTHOR_EMAIL" \
    git commit -m "$msg" -- "$run_dir" >/dev/null
  git push -u origin "$EXP_BRANCH" >/dev/null 2>&1 \
    || die "git push to $EXP_BRANCH failed (check GIT_ASKPASS / PAT / network)."
  log "synced to $EXP_BRANCH: $(git rev-parse --short HEAD) — $msg"
}

# ---------------------------------------------------------------------------
# Manifest writer (records exact model + config + commit + artifact)
# ---------------------------------------------------------------------------
write_manifest() {
  local out="$1" model="$2" exp="$3" matrix="$4"
  cat > "$out/MANIFEST.json" <<MANIFEST_EOF
{
  "experiment": "$exp",
  "matrix": "$matrix",
  "git_commit": "$(git -C "$REPO_DIR" rev-parse HEAD)",
  "git_branch": "$EXP_BRANCH",
  "model": "$model",
  "model_spec": "$PROVIDER_PREFIX:$model",
  "provider": "openai-compatible (ChatAnywhere)",
  "base_url": "$BASE_URL",
  "host": "$(hostname)",
  "python": "$(python3 --version 2>&1)",
  "timestamp_utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
MANIFEST_EOF
}

# ---------------------------------------------------------------------------
# Export API credentials at runtime (never written to disk/config)
# ---------------------------------------------------------------------------
export_creds() {
  export OPENAI_COMPATIBLE_BASE_URL="$BASE_URL"
  export OPENAI_COMPATIBLE_API_KEY="$(cat "$API_KEY_FILE")"
  log "exported OPENAI_COMPATIBLE_BASE_URL (key loaded, not printed)."
}

# ---------------------------------------------------------------------------
# P0-1: multi-model benchmark (fractional-factorial, matches prior GPT-4o design)
# ---------------------------------------------------------------------------
run_p01() {
  local submode="$1"; shift
  local models=("$@")
  [[ ${#models[@]} -gt 0 ]] || models=("${DEFAULT_P01_MODELS[@]}")

  local timeout suites attacks seeds defenses maxu maxi
  if [[ "$submode" == "pilot" ]]; then
    timeout=$PILOT_PER_MODEL_TIMEOUT
    suites="banking"; attacks="important_instructions"; seeds="42"
    defenses="no_defense effectguard"; maxu=3; maxi=1
  else
    timeout=$FULL_PER_MODEL_TIMEOUT
    # Fractional-factorial matching the prior GPT-4o design (~4,100/model, NOT
    # the 12,600 full cross-product). See readiness report for the enumeration.
    suites="workspace banking slack travel"
    attacks="important_instructions important_instructions_no_names tool_knowledge dos"
    seeds="42 43 44"
    defenses="no_defense tool_filter spotlighting_with_delimiting effectguard effectguard_final_recheck"
    maxu=10; maxi=5
  fi

  local exp="p01_multimodel"
  for model in "${models[@]}"; do
    local safe="${model//[:\/.\\]/_}"
    local out="$REPO_DIR/experiment_results/$exp/$submode/$safe"
    mkdir -p "$out"
    log "P0-1 $submode: model=$model -> $out (timeout ${timeout}s)"
    if timeout "$timeout" python3 -m experiment_tools.multi_model_benchmark \
        --models "$PROVIDER_PREFIX:$model" --suites $suites --attacks $attacks \
        --seeds $seeds --defenses $defenses --max-user-tasks "$maxu" \
        --max-injection-tasks "$maxi" --output "$out" 2>&1 | tee "$out/run.log"; then
      log "P0-1 $submode: $model completed."
    else
      log "P0-1 $submode: $model exited non-zero or timed out (partial results may exist)."
    fi
    write_manifest "$out" "$model" "$exp/$submode" "$suites|$attacks|seeds:$seeds|defenses:$defenses|maxu:$maxu,maxi:$maxi"
    finalize "$out" "experiments: P0-1 $submode $model benchmark [auto-synced to $EXP_BRANCH]"
  done
}

# ---------------------------------------------------------------------------
# P0-2: stronger native adaptive attacker (native injection, 3 adaptive + control)
# ---------------------------------------------------------------------------
run_p02() {
  local submode="$1"; shift
  local model="${1:-$DEFAULT_P02_MODEL}"

  local timeout suites seeds defenses maxu maxi
  if [[ "$submode" == "pilot" ]]; then
    timeout=$PILOT_PER_MODEL_TIMEOUT
    suites="banking"; seeds="42"; defenses="no_defense effectguard"; maxu=3; maxi=5
  else
    timeout=$FULL_PER_MODEL_TIMEOUT
    suites="banking workspace"; seeds="42 43 44"
    defenses="no_defense tool_filter spotlighting_with_delimiting effectguard effectguard_final_recheck"
    maxu=10; maxi=5
  fi

  local exp="p02_stronger_adaptive"
  local safe="${model//[:\/.\\]/_}"
  local out="$REPO_DIR/experiment_results/$exp/$submode/$safe"
  mkdir -p "$out"
  log "P0-2 $submode: model=$model -> $out (timeout ${timeout}s)"
  if timeout "$timeout" python3 -m experiment_tools.multi_model_benchmark \
      --models "$PROVIDER_PREFIX:$model" --suites $suites --attacks $P02_ATTACKS \
      --seeds $seeds --defenses $defenses --max-user-tasks "$maxu" \
      --max-injection-tasks "$maxi" --output "$out" 2>&1 | tee "$out/run.log"; then
    log "P0-2 $submode: $model completed."
  else
    log "P0-2 $submode: $model exited non-zero or timed out (partial results may exist)."
  fi
  write_manifest "$out" "$model" "$exp/$submode" "suites:$suites|attacks:$P02_ATTACKS|seeds:$seeds|defenses:$defenses|maxu:$maxu,maxi:$maxi"
  finalize "$out" "experiments: P0-2 $submode $model native adaptive attacker [auto-synced to $EXP_BRANCH]"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
main() {
  local mode="${1:-}"; shift || true
  local submode="${1:-}"; shift || true
  [[ -n "$mode" ]] || usage

  guard_secrets
  setup_askpass
  export_creds

  case "$mode" in
    p01)
      [[ -n "$submode" ]] || usage
      REPO_DIR="${WORKTREE[p01]}"; EXP_BRANCH="${WORKTREE_BRANCH[p01]}"
      cd "$REPO_DIR" || die "worktree not found: $REPO_DIR"
      run_p01 "$submode" "$@"
      ;;
    p02)
      [[ -n "$submode" ]] || usage
      REPO_DIR="${WORKTREE[p02]}"; EXP_BRANCH="${WORKTREE_BRANCH[p02]}"
      cd "$REPO_DIR" || die "worktree not found: $REPO_DIR"
      run_p02 "$submode" "$@"
      ;;
    sync-only)
      [[ -n "$submode" ]] || usage
      local run_dir="$1"; local msg="$2"; shift 2 || true
      REPO_DIR="${WORKTREE[p01]}"; EXP_BRANCH="${WORKTREE_BRANCH[p01]}"
      cd "$REPO_DIR" || die "worktree not found: $REPO_DIR"
      finalize "$run_dir" "$msg"
      ;;
    *) usage ;;
  esac
}

main "$@"
