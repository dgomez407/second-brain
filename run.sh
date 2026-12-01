#!/usr/bin/env bash
# ==============================================================================
# run.sh — Cross-Platform Entrypoint for Second Brain Setup
# ==============================================================================
#
# Synopsis:
#   ./run.sh [command] [options]
#
# Description:
#   Idempotent, fail-closed parent orchestrator for provisioning and verifying a
#   provider-agnostic Open Knowledge Format (OKF) Second Brain vault with
#   NIST SP 800-53 Rev. 5 local security guardrails.
#
#   Supports macOS (Bash 3.2+), Linux, WSL, and Windows Git Bash / MSYS2.
#   Automatically discovers Python 3.14+ (or Astral `uv`) while preventing
#   MSYS2 POSIX-to-Windows path-conversion failures when invoking native Python.
#
# Commands:
#   setup       Full pipeline: bootstrap -> hooks -> optional mcp -> verify ->
#               baseline Git commit (default when omitted).
#   bootstrap   Materialize vault files via scripts/bootstrap_vault.py only.
#   hooks       Install Git pre-commit guardrails via scripts/install_git_hooks.py.
#   mcp         Wire local SQLite FTS5 BM25 MCP server via
#               scripts/enable_local_search_mcp.py.
#   verify      Run the 18-check red-team verification suite via
#               scripts/verify_guardrails.py.
#   help        Print CLI usage reference and exit 0.
#
# Options:
#   --target <DIR>          Target vault directory (default: ./brain).
#   --model <NAME>          Optional model ID for AGENTS.local.md / .gemini/settings.json.
#   --enable-mcp            Wire local SQLite FTS5 BM25 MCP server (setup only).
#   --force                 Overwrite existing control-plane files (setup/bootstrap).
#   --no-git                Skip git init, hooks, and baseline commit
#                           (setup/bootstrap; mutually exclusive with --no-commit).
#   --no-commit             Initialize git repo and hooks, skip baseline commit
#                           (setup only; mutually exclusive with --no-git).
#   --no-color              Disable ANSI color output (highest precedence).
#   -h, --help              Show help message and exit 0.
#
#   Value options accept both `--flag value` and `--flag=value` forms.
#
# Environment Variables:
#   FORCE_COLOR=1           Force ANSI colors even on non-TTY streams (overridden
#                           by --no-color).
#   NO_COLOR                Any non-empty value disables ANSI colors unless
#                           FORCE_COLOR=1 is set.
#   TERM=dumb               Disables ANSI colors unless FORCE_COLOR=1 is set.
#   MSYS_NO_PATHCONV        Automatically unset in a subshell around native
#                           Python/uv invocations so Git Bash POSIX paths resolve
#                           cleanly on Windows.
#
# Exit Codes:
#   0   Success (or --help / help requested).
#   1   Runtime or preflight failure (missing Python/Git/scripts, failed stage,
#       or failed Git baseline commit).
#   2   Invalid CLI command, unknown option, missing/empty option value, or
#       incompatible flag combination (fail-closed upfront validation).
#
# ==============================================================================

set -euo pipefail

# ------------------------------------------------------------------------------
# Immutable Constants
# ------------------------------------------------------------------------------
SCRIPT_NAME="$(basename -- "${BASH_SOURCE[0]}")"
readonly SCRIPT_NAME

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly ROOT_DIR

readonly SCRIPTS_DIR="${ROOT_DIR}/scripts"
readonly MIN_PY_MAJOR=3
readonly MIN_PY_MINOR=14
readonly BASELINE_COMMIT_MSG="chore: bootstrap second-brain vault with universal AGENTS.md and NIST SP 800-53 guardrails"

# ------------------------------------------------------------------------------
# Mutable CLI & Runtime State (initialized to defaults)
# ------------------------------------------------------------------------------
COMMAND="setup"
TARGET="./brain"
MODEL=""
ENABLE_MCP=0
FORCE=0
NO_GIT=0
NO_COMMIT=0
NO_COLOR_FLAG=0

# Stream-specific ANSI escape codes (populated by init_colors)
C_OUT_RESET=""
C_BLUE=""
C_GREEN=""
C_CYAN=""
C_ERR_RESET=""
C_YELLOW=""
C_RED=""

# Resolved Python interpreter dispatch state (populated by detect_python)
PYTHON_MODE=""
PYTHON_BIN=""
PYTHON_DESC=""

# ------------------------------------------------------------------------------
# Logging & Color Output
# Precedence: --no-color > FORCE_COLOR=1 > NO_COLOR / TERM=dumb > TTY check
# Routing:    [INFO]/[OK]/[PASS]/[NOTE] -> stdout; [WARN]/[FAIL]/[ERROR] -> stderr
# ------------------------------------------------------------------------------

# Determine whether ANSI color should be enabled for a specific file descriptor.
# Globals:
#   NO_COLOR_FLAG, FORCE_COLOR, NO_COLOR, TERM
# Arguments:
#   $1 - File descriptor number (1 for stdout, 2 for stderr)
# Returns:
#   0 if color should be enabled on the FD, 1 otherwise
should_use_color_fd() {
  local fd="$1"

  if [[ "${NO_COLOR_FLAG}" -eq 1 ]]; then
    return 1
  fi
  if [[ "${FORCE_COLOR:-}" == "1" ]]; then
    return 0
  fi
  if [[ -n "${NO_COLOR:-}" || "${TERM:-}" == "dumb" ]]; then
    return 1
  fi
  if [[ -t "${fd}" ]]; then
    return 0
  fi
  return 1
}

# Initialize ANSI escape sequences independently for stdout and stderr.
# Globals:
#   C_OUT_RESET, C_BLUE, C_GREEN, C_CYAN, C_ERR_RESET, C_YELLOW, C_RED
# Arguments:
#   None
init_colors() {
  if should_use_color_fd 1; then
    C_OUT_RESET=$'\033[0m'
    C_BLUE=$'\033[36m'
    C_GREEN=$'\033[32m'
    C_CYAN=$'\033[34m'
  else
    C_OUT_RESET=""
    C_BLUE=""
    C_GREEN=""
    C_CYAN=""
  fi

  if should_use_color_fd 2; then
    C_ERR_RESET=$'\033[0m'
    C_YELLOW=$'\033[33m'
    C_RED=$'\033[31m'
  else
    C_ERR_RESET=""
    C_YELLOW=""
    C_RED=""
  fi
}

# Log an informational message to stdout.
log_info() {
  local IFS=' '
  printf '%s[INFO]%s %s\n' "${C_BLUE}" "${C_OUT_RESET}" "$*"
}

# Log a completed-operation status message to stdout.
log_ok() {
  local IFS=' '
  printf '%s[OK]%s %s\n' "${C_GREEN}" "${C_OUT_RESET}" "$*"
}

# Log a passing verification/check message to stdout.
log_pass() {
  local IFS=' '
  printf '%s[PASS]%s %s\n' "${C_GREEN}" "${C_OUT_RESET}" "$*"
}

# Log a supplementary note to stdout.
log_note() {
  local IFS=' '
  printf '%s[NOTE]%s %s\n' "${C_CYAN}" "${C_OUT_RESET}" "$*"
}

# Log a warning message to stderr.
log_warn() {
  local IFS=' '
  printf '%s[WARN]%s %s\n' "${C_YELLOW}" "${C_ERR_RESET}" "$*" >&2
}

# Log a failing verification/check message to stderr.
log_fail() {
  local IFS=' '
  printf '%s[FAIL]%s %s\n' "${C_RED}" "${C_ERR_RESET}" "$*" >&2
}

# Log an error message to stderr.
log_error() {
  local IFS=' '
  printf '%s[ERROR]%s %s\n' "${C_RED}" "${C_ERR_RESET}" "$*" >&2
}

# ------------------------------------------------------------------------------
# Usage & Error Handling
# ------------------------------------------------------------------------------

# Print full CLI usage reference to stdout.
# Globals:
#   SCRIPT_NAME
# Outputs:
#   Writes formatted usage guide to stdout.
usage() {
  cat <<EOF
Usage: ./${SCRIPT_NAME} [command] [options]

Commands:
  setup       Full pipeline: bootstrap -> hooks -> optional mcp -> verify -> commit (default)
  bootstrap   Run scripts/bootstrap_vault.py only
  hooks       Run scripts/install_git_hooks.py only
  mcp         Run scripts/enable_local_search_mcp.py only
  verify      Run scripts/verify_guardrails.py only
  help        Show this help message

Options:
  --target <DIR>          Target vault directory (default: ./brain)
  --model <NAME>          Optional model identifier for AGENTS.local.md / .gemini/settings.json
  --enable-mcp            Wire local SQLite FTS5 BM25 MCP server (setup only)
  --force                 Overwrite existing control-plane files (setup/bootstrap only)
  --no-git                Skip git init, hooks, and baseline commit (setup/bootstrap only)
  --no-commit             Initialize git repo and hooks, skip baseline commit (setup only)
  --no-color              Disable ANSI color output
  -h, --help              Show this help message

  Value options accept both '--flag value' and '--flag=value' syntax.

Environment:
  FORCE_COLOR=1           Enable ANSI colors even when output is not a TTY
  NO_COLOR=1              Disable ANSI colors (overridden by FORCE_COLOR=1)
  TERM=dumb               Disable ANSI colors (overridden by FORCE_COLOR=1)

Exit Codes:
  0  Success
  1  Preflight or runtime failure (missing tool, script failure, git commit failure)
  2  CLI usage error or incompatible flag combination

Examples:
  ./${SCRIPT_NAME} --target ./brain --enable-mcp
  ./${SCRIPT_NAME} bootstrap --target ./brain --force
  ./${SCRIPT_NAME} setup --target ./brain --no-commit --no-color
  ./${SCRIPT_NAME} verify --target ./brain
EOF
}

# Emit a runtime error to stderr and exit with code 1.
# Arguments:
#   $* - Error message
die() {
  log_error "$*"
  exit 1
}

# Emit a CLI usage error to stderr and exit with code 2 (fail-closed).
# Arguments:
#   $* - Usage error message
die_usage() {
  log_error "$*"
  log_error "Run './${SCRIPT_NAME} --help' for usage."
  exit 2
}

# Validate that a value-taking option received a non-empty, non-flag value.
# Arguments:
#   $1 - Option name (e.g., --target)
#   $2 - Candidate value
# Exits:
#   2 if the value is empty, whitespace-only, or appears to be another --option.
require_opt_value() {
  local opt_name="$1"
  local opt_val="$2"
  local trimmed

  trimmed="${opt_val#"${opt_val%%[![:space:]]*}"}"
  if [[ -z "${trimmed}" ]]; then
    die_usage "${opt_name} requires a non-empty value."
  fi
  if [[ "${opt_val}" == --* ]]; then
    die_usage "${opt_name} requires a value (got option '${opt_val}')."
  fi
}

# ------------------------------------------------------------------------------
# Argument Parsing & Fail-Closed Validation
# ------------------------------------------------------------------------------

# Parse positional command and CLI options into global state variables.
# Pre-scans for --no-color so usage errors honor color suppression regardless
# of flag order.
# Globals:
#   COMMAND, TARGET, MODEL, ENABLE_MCP, FORCE, NO_GIT, NO_COMMIT, NO_COLOR_FLAG
# Arguments:
#   $@ - Raw command-line arguments
parse_args() {
  local arg

  # Pre-scan for --no-color so early die_usage() calls respect it.
  if [[ $# -gt 0 ]]; then
    for arg in "$@"; do
      if [[ "${arg}" == "--no-color" ]]; then
        NO_COLOR_FLAG=1
        break
      fi
    done
  fi
  init_colors

  if [[ $# -gt 0 ]]; then
    case "$1" in
      setup|bootstrap|hooks|mcp|verify)
        COMMAND="$1"
        shift
        ;;
      help|-h|--help)
        usage
        exit 0
        ;;
      -*)
        COMMAND="setup"
        ;;
      *)
        die_usage "Unknown command: $1"
        ;;
    esac
  fi

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --target)
        [[ $# -ge 2 ]] || die_usage "--target requires a directory argument."
        require_opt_value "--target" "$2"
        TARGET="$2"
        shift 2
        ;;
      --target=*)
        TARGET="${1#*=}"
        require_opt_value "--target" "${TARGET}"
        shift
        ;;
      --model)
        [[ $# -ge 2 ]] || die_usage "--model requires a value."
        require_opt_value "--model" "$2"
        MODEL="$2"
        shift 2
        ;;
      --model=*)
        MODEL="${1#*=}"
        require_opt_value "--model" "${MODEL}"
        shift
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
      --no-commit)
        NO_COMMIT=1
        shift
        ;;
      --no-color)
        NO_COLOR_FLAG=1
        init_colors
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      --)
        shift
        if [[ $# -gt 0 ]]; then
          die_usage "Unexpected positional argument(s): $*"
        fi
        ;;
      -*)
        die_usage "Unknown option: $1"
        ;;
      *)
        die_usage "Unexpected positional argument: $1"
        ;;
    esac
  done
}

# Reject incompatible flag combinations upfront with exit code 2 (fail-closed).
# Globals:
#   COMMAND, TARGET, ENABLE_MCP, NO_COMMIT, NO_GIT, FORCE, MODEL
validate_args() {
  if [[ "${COMMAND}" != "setup" && "${ENABLE_MCP}" -eq 1 ]]; then
    die_usage "--enable-mcp is only valid with the 'setup' command (use './${SCRIPT_NAME} mcp' directly)."
  fi

  if [[ "${COMMAND}" != "setup" && "${NO_COMMIT}" -eq 1 ]]; then
    die_usage "--no-commit is only valid with the 'setup' command."
  fi

  if [[ "${NO_GIT}" -eq 1 && "${NO_COMMIT}" -eq 1 ]]; then
    die_usage "--no-git and --no-commit are mutually exclusive (--no-git already skips Git initialization and commit)."
  fi

  if [[ "${COMMAND}" != "setup" && "${COMMAND}" != "bootstrap" ]]; then
    if [[ "${FORCE}" -eq 1 || "${NO_GIT}" -eq 1 || -n "${MODEL}" ]]; then
      die_usage "--force, --no-git, and --model are only valid with 'setup' or 'bootstrap'."
    fi
  fi
}

# Verify that a required helper Python script exists inside SCRIPTS_DIR.
# Globals:
#   SCRIPTS_DIR
# Arguments:
#   $1 - Script filename (e.g., bootstrap_vault.py)
require_script() {
  local script_file="${SCRIPTS_DIR}/$1"
  if [[ ! -f "${script_file}" ]]; then
    die "Required helper script not found: ${script_file}"
  fi
}

# ------------------------------------------------------------------------------
# Python Runtime Discovery & MSYS2-Safe Dispatch
# ------------------------------------------------------------------------------

# Test whether a candidate Python launcher satisfies MIN_PY_MAJOR.MIN_PY_MINOR.
# Always unsets MSYS_NO_PATHCONV inside a subshell so native Windows interpreters
# invoked from Git Bash receive translated paths cleanly.
# Globals:
#   MIN_PY_MAJOR, MIN_PY_MINOR
# Arguments:
#   $1 - Dispatch mode: "bin", "py314", "py3", "uv", "uv314", "uv_noconfig", or "uv_noconfig314"
#   $2 - Executable name to probe via `command -v`
# Returns:
#   0 if the candidate exists and meets the minimum Python version, 1 otherwise
check_python_cmd() {
  local mode="$1"
  local bin="$2"
  local py_check="import sys; raise SystemExit(0 if sys.version_info >= (${MIN_PY_MAJOR}, ${MIN_PY_MINOR}) else 1)"

  command -v "${bin}" >/dev/null 2>&1 || return 1

  case "${mode}" in
    py314)
      (unset MSYS_NO_PATHCONV; py -3.14 -c "${py_check}") >/dev/null 2>&1
      ;;
    py3)
      (unset MSYS_NO_PATHCONV; py -3 -c "${py_check}") >/dev/null 2>&1
      ;;
    uv)
      (unset MSYS_NO_PATHCONV; uv run --no-project python -c "${py_check}") >/dev/null 2>&1
      ;;
    uv314)
      (unset MSYS_NO_PATHCONV; uv run --no-project --python 3.14 python -c "${py_check}") >/dev/null 2>&1
      ;;
    uv_noconfig)
      (unset MSYS_NO_PATHCONV; uv run --no-project --no-config python -c "${py_check}") >/dev/null 2>&1
      ;;
    uv_noconfig314)
      (unset MSYS_NO_PATHCONV; uv run --no-project --no-config --python 3.14 python -c "${py_check}") >/dev/null 2>&1
      ;;
    bin)
      (unset MSYS_NO_PATHCONV; "${bin}" -c "${py_check}") >/dev/null 2>&1
      ;;
    *)
      return 1
      ;;
  esac
}

# Discover the highest-priority Python 3.14+ interpreter available on PATH.
# Evaluates direct Python binaries, Windows `py` launcher, and `uv` in order
# rather than failing on the first outdated binary.
# Globals:
#   PYTHON_MODE, PYTHON_BIN, PYTHON_DESC, MIN_PY_MAJOR, MIN_PY_MINOR
# Exits:
#   1 if no compatible Python runtime is found.
detect_python() {
  local cand

  for cand in python3.14 python3 python; do
    if check_python_cmd "bin" "${cand}"; then
      PYTHON_MODE="bin"
      PYTHON_BIN="${cand}"
      PYTHON_DESC="${cand}"
      return 0
    fi
  done

  if check_python_cmd "py314" "py"; then
    PYTHON_MODE="py314"
    PYTHON_BIN="py"
    PYTHON_DESC="py -3.14"
    return 0
  fi

  if check_python_cmd "py3" "py"; then
    PYTHON_MODE="py3"
    PYTHON_BIN="py"
    PYTHON_DESC="py -3"
    return 0
  fi

  if check_python_cmd "uv" "uv"; then
    PYTHON_MODE="uv"
    PYTHON_BIN="uv"
    PYTHON_DESC="uv run --no-project python"
    return 0
  fi

  if check_python_cmd "uv314" "uv"; then
    PYTHON_MODE="uv314"
    PYTHON_BIN="uv"
    PYTHON_DESC="uv run --no-project --python 3.14 python"
    return 0
  fi

  if check_python_cmd "uv_noconfig" "uv"; then
    PYTHON_MODE="uv_noconfig"
    PYTHON_BIN="uv"
    PYTHON_DESC="uv run --no-project --no-config python"
    return 0
  fi

  if check_python_cmd "uv_noconfig314" "uv"; then
    PYTHON_MODE="uv_noconfig314"
    PYTHON_BIN="uv"
    PYTHON_DESC="uv run --no-project --no-config --python 3.14 python"
    return 0
  fi

  die "Python ${MIN_PY_MAJOR}.${MIN_PY_MINOR}+ (or uv) is required on PATH."
}

# Execute Python with the discovered runtime in an MSYS2 path-translation-safe
# subshell (unsetting MSYS_NO_PATHCONV so POSIX paths convert cleanly on Windows).
# Globals:
#   PYTHON_MODE, PYTHON_BIN, NO_COLOR_FLAG
# Arguments:
#   $@ - Arguments forwarded directly to the Python interpreter
run_python() {
  (
    unset MSYS_NO_PATHCONV
    if [[ "${NO_COLOR_FLAG}" -eq 1 ]]; then
      export NO_COLOR=1
      unset FORCE_COLOR
    fi
    case "${PYTHON_MODE}" in
      py314)          py -3.14 "$@" ;;
      py3)            py -3 "$@" ;;
      uv)             uv run --no-project python "$@" ;;
      uv314)          uv run --no-project --python 3.14 python "$@" ;;
      uv_noconfig)    uv run --no-project --no-config python "$@" ;;
      uv_noconfig314) uv run --no-project --no-config --python 3.14 python "$@" ;;
      bin)            "${PYTHON_BIN}" "$@" ;;
      *)              exit 1 ;;
    esac
  )
}

# Align generated hook and MCP JSON configs when `python` 3.14+ is absent on PATH.
# Updates hook shell commands and MCP command/args arrays to invoke the
# discovered runtime (`python3*`, `py -3*`, or `uv run --no-project python`).
# Globals:
#   PYTHON_MODE, PYTHON_BIN, TARGET
align_runtime_python() {
  if check_python_cmd "bin" "python"; then
    return 0
  fi

  local py_argv=()
  case "${PYTHON_MODE}" in
    bin)            py_argv=("${PYTHON_BIN}") ;;
    py314)          py_argv=("py" "-3.14") ;;
    py3)            py_argv=("py" "-3") ;;
    uv)             py_argv=("uv" "run" "--no-project" "python") ;;
    uv314)          py_argv=("uv" "run" "--no-project" "--python" "3.14" "python") ;;
    uv_noconfig)    py_argv=("uv" "run" "--no-project" "--no-config" "python") ;;
    uv_noconfig314) py_argv=("uv" "run" "--no-project" "--no-config" "--python" "3.14" "python") ;;
    *)              return 0 ;;
  esac

  run_python -c '
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
py_argv = sys.argv[2:]
py_shell = " ".join(py_argv)

for rel in (".gemini/settings.json", ".claude/settings.json", ".mcp.json", ".vscode/mcp.json"):
    cfg = root / rel
    if not cfg.is_file():
        continue
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except ValueError, RecursionError:
        continue
    changed = False

    hooks = data.get("hooks")
    if isinstance(hooks, dict):
        for event_entries in hooks.values():
            if not isinstance(event_entries, list):
                continue
            for entry in event_entries:
                if not isinstance(entry, dict):
                    continue
                for hook in entry.get("hooks", []):
                    if not isinstance(hook, dict):
                        continue
                    cmd = hook.get("command")
                    if isinstance(cmd, str) and cmd.startswith("python .gemini/"):
                        hook["command"] = f"{py_shell} " + cmd[len("python "):]
                        changed = True

    for section in ("mcpServers", "servers"):
        servers = data.get(section)
        if not isinstance(servers, dict):
            continue
        srv = servers.get("second-brain-fts5")
        if isinstance(srv, dict) and srv.get("command") == "python":
            args = srv.get("args")
            if isinstance(args, list) and args == [".gemini/mcp/local_wiki_mcp.py"]:
                srv["command"] = py_argv[0]
                srv["args"] = [*py_argv[1:], ".gemini/mcp/local_wiki_mcp.py"]
                changed = True

    if changed:
        cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
' "${TARGET}" "${py_argv[@]}"
}

# ------------------------------------------------------------------------------
# Pipeline Stage Runners
# ------------------------------------------------------------------------------

# Stage 1: Materialize vault files, control plane, skills, and runtime hooks.
# Globals:
#   SCRIPTS_DIR, TARGET, MODEL, FORCE, NO_GIT
run_bootstrap() {
  require_script "bootstrap_vault.py"

  local args=("${SCRIPTS_DIR}/bootstrap_vault.py" "--target" "${TARGET}")
  if [[ -n "${MODEL}" ]]; then
    args+=("--model" "${MODEL}")
  fi
  if [[ "${FORCE}" -eq 1 ]]; then
    args+=("--force")
  fi
  if [[ "${NO_GIT}" -eq 1 ]]; then
    args+=("--no-git")
  fi

  log_info "Materializing vault at ${TARGET}..."
  run_python "${args[@]}"
}

# Stage 2: Install NIST SP 800-53 Git pre-commit guardrails inside the vault.
# Globals:
#   SCRIPTS_DIR, TARGET
run_hooks() {
  require_script "install_git_hooks.py"

  log_info "Installing NIST Git pre-commit guardrails..."
  run_python "${SCRIPTS_DIR}/install_git_hooks.py" --target "${TARGET}"
}

# Stage 3 (Optional): Wire local zero-egress SQLite FTS5 BM25 MCP server.
# Globals:
#   SCRIPTS_DIR, TARGET
run_mcp() {
  require_script "enable_local_search_mcp.py"

  log_info "Wiring local SQLite FTS5 BM25 MCP server..."
  run_python "${SCRIPTS_DIR}/enable_local_search_mcp.py" --target "${TARGET}"
}

# Stage 4: Execute the automated 18-check red-team security hook suite.
# Globals:
#   SCRIPTS_DIR, TARGET
run_verify() {
  require_script "verify_guardrails.py"

  log_info "Running NIST security hook red-team suite..."
  if ! run_python "${SCRIPTS_DIR}/verify_guardrails.py" --target "${TARGET}"; then
    log_fail "Guardrail verification failed."
    exit 1
  fi
  log_pass "Guardrail verification passed."
}

# Stage 5: Record an initial baseline Git commit if HEAD does not exist yet.
# Preserves existing history on idempotent re-runs.
# Globals:
#   TARGET, BASELINE_COMMIT_MSG
record_baseline_commit() {
  log_info "Recording baseline Git commit (if none exists)..."
  (
    cd -- "${TARGET}"
    if ! git rev-parse --verify HEAD >/dev/null 2>&1; then
      git add -- .
      if ! git commit -m "${BASELINE_COMMIT_MSG}" >/dev/null; then
        die "Baseline Git commit failed. Configure git user.name/user.email (or re-run with --no-commit)."
      fi
      log_ok "Baseline Git commit recorded."
    else
      log_info "Existing Git commit history preserved."
    fi
  )
}

# ------------------------------------------------------------------------------
# Main Entrypoint
# ------------------------------------------------------------------------------

# Parse CLI arguments, validate invariants, discover Python, and dispatch the
# selected command.
# Globals:
#   COMMAND, TARGET, ENABLE_MCP, NO_GIT, NO_COMMIT, PYTHON_DESC
# Arguments:
#   $@ - Command-line arguments
main() {
  parse_args ${1+"$@"}
  validate_args
  detect_python
  log_note "Using Python runtime: ${PYTHON_DESC}"

  case "${COMMAND}" in
    bootstrap)
      run_bootstrap
      align_runtime_python
      log_ok "Bootstrap complete."
      ;;
    hooks)
      run_hooks
      log_ok "Git pre-commit hooks installed."
      ;;
    mcp)
      run_mcp
      align_runtime_python
      log_ok "Local FTS5 MCP server enabled."
      ;;
    verify)
      run_verify
      ;;
    setup)
      if [[ "${NO_GIT}" -eq 0 ]] && ! command -v git >/dev/null 2>&1; then
        die "git is required on PATH (or pass --no-git)."
      fi

      run_bootstrap

      if [[ "${NO_GIT}" -eq 0 ]]; then
        run_hooks
      else
        log_warn "Skipping Git hook installation (--no-git)."
      fi

      if [[ "${ENABLE_MCP}" -eq 1 ]]; then
        run_mcp
      fi

      align_runtime_python
      run_verify

      if [[ "${NO_GIT}" -eq 0 && "${NO_COMMIT}" -eq 0 ]]; then
        record_baseline_commit
      elif [[ "${NO_COMMIT}" -eq 1 ]]; then
        log_warn "Skipping baseline Git commit (--no-commit)."
      fi

      log_ok "Second Brain setup complete at: ${TARGET}"
      ;;
    *)
      die_usage "Unsupported command: ${COMMAND}"
      ;;
  esac
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  main ${1+"$@"}
fi
