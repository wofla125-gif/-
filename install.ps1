param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if ($CheckOnly) {
    if (-not (Test-Path -LiteralPath $taskPython)) { throw '가상환경이 없습니다. install.ps1을 실행하세요.' }
    & $taskPython -m pip check
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if (-not (Test-Path -LiteralPath 'node_modules/leaflet/dist/leaflet.js')) { throw '지도 라이브러리가 없습니다.' }
    Write-Host '로컬 의존성 검사 완료. 외부 API 연결·실제 사업 검수는 별도입니다.'
    exit 0
}
if (-not (Test-Path -LiteralPath $taskPython)) {
    $taskSystemPython = Get-Command python -ErrorAction Stop
    & $taskSystemPython.Source -c 'import sys; assert sys.version_info >= (3,12), "Python 3.12 이상 필요"'
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $taskSystemPython.Source -m venv .venv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
& $taskPython -m pip install -r requirements.lock.txt
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $taskPython -m pip check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$taskNpm = Get-Command npm.cmd -ErrorAction Stop
& $taskNpm.Source ci
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host '설치 완료. 시작.cmd 또는 .\launch.ps1로 실행하세요.'
