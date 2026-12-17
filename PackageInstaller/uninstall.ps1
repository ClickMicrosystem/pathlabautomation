#Requires -RunAsAdministrator
# Stops and removes the Lab Decoder Service (does not delete Python packages or data).

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Admin)) {
    Write-Error "Please run this script from an elevated (Run as Administrator) PowerShell prompt."
    exit 1
}

$runtimeHelper = Join-Path $PSScriptRoot "python_runtime.ps1"
if (-not (Test-Path $runtimeHelper)) {
    throw "Missing Python runtime helper: $runtimeHelper"
}
. $runtimeHelper
$python = Get-LabDecoderPython

$entry = if (Test-Path "service_installer.pyc") { "service_installer.pyc" } else { "service_installer.py" }
& $python $entry stop
& $python $entry remove

Write-Host "Lab Decoder Service stopped and removed. Machine-wide Python packages were left installed." -ForegroundColor Green
