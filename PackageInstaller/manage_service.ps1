#Requires -RunAsAdministrator
# Convenience wrapper: manage_service.ps1 <start|stop|restart|status>

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$runtimeHelper = Join-Path $PSScriptRoot "python_runtime.ps1"
if (-not (Test-Path $runtimeHelper)) {
    throw "Missing Python runtime helper: $runtimeHelper"
}
. $runtimeHelper
$python = Get-LabDecoderPython

$entry = if (Test-Path "service_installer.pyc") { "service_installer.pyc" } else { "service_installer.py" }

switch ($Action) {
    "start"   { & $python $entry start }
    "stop"    { & $python $entry stop }
    "restart" {
        & $python $entry stop
        & $python $entry start
    }
    "status"  { Get-Service -Name "LabDecoderService" | Format-List * }
}
