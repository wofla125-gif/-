# 규모검토

대지 경계와 필지, 지도, 법규 및 계획 조건을 한 화면에서 검토하는 Windows 데스크톱 프로그램입니다. 입력 조건에 따라 건축 규모를 검토하고, 동배치·주차 대안을 비교하거나 결과를 내보낼 수 있습니다. 프로그램에서 조회하고 계산한 결과는 설계 검토 자료로 사용합니다.

## 심사용 Windows 실행본

GitHub Releases의 `SitePlanner-Windows-x64.zip`을 내려받아 전체 압축을 푼 뒤 `SitePlanner.exe`를 실행합니다. Windows x64와 .NET Framework 4.8, Microsoft Edge WebView2 Runtime이 필요합니다. Python 실행 환경과 Leaflet, Codex CLI는 ZIP에 들어 있습니다. 실행 파일을 다른 폴더로 따로 옮기면 함께 들어 있는 라이브러리를 찾을 수 없습니다.

### API 키 입력

오른쪽 위 **계정 선택 → 지도·법규 API 설정**에서 브이월드 인증키와 법령 MCP API 키를 입력합니다. 키를 입력하지 않아도 앱을 시작할 수 있습니다. 지도·법규 연동에는 사용자 본인의 인증 설정이 필요합니다. ChatGPT 기반 고도 조사가 필요하면 앱에서 별도로 로그인합니다. [API 설정 안내](desktop/API설정안내.md)

공개판의 프로젝트와 설정은 현재 Windows 계정의 `%LOCALAPPDATA%\SitePlanningWorkspacePublic`에 저장됩니다. 지도·법규 키는 Windows 사용자 보호 기능으로 암호화해 보관합니다.

## 소스코드

| 폴더 | 역할 |
| --- | --- |
| `app/` | Python API 서버, 규모·배치·주차 계산, 웹 화면 |
| `config/` | 프로그램 기준과 공개 참고 설정 |
| `desktop/host/` | C# Windows 실행 파일과 빌드 스크립트 |
| `desktop/installer/` | Windows 설치 프로그램 소스 |
| `tests/` | 공개 소스에서 실행할 수 있는 테스트 |

Python 3.12 x64와 Node.js가 설치된 환경에서 PowerShell을 엽니다.

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
powershell -ExecutionPolicy Bypass -File .\launch.ps1
```

소스 실행의 기본 주소는 `http://127.0.0.1:8875`입니다. Windows 호스트는 `desktop/host/build.ps1`로 빌드합니다. 배포 ZIP을 재현하려면 소스 의존성을 설치한 Python 3.12 가상환경과 npm으로 설치한 Windows x64 Codex CLI를 준비한 뒤 호스트 및 `desktop/build_payload.py`를 실행합니다. 설치 프로그램을 빌드할 때는 이 ZIP을 `desktop/installer/build.ps1 -PayloadZip <ZIP 경로>`에 전달합니다.

[외부 라이브러리 고지](THIRD_PARTY_NOTICES.md)


[추가 실행 모드 안내](사용안내.md)
