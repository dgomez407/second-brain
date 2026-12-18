#!/usr/bin/env bash
# run.sh — Cross-platform parent entrypoint for Second Brain Setup (`scripts/`).
set -euo pipefail

ROOT_DIR="$(CDPATH='' cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPTS_DIR="${ROOT_DIR}/scripts"

COMMAND="setup"
TARGET="./brain"
MODEL=""
GCP_PROJECT=""
GCP_LOCATION=""
ENABLE_MCP=0
FORCE=0
NO_GIT=0
NO_COMMIT=0
RECOVER=0
JSON_OUTPUT=0
NO_COLOR_FLAG=0

use_color() {
  [[ $NO_COLOR_FLAG == 0 ]] || return 1
  [[ ${FORCE_COLOR:-} == 1 ]] && return 0
  [[ -z ${NO_COLOR:-} && ${TERM:-} != dumb && -t $1 ]]
}

init_colors() {
  C_RESET="" C_BLUE="" C_GREEN="" C_RED="" ERR_RESET=""
  if use_color 1; then
    C_RESET=$'\033[0m'
    C_BLUE=$'\033[36m'
    C_GREEN=$'\033[32m'
  fi
  if use_color 2; then
    ERR_RESET=$'\033[0m'
    C_RED=$'\033[31m'
  fi
}

log_info()    { printf '%s[INFO]%s %s\n' "$C_BLUE" "$C_RESET" "$*"; }
log_success() { printf '%s[OK]%s %s\n' "$C_GREEN" "$C_RESET" "$*"; }
log_error()   { printf '%s[ERROR]%s %s\n' "$C_RED" "$ERR_RESET" "$*" >&2; }

usage() {
  cat <<'EOF'
Usage: ./run.sh [command] [options]

Commands:
  plan        Preview setup changes and conflicts without writing vault files
  setup       Full pipeline: bootstrap -> hooks -> optional mcp -> verify -> commit (default)
  bootstrap   Run scripts/bootstrap_vault.py only
  hooks       Run scripts/install_git_hooks.py only
  mcp         Run scripts/enable_local_search_mcp.py only
  assist      Start here for the everyday AI workflows
  health      Report installation, source, provenance and graph health
  doctor      Inspect the installation without modifying the vault
  verify      Run scripts/verify_guardrails.py only
  lint        Check wiki links, provenance, metadata and index coverage
  sources     status | pending | verify | impact against the ingestion ledger
  freshness | review | contradictions | graph | dashboard
  duplicates | search | capture | ingest | history    Use COMMAND --help for options
  backup      --output DIR_OR_ZIP [--include-local] or --verify ZIP
  restore     --from ZIP --target NEW_DIR [--plan]
  help        Show this help message

Options (values may also use --name=value):
  --target <DIR>          Target vault directory (default: ./brain)
  --model <NAME>          Optional Gemini model identifier for .gemini/settings.json
  --gcp-project <ID>      Optional Vertex AI GCP Project ID for new local preferences
  --gcp-location <REGION> Optional Vertex AI region with --gcp-project (default: us-east4)
  --enable-mcp            Wire local SQLite FTS5 BM25 MCP server (setup/plan/bootstrap only)
  --force                 Overwrite existing control-plane files (setup/plan/bootstrap only)
  --no-git                Skip git init and baseline commit (setup/plan/bootstrap only)
  --recover-baseline      Include unchanged generated files from earlier setup runs
  --no-commit             Initialize git repo but skip baseline commit (setup/plan only)
  --json                  JSON for plan, doctor, verify, health, lint, sources, backup or restore
  --no-color              Disable ANSI color output
  -h, --help              Show this help message
EOF
}

die_usage() {
  log_error "$*"
  log_error "Run './run.sh --help' for usage."
  exit 2
}

# --- Python Discovery (Python 3.14.x, MSYS2 Path-Translation Safe) ---
detect_python() {
  unset MSYS_NO_PATHCONV
  while read -r -a python_cmd; do
    if command -v "${python_cmd[0]}" >/dev/null 2>&1 &&
       "${python_cmd[@]}" -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))" >/dev/null 2>&1; then
      return 0
    fi
  done < "${SCRIPTS_DIR}/python-candidates.txt"
  log_error "Python 3.14.x (or uv) is required on PATH."
  exit 1
}

run_python() {
  "${python_cmd[@]}" "$@"
}

case "${1-}" in
  assist|projects|health|lint|sources|backup|restore|freshness|review|contradictions|graph|dashboard|duplicates|search|capture|ingest|history)
    init_colors
    detect_python
    run_python "$SCRIPTS_DIR/vault_tools.py" "$@"
    exit 0
    ;;
esac

# --- Parse Arguments (Fail-Closed Exit Code 2) ---
if [[ $# -gt 0 ]]; then
  case "$1" in
    setup|plan|bootstrap|hooks|mcp|verify|doctor)
      COMMAND="$1"
      shift
      ;;
    help|-h|--help)
      init_colors
      usage
      exit 0
      ;;
    -*)
      COMMAND="setup"
      ;;
    *)
      init_colors
      die_usage "Unknown command: $1"
      ;;
  esac
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target|--model|--gcp-project|--gcp-location|--target=*|--model=*|--gcp-project=*|--gcp-location=*)
      option=${1%%=*}
      if [[ $1 == *=* ]]; then
        value=${1#*=}
        shift
      else
        value=${2-}
        shift
        if [[ $# -gt 0 ]]; then shift; fi
      fi
      if [[ $value == -* || ! $value =~ [^[:space:]] ]]; then
        init_colors
        die_usage "$option requires a nonempty value"
      fi
      case "$option" in
        --target) TARGET=$value ;;
        --model) MODEL=$value ;;
        --gcp-project) GCP_PROJECT=$value ;;
        --gcp-location) GCP_LOCATION=$value ;;
      esac
      ;;
    --enable-mcp)
      ENABLE_MCP=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    --no-git)
      NO_GIT=1
      shift
      ;;
    --recover-baseline)
      RECOVER=1
      shift
      ;;
    --no-commit)
      NO_COMMIT=1
      shift
      ;;
    --json)
      JSON_OUTPUT=1
      shift
      ;;
    --no-color)
      NO_COLOR_FLAG=1
      shift
      ;;
    -h|--help)
      init_colors
      usage
      exit 0
      ;;
    *)
      init_colors
      die_usage "Unknown option: $1"
      ;;
  esac
done

init_colors

if [[ "$JSON_OUTPUT" == 1 && "$COMMAND" != plan && "$COMMAND" != doctor && "$COMMAND" != verify ]]; then
  die_usage "--json is supported by plan, doctor and verify."
fi
if [[ "$COMMAND" == "plan" ]]; then
  PLAN=1
  COMMAND="setup"
else
  PLAN=0
fi
if (( NO_GIT + NO_COMMIT + RECOVER > 1 )); then
  die_usage "--no-git, --no-commit and --recover-baseline are mutually exclusive."
fi
if [[ "$RECOVER" -eq 1 && "$COMMAND" != "setup" ]]; then
  die_usage "--recover-baseline requires setup or plan."
fi

# Validate incompatible flag combinations upfront (fail-closed exit code 2)
if [[ "${COMMAND}" != "setup" && "$COMMAND" != bootstrap && "${ENABLE_MCP}" -eq 1 ]]; then
  die_usage "--enable-mcp is only valid with setup, plan or bootstrap (use './run.sh mcp' directly)."
fi
if [[ "${COMMAND}" != "setup" && "${NO_COMMIT}" -eq 1 ]]; then
  die_usage "--no-commit is only valid with setup or plan."
fi
if [[ "${COMMAND}" != "setup" && "${COMMAND}" != "bootstrap" ]]; then
  if [[ "${FORCE}" -eq 1 || "${NO_GIT}" -eq 1 || -n "${MODEL}" || -n "${GCP_PROJECT}" || -n "${GCP_LOCATION}" ]]; then
    die_usage "--force, --no-git, --model, --gcp-project, and --gcp-location are only valid with setup, plan or bootstrap."
  fi
fi

run_bootstrap() {
  local args=("${SCRIPTS_DIR}/$1" "--target" "${TARGET}")
  [[ -n "${MODEL}" ]]        && args+=("--model" "${MODEL}")
  [[ -n "${GCP_PROJECT}" ]]  && args+=("--gcp-project" "${GCP_PROJECT}")
  [[ -n "${GCP_LOCATION}" ]] && args+=("--gcp-location" "${GCP_LOCATION}")
  [[ "${FORCE}" -eq 1 ]]     && args+=("--force")
  [[ "${NO_GIT}" -eq 1 ]]    && args+=("--no-git")
  [[ "${ENABLE_MCP}" -eq 1 ]] && args+=("--enable-mcp")
  [[ "${NO_COMMIT}" -eq 1 ]] && args+=("--no-commit")
  [[ "$RECOVER" -eq 1 ]] && args+=("--recover-baseline")
  [[ "$PLAN" -eq 1 ]] && args+=("--plan")
  if [[ "$JSON_OUTPUT" == 1 ]]; then
    args+=("--json")
  else
    log_info "Running $1 for $TARGET..."
  fi
  run_python "${args[@]}"
}

run_hooks() {
  log_info "Installing NIST Git pre-commit guardrails..."
  run_python "${SCRIPTS_DIR}/install_git_hooks.py" --target "${TARGET}"
}

run_mcp() {
  log_info "Wiring local SQLite FTS5 BM25 MCP server..."
  run_python "${SCRIPTS_DIR}/enable_local_search_mcp.py" --target "${TARGET}"
}

run_verify() {
  log_info "Running NIST security hook red-team suite..."
  run_python "${SCRIPTS_DIR}/verify_guardrails.py" --target "${TARGET}"
}

detect_python
if [[ "$JSON_OUTPUT" == 1 ]]; then
  case "$COMMAND" in
    doctor) run_python "$SCRIPTS_DIR/doctor.py" --target "$TARGET" --json; exit 0 ;;
    verify) run_python "$SCRIPTS_DIR/verify_guardrails.py" --target "$TARGET" --json; exit 0 ;;
  esac
fi

case "${COMMAND}" in
  bootstrap)
    run_bootstrap bootstrap_vault.py
    log_success "Bootstrap complete."
    ;;
  hooks)
    run_hooks
    log_success "Git pre-commit hooks installed."
    ;;
  mcp)
    run_mcp
    log_success "Local FTS5 MCP server enabled."
    ;;
  doctor)
    run_python "$SCRIPTS_DIR/doctor.py" --target "$TARGET"
    ;;
  verify)
    run_verify
    log_success "Guardrail verification passed."
    ;;
  setup)
    if [[ "${NO_GIT}" -eq 0 ]] && ! command -v git >/dev/null 2>&1; then
      log_error "git is required on PATH (or pass --no-git)."
      exit 1
    fi
    run_bootstrap setup_vault.py
    if [[ "$PLAN" -eq 1 ]]; then exit 0; fi
    log_success "Second Brain setup complete at: ${TARGET}"
    ;;
esac
