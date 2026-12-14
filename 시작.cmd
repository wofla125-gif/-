@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "taskLaunchFile=%~dp0launch.ps1"
if exist "%~dp0산출물\로컬통합본\launch.ps1" set "taskLaunchFile=%~dp0산출물\로컬통합본\launch.ps1"
powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%taskLaunchFile%" %*
set "taskLaunchExit=%errorlevel%"
echo(
if "%taskLaunchExit%"=="0" (
    echo 앱 실행이 종료되었습니다.
) else (
    echo 앱을 실행하지 못했거나 중단되었습니다. 종료 코드: %taskLaunchExit%
    echo 위에 표시된 안내를 확인하세요.
)
pause
exit /b %taskLaunchExit%
