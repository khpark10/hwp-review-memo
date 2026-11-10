param([switch]$LocalBuild)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Install and start Docker Desktop first.' }
$containerOs = docker info --format '{{.OSType}}' 2>$null
if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop is not running.' }
if ($containerOs.Trim() -ne 'linux') { throw 'Select Linux containers in Docker Desktop.' }
$archive = Join-Path $PSScriptRoot 'pdf-review-memo-image.tar.gz'
if (Test-Path -LiteralPath $archive) {
    $imageName = docker compose config --images
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose 2.24 or later is required.' }
    docker image inspect $imageName 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) {
        docker load --input $archive
        if ($LASTEXITCODE -ne 0) { throw 'Could not load the Docker image archive.' }
    }
}
if ($LocalBuild) { docker compose -f compose.yaml -f compose.build.yaml up -d --build --wait --wait-timeout 90 }
else { docker compose up -d --wait --wait-timeout 90 }
if ($LASTEXITCODE -ne 0) { throw 'Startup failed. For private images, run docker login ghcr.io first. Check docker compose logs.' }
Write-Host 'Open: http://localhost:8765'
Write-Host 'Password: docker compose exec review python scripts/show_password.py'
