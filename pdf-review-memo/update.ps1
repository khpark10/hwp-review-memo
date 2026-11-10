param([switch]$LocalBuild)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if ($LocalBuild) { docker compose -f compose.yaml -f compose.build.yaml up -d --build --wait --wait-timeout 90 }
else {
    docker compose pull
    if ($LASTEXITCODE -ne 0) { throw 'Image pull failed. The existing container has been kept.' }
    docker compose up -d --wait --wait-timeout 90
}
if ($LASTEXITCODE -ne 0) { throw 'Update failed. Check docker compose logs.' }
Write-Host 'Updated. Documents and the access password remain in the existing data volume.'
