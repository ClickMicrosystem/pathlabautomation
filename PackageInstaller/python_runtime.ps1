function Get-LabDecoderPython {
    $minimumVersion = [version]"3.11.0"
    $registryRoots = @(
        "HKLM:\SOFTWARE\Python\PythonCore",
        "HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore"
    )
    $pythonExecutables = @()
    $candidates = @()

    foreach ($registryRoot in $registryRoots) {
        if (-not (Test-Path $registryRoot)) {
            continue
        }

        foreach ($versionKey in (Get-ChildItem $registryRoot -ErrorAction SilentlyContinue)) {
            $installPathKey = Join-Path $versionKey.PSPath "InstallPath"
            if (-not (Test-Path $installPathKey)) {
                continue
            }

            $installPath = (Get-Item $installPathKey).GetValue("")
            if (-not $installPath) {
                continue
            }

            $pythonExecutables += Join-Path $installPath "python.exe"
        }
    }

    $programFiles = [System.Environment]::GetFolderPath("ProgramFiles")
    if ($programFiles) {
        foreach ($installation in (Get-ChildItem -Path $programFiles -Directory -Filter "Python*" -ErrorAction SilentlyContinue)) {
            $pythonExecutables += Join-Path $installation.FullName "python.exe"
        }
    }

    foreach ($pythonExe in ($pythonExecutables | Select-Object -Unique)) {
        if (-not (Test-Path $pythonExe)) {
            continue
        }

        $details = & $pythonExe -c "import struct,sys; print('%d.%d|%d|%s|%s' % (sys.version_info[0],sys.version_info[1],struct.calcsize('P')*8,sys.prefix,sys.base_prefix))" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $details) {
            continue
        }

        $parts = "$details" -split "\|"
        if ($parts.Count -ne 4) {
            continue
        }

        $version = [version]("$($parts[0]).0")
        $is64Bit = $parts[1] -eq "64"
        $isNotVenv = $parts[2] -eq $parts[3]
        if ($version -lt $minimumVersion -or -not $is64Bit -or -not $isNotVenv) {
            continue
        }

        $userProfile = [System.IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd("\") + "\"
        $fullPythonExe = [System.IO.Path]::GetFullPath($pythonExe)
        if ($fullPythonExe.StartsWith($userProfile, [System.StringComparison]::OrdinalIgnoreCase)) {
            continue
        }

        $candidates += [pscustomobject]@{
            Version = $version
            Path = $fullPythonExe
        }
    }

    $selected = $candidates | Sort-Object Version -Descending | Select-Object -First 1
    if (-not $selected) {
        throw "No usable machine-wide 64-bit Python 3.11+ installation was found. Install Python for all users under the machine's Program Files directory, then run this installer again."
    }

    return $selected.Path
}
