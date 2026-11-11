param(
    [switch]$LocalBuild,
    [switch]$Offline,
    [ValidateRange(1, 600)][int]$DockerTimeoutSeconds = 120
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($LocalBuild -and $Offline) { throw 'Choose either -LocalBuild or -Offline.' }
$dockerCommand = Get-Command docker -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $dockerCommand) { throw 'Install and start Docker Desktop first.' }

function Get-DockerContainerOs {
    # Redirect outside PowerShell: native stderr must not become a terminating
    # NativeCommandError on Windows PowerShell 5.1. Bound each readiness probe.
    $probe = New-Object System.Diagnostics.Process
    $probe.StartInfo.FileName = $dockerCommand.Source
    $probe.StartInfo.Arguments = 'info --format "{{.OSType}}"'
    $probe.StartInfo.UseShellExecute = $false
    $probe.StartInfo.CreateNoWindow = $true
    $probe.StartInfo.RedirectStandardOutput = $true
    $probe.StartInfo.RedirectStandardError = $true
    try {
        $null = $probe.Start()
        $stdout = $probe.StandardOutput.ReadToEndAsync()
        $stderr = $probe.StandardError.ReadToEndAsync()
        if (-not $probe.WaitForExit(5000)) {
            $probe.Kill()
            return
        }
        if ($probe.ExitCode -eq 0) { return $stdout.GetAwaiter().GetResult().Trim() }
    } finally { $probe.Dispose() }
}

$deadline = [DateTime]::UtcNow.AddSeconds($DockerTimeoutSeconds)
$containerOs = Get-DockerContainerOs
if (-not $containerOs) {
    $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if ((Test-Path -LiteralPath $desktop) -and -not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $desktop -WindowStyle Hidden
    }
    Write-Host "Waiting for the Docker engine (up to $DockerTimeoutSeconds seconds)..."
    while (-not $containerOs -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Seconds 2
        $containerOs = Get-DockerContainerOs
    }
}
if (-not $containerOs) { throw 'Docker engine is not ready. Open Docker Desktop, check its engine status and docker context ls, then retry.' }
if ($containerOs.Trim() -ne 'linux') { throw 'Select Linux containers in Docker Desktop.' }

if ($Offline) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'docker-ctl.ps1'))) {
        throw '-Offline requires the source checkout with docker-ctl.ps1 and compose.offline.yaml. For an install bundle, load the bundled image archive instead.'
    }
    $localImage = docker image ls --quiet pdf-review-memo:local
    if ($LASTEXITCODE -ne 0 -or -not $localImage) {
        throw '-Offline requires an existing pdf-review-memo:local image. Load or build that image first.'
    }
    & (Join-Path $PSScriptRoot 'docker-ctl.ps1') start
    if ($LASTEXITCODE -ne 0) { throw 'Offline startup failed. Check docker-ctl.ps1 logs.' }
    Write-Host 'Password: .\docker-ctl.ps1 password'
    return
}
$archive = Join-Path $PSScriptRoot 'pdf-review-memo-image.tar.gz'
if (Test-Path -LiteralPath $archive) {
    $imageName = docker compose config --images
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose 2.24 or later is required.' }
    $imageExists = $false
    try {
        docker image inspect $imageName 1>$null 2>$null
        $imageExists = $LASTEXITCODE -eq 0
    } catch [System.Management.Automation.RemoteException] {
        # A missing image writes native stderr on Windows PowerShell 5.1.
    }
    if (-not $imageExists) {
        docker load --input $archive
        if ($LASTEXITCODE -ne 0) { throw 'Could not load the Docker image archive.' }
    }
}
if ($LocalBuild) { docker compose -f compose.yaml -f compose.build.yaml up -d --build --wait --wait-timeout 90 }
else { docker compose up -d --wait --wait-timeout 90 }
if ($LASTEXITCODE -ne 0) { throw 'Startup failed. If GHCR reports unauthorized, run docker login ghcr.io -u khpark10 with package access. For the existing local image in this source checkout, run .\start.ps1 -Offline (http://127.0.0.1:8771). Check docker compose logs.' }
Write-Host 'Open: http://localhost:8765'
Write-Host 'Password: docker compose exec review python scripts/show_password.py'
