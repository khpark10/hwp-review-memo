#Requires -Version 5.1
<#
.SYNOPSIS
  PDF Review Memo Docker 컨테이너를 시작·정지·재시작·재빌드한다 (Windows).

.DESCRIPTION
  외부 인터넷이 막힌 PC에서도 동작하도록 기본값은 '기존 이미지 레이어 재사용'(오프라인 빌드)이다.
  처음 한 번만 인터넷이 되는 환경에서 전체 이미지를 만들고, 이후에는 코드만 갈아 끼운다.

.EXAMPLE
  .\docker-ctl.ps1 start             # 켜기 (코드 변경 반영)
  .\docker-ctl.ps1 stop              # 끄기 (데이터는 유지)
  .\docker-ctl.ps1 restart           # 재시작
  .\docker-ctl.ps1 rebuild           # 오프라인 재빌드 후 재시작
  .\docker-ctl.ps1 build-full        # 인터넷이 될 때 전체 빌드
  .\docker-ctl.ps1 password          # 접근 비밀번호 확인
  .\docker-ctl.ps1 logs              # 로그 따라가기
  .\docker-ctl.ps1 status            # 상태와 주소
  .\docker-ctl.ps1 nuke              # 컨테이너와 데이터 볼륨까지 삭제
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'restart', 'rebuild', 'build-full', 'password', 'logs', 'status', 'nuke', 'shell', 'doctor')]
    [string]$Action = 'start',

    [string]$Project = 'pdf-review-windows',
    [string]$Port = '8771'
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$ComposeOffline = @('-p', $Project, '-f', 'compose.yaml', '-f', 'compose.offline.yaml', '-f', 'compose.windows.yaml')
$ComposeFull    = @('-p', $Project, '-f', 'compose.yaml', '-f', 'compose.build.yaml', '-f', 'compose.windows.yaml')

# $Args 대신 $Arguments를 쓴다($Args는 PowerShell 자동 변수라 값이 섞인다).
function Invoke-Compose {
    param([string[]]$Arguments)
    & docker compose @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker compose 실패 (exit $LASTEXITCODE)" }
}

# 화면 맨 아래 버전 표시용 빌드 정보(커밋·커밋 시각·빌드 시각). git이 없으면 건너뛴다.
function Set-BuildInfo {
    try {
        $rev = (& git rev-parse --short HEAD 2>$null)
        if ($LASTEXITCODE -eq 0 -and $rev) {
            if (& git status --porcelain -- . 2>$null) { $rev = "$rev-dirty" }
            $env:SOURCE_REVISION = $rev
            $env:SOURCE_DATE = (& git log -1 --format=%cI 2>$null)
        }
    } catch { }
    $env:BUILD_TIME = (Get-Date -Format o)
}

function Show-Status {
    Write-Host ''
    Write-Host '── PDF Review Memo ──────────────────────' -ForegroundColor Cyan
    & docker ps --filter "name=pdf-review" --format '  {{.Names}}  {{.Status}}  {{.Ports}}'
    Write-Host ''
    try {
        $health = Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -TimeoutSec 5 -UseBasicParsing
        Write-Host "  상태: $($health.Content)" -ForegroundColor Green
        Write-Host "  주소: http://127.0.0.1:$Port/" -ForegroundColor Green
    } catch {
        Write-Host '  상태: 응답 없음' -ForegroundColor Yellow
    }
    Write-Host '─────────────────────────────────────────' -ForegroundColor Cyan
}

switch ($Action) {
    'start' {
        Set-BuildInfo
        Invoke-Compose -Arguments ($ComposeOffline + @('up', '-d', '--build', '--wait', '--wait-timeout', '300'))
        Show-Status
    }
    'stop' {
        # 데이터 볼륨은 그대로 둔다.
        Invoke-Compose -Arguments ($ComposeOffline + @('stop'))
        Write-Host '정지했습니다. 문서와 비밀번호는 볼륨에 남아 있습니다.' -ForegroundColor Yellow
    }
    'restart' {
        Invoke-Compose -Arguments ($ComposeOffline + @('restart'))
        Start-Sleep -Seconds 3
        Show-Status
    }
    'rebuild' {
        Set-BuildInfo
        Write-Host '오프라인 재빌드(기존 이미지 레이어 + 코드만 교체)' -ForegroundColor Cyan
        Invoke-Compose -Arguments ($ComposeOffline + @('up', '-d', '--build', '--wait', '--wait-timeout', '300'))
        Show-Status
    }
    'build-full' {
        Set-BuildInfo
        Write-Host '전체 빌드(인터넷 필요: apt, LibreOffice, H2Orestart)' -ForegroundColor Cyan
        Invoke-Compose -Arguments ($ComposeFull + @('up', '-d', '--build', '--wait', '--wait-timeout', '900'))
        Show-Status
    }
    'password' {
        Invoke-Compose -Arguments ($ComposeOffline + @('exec', '-T', 'review', 'python', 'scripts/show_password.py'))
    }
    'logs' {
        Invoke-Compose -Arguments ($ComposeOffline + @('logs', '-f', '--tail', '80', 'review'))
    }
    'status' { Show-Status }
    'doctor' {
        Invoke-Compose -Arguments ($ComposeOffline + @('exec', '-T', 'review', 'python', 'scripts/doctor.py'))
    }
    'shell' {
        Invoke-Compose -Arguments ($ComposeOffline + @('exec', 'review', 'sh'))
    }
    'nuke' {
        Write-Host '컨테이너와 데이터 볼륨을 모두 삭제합니다. 업로드한 문서와 결과도 사라집니다.' -ForegroundColor Red
        $answer = Read-Host '계속하려면 yes 를 입력하세요'
        if ($answer -ne 'yes') { Write-Host '취소했습니다.'; break }
        Invoke-Compose -Arguments ($ComposeOffline + @('down', '-v'))
        Write-Host '삭제했습니다.' -ForegroundColor Yellow
    }
}
