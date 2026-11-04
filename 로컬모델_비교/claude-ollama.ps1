<#
.SYNOPSIS
  사내 Ollama 서버의 모델로 Claude Code를 실행한다(이 창에서만 적용, 끝나면 원래 설정으로 복구).

.EXAMPLE
  .\claude-ollama.ps1 -CheckOnly                         # 서버·모델·문맥 길이만 점검
  .\claude-ollama.ps1 -CheckOnly -Warmup                 # 모델을 실제로 올려 서버 문맥 길이까지 확인
  .\claude-ollama.ps1                                    # 기본 모델(qwen3.8)로 Claude Code 실행
  .\claude-ollama.ps1 -Model gemma4:31b                  # gemma4로 실행
  .\claude-ollama.ps1 -Model gemma4:31b -Context 65536 -- -p "질문"   # -- 뒤는 claude에 그대로 전달
  .\claude-ollama.ps1 -AskPermissions                    # 권한 확인을 켜고 실행(명령마다 허락을 물음)

.NOTES
  - 기본으로 --dangerously-skip-permissions 를 붙인다. 모델이 명령 실행·파일 쓰기·삭제를 묻지 않고 한다.
    작업 폴더에는 원본 사본만 두고, 처음 실행할 때 나오는 확인 화면에서 한 번 동의해야 한다.
  - 실행 정책 때문에 .ps1이 막히면 같은 폴더의 claude-ollama.cmd를 쓴다.
  - 환경변수는 이 PowerShell 프로세스에만 잠시 넣고, claude가 끝나면 원래 값으로 되돌린다.
  - Anthropic은 Claude Code를 Claude가 아닌 모델로 돌리는 구성을 지원하지 않는다. Ollama의 Anthropic 호환 기능으로 동작한다.
#>
[CmdletBinding()]
param(
    [string]$Model = 'qwen3.8:27b-nvfp4',
    [string]$Server = 'http://192.168.50.91:11434',
    # Claude Code가 가정할 문맥 길이. 서버의 OLLAMA_CONTEXT_LENGTH와 맞춘다(권장 65536 이상).
    [int]$Context = 65536,
    # Claude Code를 실행할 폴더(검토할 한글 파일이 있는 폴더). 기본: 이 스크립트의 상위 폴더
    [string]$WorkDir = '',
    [switch]$CheckOnly,
    # 모델을 한 번 호출해 메모리에 올린 뒤 실제 문맥 길이를 확인한다(수십 초 걸릴 수 있음)
    [switch]$Warmup,
    # 기본은 --dangerously-skip-permissions(권한 확인 생략). 이 스위치를 주면 붙이지 않는다.
    [switch]$AskPermissions,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ClaudeArgs
)

$ErrorActionPreference = 'Stop'
# PowerShell 5.1은 param 기본값을 계산할 때 $PSScriptRoot가 비어 있으므로 여기서 정한다
if (-not $WorkDir) { $WorkDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path) }
$ok = $true
function Say($tag, $msg, $color = 'Gray') { Write-Host ("[{0}] {1}" -f $tag, $msg) -ForegroundColor $color }

# ── 1. claude 명령 ──────────────────────────────────────────────────────────
$claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $claude) {
    foreach ($p in @("$env:USERPROFILE\.local\bin\claude.exe", "$env:APPDATA\npm\claude.cmd")) {
        if (Test-Path -LiteralPath $p) { $claude = $p; break }
    }
}
if ($claude) { Say '확인' "Claude Code: $claude" 'Green' }
else {
    $ok = $false
    Say '없음' 'Claude Code 명령줄 프로그램(claude)이 없습니다. 데스크톱 앱과는 별개로 설치해야 합니다.' 'Yellow'
    Say '설치' '일반 PowerShell에서:  irm https://claude.ai/install.ps1 | iex   (또는  winget install Anthropic.ClaudeCode)' 'Yellow'
    Say '설치' "설치 후 창을 새로 열고 'claude --version'으로 확인하세요. 안 잡히면 $env:USERPROFILE\.local\bin 을 PATH에 추가합니다." 'Yellow'
}

# ── 2. 서버와 모델 ──────────────────────────────────────────────────────────
try {
    $ver = Invoke-RestMethod -Uri "$Server/api/version" -TimeoutSec 10
    Say '확인' "Ollama 서버 $Server (버전 $($ver.version))" 'Green'
} catch {
    Say '실패' "Ollama 서버에 접속하지 못했습니다: $Server  ($($_.Exception.Message))" 'Red'
    Say '안내' '서버 PC에서 OLLAMA_HOST=0.0.0.0 으로 실행 중인지, 방화벽에서 11434 포트가 열려 있는지 확인하세요.' 'Yellow'
    exit 2
}
try {
    $show = Invoke-RestMethod -Method Post -Uri "$Server/api/show" -Body (@{ model = $Model } | ConvertTo-Json) -ContentType 'application/json' -TimeoutSec 20
} catch {
    Say '실패' "서버에 '$Model' 모델이 없습니다." 'Red'
    $names = (Invoke-RestMethod -Uri "$Server/api/tags" -TimeoutSec 10).models.name -join ', '
    Say '안내' "서버의 모델: $names" 'Yellow'
    exit 2
}
$caps = @($show.capabilities)
$maxCtx = ($show.model_info.PSObject.Properties | Where-Object { $_.Name -like '*context_length' } | Select-Object -First 1).Value
if ($caps -contains 'tools') { Say '확인' "모델 $Model : 도구 호출 지원 (기능: $($caps -join ', '); 최대 문맥 $maxCtx)" 'Green' }
else { $ok = $false; Say '경고' "모델 $Model 은 도구 호출(tools)을 지원하지 않아 Claude Code에서 쓸 수 없습니다." 'Red' }
if ($maxCtx -and $Context -gt [int]$maxCtx) { Say '경고' "요청한 문맥 $Context 이 모델 최대 $maxCtx 보다 큽니다." 'Yellow' }

# ── 3. 서버 문맥 길이 ───────────────────────────────────────────────────────
if ($Warmup) {
    Say '진행' "$Model 을 메모리에 올리는 중..." 'Gray'
    $body = @{ model = $Model; prompt = 'ok'; stream = $false; options = @{ num_predict = 1 } } | ConvertTo-Json
    try { Invoke-RestMethod -Method Post -Uri "$Server/api/generate" -Body $body -ContentType 'application/json' -TimeoutSec 600 | Out-Null }
    catch { Say '경고' "모델을 올리지 못했습니다: $($_.Exception.Message)" 'Yellow' }
}
$loaded = @((Invoke-RestMethod -Uri "$Server/api/ps" -TimeoutSec 10).models | Where-Object { $_.name -eq $Model })
if ($loaded) {
    $srvCtx = [int]$loaded[0].context_length
    if ($srvCtx -lt $Context) {
        Say '경고' "서버에 올라간 $Model 의 문맥 길이는 $srvCtx 입니다(요청 $Context). 긴 지침·문서가 잘릴 수 있습니다." 'Yellow'
        Say '안내' "서버 PC에서 OLLAMA_CONTEXT_LENGTH=$Context 로 설정하고 Ollama를 다시 시작하세요(GPU 메모리 확인). 또는 -Context $srvCtx 로 맞춰 실행하세요." 'Yellow'
    } else { Say '확인' "서버 문맥 길이 $srvCtx (요청 $Context 이상)" 'Green' }
} else {
    Say '안내' "$Model 은 아직 서버 메모리에 없습니다. 실제 문맥 길이는 첫 요청 때 서버 설정(OLLAMA_CONTEXT_LENGTH)으로 정해집니다. 확인하려면 -Warmup 을 붙이세요." 'Gray'
}

if (-not (Test-Path -LiteralPath $WorkDir)) { Say '실패' "작업 폴더가 없습니다: $WorkDir" 'Red'; exit 2 }
Say '확인' "작업 폴더: $WorkDir" 'Green'

if ($CheckOnly) {
    if ($ok) { Say '결과' '점검 통과. -CheckOnly 없이 실행하면 Claude Code가 열립니다.' 'Green'; exit 0 }
    Say '결과' '점검에서 문제가 있습니다. 위 안내를 확인하세요.' 'Yellow'; exit 1
}
if (-not $claude) { exit 1 }

# ── 4. 이 프로세스에만 환경변수를 넣고 실행 → 끝나면 복구 ───────────────────
$vars = [ordered]@{
    ANTHROPIC_BASE_URL                       = $Server
    ANTHROPIC_AUTH_TOKEN                     = 'ollama'   # 값은 Ollama가 무시하지만 있어야 claude.ai 로그인 대신 이 서버를 쓴다
    ANTHROPIC_API_KEY                        = $null
    ANTHROPIC_MODEL                          = $Model
    ANTHROPIC_DEFAULT_OPUS_MODEL             = $Model
    ANTHROPIC_DEFAULT_SONNET_MODEL           = $Model
    ANTHROPIC_DEFAULT_HAIKU_MODEL            = $Model    # 백그라운드 작업도 같은 모델(서버에 haiku가 없으므로)
    ANTHROPIC_DEFAULT_FABLE_MODEL            = $Model
    CLAUDE_CODE_SUBAGENT_MODEL               = $Model
    CLAUDE_CODE_MAX_CONTEXT_TOKENS           = "$Context"
    CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS   = '1'       # 게이트웨이가 베타 헤더를 거부하는 경우 대비
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = '1'       # 자동 업데이트·원격 측정 등 끄기
}
$saved = @{}
foreach ($k in $vars.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k, 'Process') }
try {
    foreach ($k in $vars.Keys) { [Environment]::SetEnvironmentVariable($k, $vars[$k], 'Process') }
    # auto 모드는 쓰지 않는다: 명령마다 약 8만 자 분량의 판정 규칙을 같은 로컬 모델에 보내 판정받으므로
    # 시간 초과('auto mode's check had no usable answer')로 Bash·쓰기가 모두 막힌다.
    if ($AskPermissions) {
        $permArgs = @('--permission-mode', 'manual')
        Say '안내' '확인 모드(manual)로 실행합니다. 명령마다 허락을 묻습니다.' 'Gray'
    } else {
        $permArgs = @('--dangerously-skip-permissions')
        Say '주의' '권한 확인 없이 실행합니다(--dangerously-skip-permissions). 모델이 명령·파일 변경을 묻지 않고 합니다. 확인을 켜려면 -AskPermissions' 'Yellow'
    }
    Say '주의' '실행 중 Shift+Tab으로 auto 모드로 바꾸지 마세요. 판정도 같은 로컬 모델이 맡아 모든 명령이 막힙니다.' 'Yellow'
    Say '실행' "claude --model $Model $($permArgs -join ' ')  (서버 $Server, 문맥 $Context)  — 끝내려면 /exit" 'Cyan'
    Push-Location -LiteralPath $WorkDir
    try { & $claude --model $Model @permArgs @ClaudeArgs } finally { Pop-Location }
} finally {
    foreach ($k in $vars.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], 'Process') }
}
