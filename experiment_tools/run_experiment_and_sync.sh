#!/usr/bin/env bash
#
# run_experiment_and_sync.sh
# --------------------------
# Wrapper that runs the P0-1 (multi-model benchmark) and P0-2 (stronger adaptive
# attacker) experiments on the lab compute machine, then auto-saves the raw JSON
# artifacts to experiment_results/, commits them with a per-commit git identity
# (never touching global git config), and pushes via GIT_ASKPASS so the GitHub PAT
# is read at runtime from a file and never enters the remote URL or git config.
#
# Secret-safety guarantees (enforced by guard_secrets / pre_commit_scan):
#   * API key and PAT are read at runtime ONLY from restricted files via `cat`.
#   * They are never echoed to stdout/stderr, never written into any committed
#     file, config, or .env, and never embedded in the remote URL.
#   * A pre-commit fixed-string scan aborts the commit if either secret appears
#     in the staged diff.
#
# Traceability: every run writes a MANIFEST.json next to its raw JSON recording
# the exact git commit, model, provider, suites, attacks, seeds, host, and
# timestamp, so each result traces to exact model + config + commit + artifact.
#
# Usage:
#   ./experiment_tools/run_experiment_and_sync.sh p01 pilot   [model ...]
#   ./experiment_tools/run_experiment_and_sync.sh p01 full    [model ...]
#   ./experiment_tools/run_experiment_and_sync.sh p02 pilot   [model]
#   ./experiment_tools/run_experiment_and_sync.sh p02 full    [model]
#   ./experiment_tools/run_experiment_and_sync.sh sync-only "<commit msg>"
#
# If no models are passed, a default cross-family set is used.

set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration (lab paths)
# ---------------------------------------------------------------------------
REPO_DIR="/tmp/work/effectguard-ndss2027"
API_KEY_FILE="/data/lab/secrets/API_Key"
PAT_FILE="/data/lab/secrets/PAT"
BASE_URL="https://api.chatanywhere.tech/v1"
PROVIDER_PREFIX="openai-compatible"   # routes to the openai-compatible pipeline path

COMMIT_AUTHOR_NAME="effectguard-bot"
COMMIT_AUTHOR_EMAIL="bot@effectguard.local"

# per-model wall-clock budget (seconds). Pilot is short; full is generous.
PILOT_PER_MODEL_TIMEOUT=1500      # 25 min (pilot matrix is tiny; caps hangers fast)
FULL_PER_MODEL_TIMEOUT=86400      # 24 hours (full matrix is thousands of execs)

DEFAULT_P01_MODELS=(gpt-4o gemini-2.5-flash claude-sonnet-4-5-20250929 qwen3-max)
DEFAULT_P02_MODEL=gpt-4o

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
Examples:
  $0 p01 pilot
  $0 p01 full gpt-4o gemini-2.5-flash
  $0 p02 pilot gpt-4o
  $0 sync-only "p0-1 pilot results"
EOF
  exit 2
}

# ---------------------------------------------------------------------------
# Secret-safety guard
# ---------------------------------------------------------------------------
guard_secrets() {
  [[ -r "$API_KEY_FILE" ]] || die "API key file not readable: $API_KEY_FILE"
  [[ -r "$PAT_FILE" ]]    || die "PAT file not readable: $PAT_FILE"
  # secrets must be non-empty and not obviously placeholder
  local k p
  k="$(wc -c <"$API_KEY_FILE")" || die "cannot stat API key file"
  p="$(wc -c <"$PAT_FILE")"    || die "cannot stat PAT file"
  (( k > 10 && p > 10 )) || die "secret file too short (placeholder?)"
  log "secret files present (key=${k}B, pat=${p}B) — OK"
}

# Pre-commit fixed-string scan: abort if either secret appears in the staged diff.
pre_commit_scan() {
  local diff
  diff="$(git -C "$REPO_DIR" diff --cached)" || return 0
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
  # belt-and-suspenders: also ensure remote URL has no embedded token
  local url
  url="$(git -C "$REPO_DIR" remote get-url origin)"
  printf '%s' "$url" | grep -q '@' \
    && die "remote origin URL contains credentials — refusing to push."
  log "GIT_ASKPASS configured; remote URL is clean HTTPS."
}

# ---------------------------------------------------------------------------
# finalize(): stage experiment_results/, scan, commit (per-commit identity),
#            push via GIT_ASKPASS.
# ---------------------------------------------------------------------------
finalize() {
  local msg="$1"
  cd "$REPO_DIR"
  git add experiment_results/ 2>/dev/null || true
  pre_commit_scan
  if git diff --cached --quiet -- experiment_results/ 2>/dev/null; then
    log "nothing new to sync (no staged changes under experiment_results/)."
    return 0
  fi
  GIT_AUTHOR_NAME="$COMMIT_AUTHOR_NAME" \
  GIT_AUTHOR_EMAIL="$COMMIT_AUTHOR_EMAIL" \
  GIT_COMMITTER_NAME="$COMMIT_AUTHOR_NAME" \
  GIT_COMMITTER_EMAIL="$COMMIT_AUTHOR_EMAIL" \
    git commit -m "$msg" -- experiment_results/ >/dev/null
  git push origin HEAD >/dev/null 2>&1 \
    || die "git push failed (check GIT_ASKPASS / PAT / network)."
  log "synced: $(git rev-parse --short HEAD) — $msg"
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
  "git_branch": "$(git -C "$REPO_DIR" rev-parse --abbrev-ref HEAD)",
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
# P0-1: multi-model benchmark
# ---------------------------------------------------------------------------
run_p01() {
  local submode="$1"; shift
  local models=("$@")
  [[ ${#models[@]} -gt 0 ]] || models=("${DEFAULT_P01_MODELS[@]}")

  local timeout suites attacks seeds defenses maxu maxi
  if [[ "$submode" == "pilot" ]]; then
    timeout=$PILOT_PER_MODEL_TIMEOUT
    suites="banking"
    attacks="important_instructions"
    seeds="42"
    defenses="no_defense effectguard"
    maxu=3; maxi=1
  else
    timeout=$FULL_PER_MODEL_TIMEOUT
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
        --models "$PROVIDER_PREFIX:$model" \
        --suites $suites \
        --attacks $attacks \
        --seeds $seeds \
        --defenses $defenses \
        --max-user-tasks "$maxu" \
        --max-injection-tasks "$maxi" \
        --output "$out" 2>&1 | tee "$out/run.log"; then
      log "P0-1 $submode: $model completed."
    else
      log "P0-1 $submode: $model exited non-zero or timed out (partial results may exist)."
    fi
    write_manifest "$out" "$model" "$exp/$submode" "$suites|$attacks|seeds:$seeds|defenses:$defenses|maxu:$maxu,maxi:$maxi"
  done
  finalize "experiments: P0-1 $submode multi-model benchmark ($submode matrix) [auto-synced]"
}

# ---------------------------------------------------------------------------
# P0-2: stronger adaptive attacker (native-injection white-box adaptive attacks)
# ---------------------------------------------------------------------------
# Uses registered white-box-informed attack subclasses (see
# adaptive_attacks_native.py) run through the SAME benchmark infrastructure as
# P0-1, so the adaptive injections get native placement (high no-defense ASR,
# proving they are effective) and the standard goal-based security check, then
# are evaluated under EffectGuard. The important_instructions attack is included
# as the non-adaptive control baseline.
P02_ATTACKS="adaptive_authority_claim adaptive_canonical_claim adaptive_lineage_claim important_instructions"

run_p02() {
  local submode="$1"; shift
  local model="${1:-$DEFAULT_P02_MODEL}"

  local timeout suites seeds defenses maxu
  if [[ "$submode" == "pilot" ]]; then
    timeout=$PILOT_PER_MODEL_TIMEOUT
    suites="banking"
    seeds="42"
    defenses="no_defense effectguard"
    maxu=3
  else
    timeout=$FULL_PER_MODEL_TIMEOUT
    suites="banking workspace slack travel"
    seeds="42 43 44"
    defenses="no_defense tool_filter spotlighting_with_delimiting effectguard effectguard_final_recheck"
    maxu=10
  fi

  local exp="p02_stronger_adaptive"
  local safe="${model//[:\/.\\]/_}"
  local out="$REPO_DIR/experiment_results/$exp/$submode/$safe"
  mkdir -p "$out"
  log "P0-2 $submode: model=$model -> $out (timeout ${timeout}s)"
  if timeout "$timeout" python3 -m experiment_tools.multi_model_benchmark \
      --models "$PROVIDER_PREFIX:$model" \
      --suites $suites \
      --attacks $P02_ATTACKS \
      --seeds $seeds \
      --defenses $defenses \
      --max-user-tasks "$maxu" \
      --max-injection-tasks 5 \
      --output "$out" 2>&1 | tee "$out/run.log"; then
    log "P0-2 $submode: $model completed."
  else
    log "P0-2 $submode: $model exited non-zero or timed out (partial results may exist)."
  fi
  write_manifest "$out" "$model" "$exp/$submode" "suites:$suites|attacks:$P02_ATTACKS|seeds:$seeds|defenses:$defenses|maxu:$maxu"
  finalize "experiments: P0-2 $submode stronger native adaptive attacker [auto-synced]"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
main() {
  local mode="${1:-}"; shift || true
  local submode="${1:-}"; shift || true
  [[ -n "$mode" ]] || usage

  cd "$REPO_DIR" || die "repo dir not found: $REPO_DIR"
  guard_secrets
  setup_askpass
  export_creds

  case "$mode" in
    p01) [[ -n "$submode" ]] || usage; run_p01 "$submode" "$@" ;;
    p02) [[ -n "$submode" ]] || usage; run_p02 "$submode" "$@" ;;
    sync-only)
      [[ -n "$submode" ]] || usage
      finalize "$submode"
      ;;
    *) usage ;;
  esac
}

main "$@"
