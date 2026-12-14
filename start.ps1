param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8875,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    throw 'Python 가상환경이 없습니다. README.md의 설치 절차를 실행하세요.'
}
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'node_modules/leaflet/dist/leaflet.js'))) {
    throw '지도 라이브러리가 없습니다. npm ci를 실행하세요.'
}
$taskAddress = "http://127.0.0.1:$Port"
$taskProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse('127.0.0.1'), $Port)
$taskProbe.Server.ExclusiveAddressUse = $true
try {
    $taskProbe.Start()
} catch [System.Net.Sockets.SocketException] {
    $taskExisting = $null
    try {
        $taskStatus = Invoke-RestMethod -Uri "$taskAddress/api/status" -TimeoutSec 2 -Method Get
        if ($taskStatus.stage -eq 'P10' -and $taskStatus.baseline_id -match '^B1\.' -and $taskStatus.retention -eq 'TRANSIENT_ONLY') { $taskExisting = $taskStatus }
    } catch { }
    if ($taskExisting) {
        Write-Host "규모검토 앱이 이미 실행 중입니다: $taskAddress" -ForegroundColor Green
        if (-not $CheckOnly) { Start-Process -FilePath "$taskAddress/" }
        exit 0
    }
    Write-Host "$taskAddress 포트가 사용 중이거나 사용이 제한되어 열 수 없습니다. 새 서버를 시작하지 않았습니다." -ForegroundColor Yellow
    Write-Host '기존 서버가 있다면 그 서버 창에서 Ctrl+C로 종료한 뒤, API 키를 설정한 이 PowerShell에서 다시 실행하세요.'
    Write-Host '새 PowerShell의 환경변수는 이미 실행 중인 서버에 전달되지 않습니다.'
    Write-Host '다른 포트가 필요하면 .\start.ps1 -Port 8766처럼 실행하고 브이월드 허용 도메인도 확인하세요.'
    exit 2
} finally {
    $taskProbe.Stop()
}
if ($CheckOnly) {
    Write-Host "$taskAddress 실행 준비 확인 완료. 서버는 시작하지 않았습니다."
    exit 0
}
Write-Host "$taskAddress 에서 규모검토 앱을 시작합니다. 종료: Ctrl+C"
& $taskPython -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port $Port --no-access-log
exit $LASTEXITCODE
