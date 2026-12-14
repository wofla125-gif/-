# WorkspaceLauncher 공개용 사본

이 폴더는 SitePlanningWorkspace의 실행기입니다. 프로그램 본체와 작업 폴더는 포함되어 있지 않으므로 이 폴더만 내려받아서는 실행되지 않습니다. 같은 버전의 프로그램 설치 폴더와 작업 폴더를 별도로 준비해야 합니다.

## 실행 설정

1. `workspace-launch.example.json`을 `workspace-launch.json`으로 복사합니다.
2. `installation`에는 프로그램 설치 폴더의 절대경로를, `workspace`에는 작업 폴더의 절대경로를 입력합니다. JSON에서 Windows 경로의 역슬래시는 `\\`로 입력합니다.
3. `SitePlanner.exe`를 실행합니다. 실제 경로가 들어가는 `workspace-launch.json`은 Git에 포함되지 않습니다.

## API 키

API 키는 이 실행기 폴더의 설정 파일에 넣지 않습니다. 해당 프로그램의 API 키 설정 화면에서 각 사용자가 직접 입력합니다. 기존 설치에서는 키가 Windows 사용자별로 보호되는 `%LOCALAPPDATA%\SitePlanningWorkspace\api-keys.dpapi`에 별도 저장됩니다. 이 파일은 공개 사본에 포함하지 않았습니다.

공개 저장소에 업로드하기 전에 실제 추가할 파일과 변경 사항을 직접 검토하세요. 프로그램 본체, 작업 폴더, 개인 데이터나 다른 설정 파일을 추가할 때도 별도로 확인해야 합니다.
