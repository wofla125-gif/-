param([string]$Installation)
$ErrorActionPreference = 'Stop'
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$programs = Join-Path $env:LOCALAPPDATA 'Programs/SitePlanningWorkspacePublic'
if (-not $Installation) {
    $Installation = (Get-ChildItem -LiteralPath $programs -Directory | Where-Object {
        $_.Name -match '^[0-9a-f]{16,64}$' -and [IO.File]::Exists((Join-Path $_.FullName 'payload-manifest.json'))
    } | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
}
if (-not $Installation) { throw '규모검토 실행 환경을 먼저 설치하세요.' }
$Installation = (Resolve-Path -LiteralPath $Installation).Path
if (-not $Installation.StartsWith([IO.Path]::GetFullPath($programs) + '\',[StringComparison]::OrdinalIgnoreCase) -or
    -not (Test-Path -LiteralPath (Join-Path $Installation 'tools/bin/codex.exe')) -or
    -not (Test-Path -LiteralPath (Join-Path $Installation 'runtime/pythonw.exe'))) { throw '설치한 실행 환경을 확인하세요.' }
$runner = Join-Path $programs 'WorkspaceLauncher'
& (Join-Path $PSScriptRoot 'host/build.ps1') -OutputDirectory $runner -WorkspaceExecution
if (-not $?) { throw '작업 폴더 실행기를 만들지 못했습니다.' }
$settings = @{workspace=$workspace;installation=$Installation} | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $runner 'workspace-launch.json'),$settings,[Text.UTF8Encoding]::new($false))
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) '규모검토 공개판.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($shortcut)
$target = Join-Path $runner 'SitePlanner.exe'
if ([IO.File]::Exists($shortcut) -and $link.TargetPath -ne $target) {
    $date = (Get-Item -LiteralPath $shortcut).LastWriteTime.ToString('yyyy-MM-dd')
    $backup = Join-Path $workspace ('백업/' + $date + '/시작메뉴')
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    $hash = (Get-FileHash -LiteralPath $shortcut -Algorithm SHA256).Hash.Substring(0,12)
    $previous = Join-Path $backup ('규모검토-' + $hash + '.lnk')
    if (-not (Test-Path -LiteralPath $previous)) {Copy-Item -LiteralPath $shortcut -Destination $previous}
}
$link.TargetPath=$target
$link.WorkingDirectory=$runner
$link.Description='규모검토 · 이 PC의 작업 폴더에서 실행'
$link.Save()
Write-Output "작업 폴더 실행기 연결 완료: $target"
