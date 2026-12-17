#Requires -RunAsAdministrator
# Installs the Lab Decoder Service into a machine-wide Python installation
# so its LocalSystem service can load Python and pywin32 without user credentials.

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

Write-Host "== Checking for Python ==" -ForegroundColor Cyan
. "$PSScriptRoot\python_runtime.ps1"
$python = Get-LabDecoderPython
$pyVersion = (& $python --version) 2>&1
Write-Host "Using machine-wide Python at $python ($pyVersion)"

Write-Host "== Installing service dependencies into the machine-wide Python ==" -ForegroundColor Cyan
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    throw "Installing Python dependencies failed with exit code $LASTEXITCODE."
}

Write-Host "== Registering pywin32 for machine-wide service use ==" -ForegroundColor Cyan
$pythonScripts = Join-Path (Split-Path $python -Parent) "Scripts"
$pywin32PostInstall = Join-Path $pythonScripts "pywin32_postinstall.py"
if (-not (Test-Path $pywin32PostInstall)) {
    throw "The pywin32 post-install script was not found at $pywin32PostInstall."
}
& $python $pywin32PostInstall -install
if ($LASTEXITCODE -ne 0) {
    throw "The pywin32 post-install step failed with exit code $LASTEXITCODE."
}

if (-not (Test-Path ".env")) {
    Write-Host "== Generating .env with a random session secret ==" -ForegroundColor Cyan
    Copy-Item ".env.example" ".env"
    $chars = [char[]]([char]'a'..[char]'z') + [char[]]([char]'A'..[char]'Z') + [char[]]([char]'0'..[char]'9')
    $secret = -join (1..48 | ForEach-Object { Get-Random -InputObject $chars })
    Add-Content ".env" "SESSION_SECRET_KEY=$secret"
} else {
    Write-Host "== .env already exists, leaving it as-is ==" -ForegroundColor Cyan
}

if (Test-Path "app\main.py") {
    Write-Host "== Compiling application to bytecode and removing source (.py) files ==" -ForegroundColor Cyan
    # Compiles with -b (legacy layout: module.pyc next to module.py, not
    # __pycache__), using THIS machine's own Python - so it's never pinned to
    # a build machine's Python version like a pre-shipped .pyc would be.
    & $python -m compileall -b -q app service_installer.py
    if ($LASTEXITCODE -ne 0) {
        throw "Compiling the application failed with exit code $LASTEXITCODE."
    }
    Get-ChildItem -Path "app" -Recurse -Filter "*.py" | Remove-Item -Force
    Remove-Item "service_installer.py" -Force
    Get-ChildItem -Path "app" -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
} else {
    Write-Host "== Application already compiled (no .py source present), skipping ==" -ForegroundColor Cyan
}

Write-Host "== Installing Windows service ==" -ForegroundColor Cyan
& $python service_installer.pyc install
if ($LASTEXITCODE -ne 0) {
    throw "Installing LabDecoderService failed with exit code $LASTEXITCODE."
}

Write-Host "== Starting Windows service ==" -ForegroundColor Cyan
& $python service_installer.pyc start
$startExitCode = $LASTEXITCODE

Write-Host ""
Start-Sleep -Seconds 2
$service = Get-Service -Name "LabDecoderService" -ErrorAction SilentlyContinue
if ($service -and $service.Status -eq "Running") {
    Write-Host "Done. The Lab Decoder Service is installed and running." -ForegroundColor Green
    Write-Host "Dashboard: http://127.0.0.1:8000  (default login: admin / admin123 unless ADMIN_PASSWORD was set in .env)"
    Write-Host "Health check: http://127.0.0.1:8000/health"
    Write-Host ""
    Write-Host "IMPORTANT: change the default admin password for production use -" -ForegroundColor Yellow
    Write-Host "set ADMIN_PASSWORD in .env, then run: .\manage_service.ps1 restart" -ForegroundColor Yellow
} else {
    Write-Host "The service was installed but did not reach the running state." -ForegroundColor Yellow
    if ($startExitCode -ne 0) {
        Write-Host "The start command returned exit code $startExitCode." -ForegroundColor Yellow
    }
    Write-Host "If a license.lic has not been issued yet, this machine's ID is:" -ForegroundColor Yellow
    Write-Host ""
    & $python -m app.services.license
    Write-Host ""
    Write-Host "Send that ID to your vendor for a license.lic file, place it in" -ForegroundColor Yellow
    Write-Host "this folder (next to service_installer.pyc), then run:" -ForegroundColor Yellow
    Write-Host "  .\manage_service.ps1 start"
    Write-Host ""
    Write-Host "If a license.lic is already here, check logs\service.log for the real cause." -ForegroundColor Yellow
}
