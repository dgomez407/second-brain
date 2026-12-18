<#
.SYNOPSIS
    End-to-end Windows PowerShell setup script for the provider-agnostic Second Brain Vault.
.EXAMPLE
    .\scripts\Setup-SecondBrain.ps1 -VaultPath ".\brain" -EnableLocalMcp
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$VaultPath = ".\brain",

    [Parameter(Mandatory = $false)]
    [string]$Model = "",

    [Parameter(Mandatory = $false)]
    [string]$GcpProject = "",

    [Parameter(Mandatory = $false)]
    [string]$GcpLocation = "",

    [Parameter(Mandatory = $false)]
    [switch]$EnableLocalMcp,

    [Parameter(Mandatory = $false)]
    [switch]$Force,
    [switch]$NoCommit,
    [switch]$RecoverBaseline,
    [switch]$Health,
    [switch]$Lint,
    [string]$Sources,
    [switch]$Cached,
    [ValidateSet('assist', 'projects', 'freshness', 'review', 'contradictions', 'graph', 'dashboard', 'duplicates', 'search', 'capture', 'ingest', 'history')]
    [string]$Workflow,
    [string[]]$WorkflowArgs,
    [string]$Backup,
    [string]$VerifyBackup,
    [string]$Restore,
    [switch]$IncludeLocal,
    [switch]$Doctor,
    [switch]$Verify,
    [switch]$Json,
    [switch]$Plan,
    [switch]$NoGit
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

function Stop-VaultUsage([string]$Message) {
    [Console]::Error.WriteLine($Message)
    exit 2
}

foreach ($Key in 'VaultPath', 'Model', 'GcpProject', 'GcpLocation', 'Sources', 'Backup', 'VerifyBackup', 'Restore') {
    if ($PSBoundParameters.ContainsKey($Key) -and
        ([string]::IsNullOrWhiteSpace($PSBoundParameters[$Key]) -or $PSBoundParameters[$Key] -like '-*')) {
        Stop-VaultUsage "-$Key requires a nonempty value."
    }
}
$ToolArgs = @()
if ($Cached -and -not $Sources) { Stop-VaultUsage "-Cached requires -Sources." }
if ($WorkflowArgs -and -not $Workflow) { Stop-VaultUsage "-WorkflowArgs requires -Workflow." }
if ($Workflow) { $ToolArgs += $Workflow; if ($WorkflowArgs) { $ToolArgs += $WorkflowArgs } }
if ($Health) { $ToolArgs += 'health' }
if ($Lint) { $ToolArgs += 'lint' }
if ($Sources) { $ToolArgs += @('sources', $Sources) }
if ($Cached) { $ToolArgs += '--cached' }
if ($Backup) { $ToolArgs += @('backup', '--output', $Backup) }
if ($VerifyBackup) { $ToolArgs += @('backup', '--verify', $VerifyBackup) }
if ($Restore) {
    if (-not $PSBoundParameters.ContainsKey('VaultPath')) { Stop-VaultUsage "-Restore requires -VaultPath." }
    $ToolArgs += @('restore', '--from', $Restore)
}
if ($IncludeLocal -and -not $Backup) { Stop-VaultUsage "-IncludeLocal requires -Backup." }
if ($ToolArgs.Count -gt 0) {
    if ($Doctor -or $Verify -or ($Plan -and -not $Restore) -or
        @($Health, $Lint, $Workflow, $Sources, $Backup, $VerifyBackup, $Restore | Where-Object { $_ }).Count -gt 1) {
        Stop-VaultUsage "Choose one vault operation. Only restore supports a preview."
    }
    if ($IncludeLocal) { $ToolArgs += '--include-local' }
    if ($Plan) { $ToolArgs += '--plan' }
    if ($Json) { $ToolArgs += '--json' }
}
if (($Doctor -or $Verify -or $ToolArgs.Count) -and ($Force -or $Model -or $GcpProject -or $GcpLocation -or
    $EnableLocalMcp -or $NoGit -or $NoCommit -or $RecoverBaseline)) {
    Stop-VaultUsage "Setup options cannot be combined with other vault commands."
}
if (($NoGit -and ($NoCommit -or $RecoverBaseline)) -or ($NoCommit -and $RecoverBaseline)) {
    Stop-VaultUsage "Choose one of -NoGit, -NoCommit or -RecoverBaseline."
}
if (($Plan -and ($Doctor -or $Verify)) -or ($Doctor -and $Verify)) {
    Stop-VaultUsage "Choose one of -Plan, -Doctor or -Verify."
}
if ($Json -and -not ($Plan -or $Doctor -or $Verify -or $ToolArgs.Count)) { Stop-VaultUsage "-Json requires -Plan, -Doctor or -Verify." }
if (-not $Json) { Write-Host "=== Preflight Environment Check ===" -ForegroundColor Cyan }

$PythonCmd = $null
foreach ($Line in (Get-Content (Join-Path $ScriptDir "python-candidates.txt"))) {
    $Candidate, $Rest = $Line.Split(" ")
    if (-not (Get-Command $Candidate -ErrorAction SilentlyContinue)) { continue }
    $PrefixArgs = @()
    if ($Rest) { $PrefixArgs = @($Rest) }
    & $Candidate @PrefixArgs -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))"
    if ($LASTEXITCODE -eq 0) {
        $PythonCmd = $Candidate
        break
    }
}
if (-not $PythonCmd) { throw "Python 3.14.x or uv required." }
if ($ToolArgs.Count) {
    & $PythonCmd @PrefixArgs (Join-Path $ScriptDir "vault_tools.py") @ToolArgs --target $VaultPath
    exit $LASTEXITCODE
}
if ($Doctor -or $Verify) {
    $Script = if ($Doctor) { "doctor.py" } else { "verify_guardrails.py" }
    $ReportArgs = @((Join-Path $ScriptDir $Script), "--target", $VaultPath)
    if ($Json) { $ReportArgs += "--json" }
    & $PythonCmd @PrefixArgs @ReportArgs
    if ($Json) { exit $LASTEXITCODE }
    if ($LASTEXITCODE -ne 0) { throw "Vault diagnostics failed." }
    return
}
if (-not $NoGit -and -not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git required unless -NoGit is set."
}

$BootstrapArgs = @(
    (Join-Path $ScriptDir "setup_vault.py"),
    "--target", $VaultPath
)
if ($GcpProject) { $BootstrapArgs += @("--gcp-project", $GcpProject) }
if ($GcpLocation) { $BootstrapArgs += @("--gcp-location", $GcpLocation) }
if ($Model) { $BootstrapArgs += @("--model", $Model) }
if ($Force) { $BootstrapArgs += "--force" }
if ($EnableLocalMcp) { $BootstrapArgs += "--enable-mcp" }
if ($Json) { $BootstrapArgs += "--json" }
if ($Plan) { $BootstrapArgs += "--plan" }
if ($RecoverBaseline) { $BootstrapArgs += "--recover-baseline" }
if ($NoCommit) { $BootstrapArgs += "--no-commit" }
if ($NoGit) { $BootstrapArgs += "--no-git" }
& $PythonCmd @PrefixArgs @BootstrapArgs
if ($Json -or $LASTEXITCODE -eq 2) { exit $LASTEXITCODE }
if ($LASTEXITCODE -ne 0) { throw "Vault setup failed with exit code $LASTEXITCODE" }

if ($Plan) { return }
$ResolvedVault = (Resolve-Path $VaultPath).Path
Write-Host "`nSetup Complete!" -ForegroundColor Green
Write-Host "1. Open vault in your editor -> $ResolvedVault"
Write-Host "2. Launch your preferred AI harness in $ResolvedVault (agy, claude, codex, gemini, or VS Code / Copilot)"
Write-Host "3. Drop a source into raw\ and run:  ingest @raw/<filename>   (or quick-capture into inbox\ via capture)"
