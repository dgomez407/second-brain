<#
.SYNOPSIS
    End-to-end Windows PowerShell orchestrator for the provider-agnostic Second Brain Vault.

.DESCRIPTION
    Performs preflight checks for Python 3.14+ and Git, materializes the
    Open Knowledge Format (OKF) vault via bootstrap_vault.py, installs NIST
    SP 800-53 Git pre-commit guardrails via install_git_hooks.py, optionally
    wires the zero-egress SQLite FTS5 BM25 MCP server via
    enable_local_search_mcp.py, executes the 18-check red-team verification
    suite via verify_guardrails.py, and records an initial baseline Git commit
    if none exists.

.PARAMETER VaultPath
    Target directory path for the Second Brain vault. Defaults to ".\brain".

.PARAMETER Model
    Optional model identifier written to AGENTS.local.md and
    .gemini/settings.json.

.PARAMETER EnableLocalMcp
    When specified, installs and wires the local SQLite FTS5 (BM25) MCP server
    across Gemini, Claude/CLI, and VS Code/Copilot configs.

.PARAMETER Force
    When specified, overwrites existing control-plane and template files during
    bootstrap instead of preserving them.

.EXAMPLE
    .\scripts\Setup-SecondBrain.ps1 -VaultPath ".\brain" -EnableLocalMcp
    Creates or updates .\brain with local SQLite FTS5 search MCP enabled.

.EXAMPLE
    .\scripts\Setup-SecondBrain.ps1 -VaultPath ".\brain" -Force
    Refreshes template-managed control-plane files and hooks in an existing vault.

.NOTES
    Requires Python 3.14+ (`python3.14`, `python3`, `python`, `py -3.14`,
    `py -3`, or Astral `uv`) and `git` on PATH. Compatible with Windows
    PowerShell 5.1 and PowerShell 7+.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$VaultPath = ".\brain",

    [Parameter(Mandatory = $false)]
    [string]$Model = "",

    [Parameter(Mandatory = $false)]
    [switch]$EnableLocalMcp,

    [Parameter(Mandatory = $false)]
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== [1/5] Preflight Environment Check ===" -ForegroundColor Cyan

$PyCheck = "import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)"
$PythonExe = $null
$PythonPrefixArgs = @()
$PythonDesc = $null

$PythonCandidates = @(
    @{ Exe = "python3.14"; Args = @(); Desc = "python3.14" },
    @{ Exe = "python3";    Args = @(); Desc = "python3" },
    @{ Exe = "python";     Args = @(); Desc = "python" },
    @{ Exe = "py";         Args = @("-3.14"); Desc = "py -3.14" },
    @{ Exe = "py";         Args = @("-3"); Desc = "py -3" },
    @{ Exe = "uv";         Args = @("run", "--no-project", "python"); Desc = "uv run --no-project python" },
    @{ Exe = "uv";         Args = @("run", "--no-project", "--python", "3.14", "python"); Desc = "uv run --no-project --python 3.14 python" },
    @{ Exe = "uv";         Args = @("run", "--no-project", "--no-config", "python"); Desc = "uv run --no-project --no-config python" },
    @{ Exe = "uv";         Args = @("run", "--no-project", "--no-config", "--python", "3.14", "python"); Desc = "uv run --no-project --no-config --python 3.14 python" }
)

foreach ($Cand in $PythonCandidates) {
    if (-not (Get-Command $Cand.Exe -ErrorAction SilentlyContinue)) {
        continue
    }
    $PrevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $ProbeArgs = @($Cand.Args) + @("-c", $PyCheck)
        & $Cand.Exe @ProbeArgs *> $null
        if ($LASTEXITCODE -eq 0) {
            $PythonExe = $Cand.Exe
            $PythonPrefixArgs = @($Cand.Args)
            $PythonDesc = $Cand.Desc
            break
        }
    } finally {
        $ErrorActionPreference = $PrevEap
    }
}

if (-not $PythonExe) {
    throw "Python 3.14+ (or Astral uv) is required on PATH to execute NIST vault hooks."
}
$VersionArgs = @($PythonPrefixArgs) + @("--version")
Write-Host "[OK] Detected $(& $PythonExe @VersionArgs 2>&1) via $PythonDesc" -ForegroundColor Green

function Invoke-PythonScript {
    param([string[]]$ScriptArgs)
    $AllArgs = @($PythonPrefixArgs) + @($ScriptArgs)
    & $PythonExe @AllArgs
}

if (-not (Get-Command "git" -ErrorAction SilentlyContinue)) {
    throw "`git` is required on PATH for cryptographic auditability and diff review."
}
Write-Host "[OK] Detected $(& git --version)" -ForegroundColor Green

Write-Host "`n=== [2/5] Materializing Second Brain Vault ===" -ForegroundColor Cyan
$BootstrapArgs = @(
    (Join-Path $ScriptDir "bootstrap_vault.py"),
    "--target", $VaultPath
)
if ($Model) { $BootstrapArgs += @("--model", $Model) }
if ($Force) { $BootstrapArgs += "--force" }
Invoke-PythonScript -ScriptArgs $BootstrapArgs
if ($LASTEXITCODE -ne 0) { throw "bootstrap_vault.py failed with exit code $LASTEXITCODE" }

Write-Host "`n=== [3/5] Installing NIST Git Pre-Commit Guardrails ===" -ForegroundColor Cyan
Invoke-PythonScript -ScriptArgs @((Join-Path $ScriptDir "install_git_hooks.py"), "--target", $VaultPath)
if ($LASTEXITCODE -ne 0) { throw "install_git_hooks.py failed." }

if ($EnableLocalMcp) {
    Write-Host "`n=== [Optional] Wiring Local SQLite FTS5 BM25 MCP Server ===" -ForegroundColor Cyan
    Invoke-PythonScript -ScriptArgs @((Join-Path $ScriptDir "enable_local_search_mcp.py"), "--target", $VaultPath)
    if ($LASTEXITCODE -ne 0) { throw "enable_local_search_mcp.py failed." }
}

Write-Host "`n=== [4/5] Running NIST Security Hook Red-Team Suite ===" -ForegroundColor Cyan
Invoke-PythonScript -ScriptArgs @((Join-Path $ScriptDir "verify_guardrails.py"), "--target", $VaultPath)
if ($LASTEXITCODE -ne 0) { throw "Security guardrail verification failed! Inspect hook output above." }

Write-Host "`n=== [5/5] Creating Baseline Git Commit ===" -ForegroundColor Cyan
Push-Location $VaultPath
try {
    & git rev-parse --verify HEAD *> $null
    if ($LASTEXITCODE -ne 0) {
        & git add .
        & git commit -m "chore: bootstrap second-brain vault with universal AGENTS.md and NIST SP 800-53 guardrails"
        if ($LASTEXITCODE -ne 0) { throw "Baseline Git commit failed with exit code $LASTEXITCODE." }
        Write-Host "[OK] Baseline Git commit recorded." -ForegroundColor Green
    } else {
        Write-Host "[OK] Existing Git commit history preserved." -ForegroundColor Yellow
    }
} finally {
    Pop-Location
}

$ResolvedVault = (Resolve-Path $VaultPath).Path
Write-Host "`nSetup Complete!" -ForegroundColor Green
Write-Host "1. Enter the vault root:  cd `"$ResolvedVault`""
Write-Host "2. Launch your CLI AI harness from that directory (agy, claude, codex, gemini, opencode) so AGENTS.md, .agents\skills\, hooks, and MCP auto-load"
Write-Host "3. Drop sources into raw\ and prompt:  `"Use ingest on raw/<filename>`"  (or quick-capture into inbox\ via `"capture`")"
Write-Host "4. Review changes with `git diff` and commit (enforced automatically by .git\hooks\pre-commit)"
