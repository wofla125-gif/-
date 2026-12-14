# P01·P02 의존성 및 고지

실제 Python 전이 의존성 버전은 requirements.lock.txt, JavaScript 전이 의존성은 package-lock.json에 고정한다. 각 패키지의 라이선스 원문은 설치 배포물의 dist-info/licenses 또는 해당 패키지 LICENSE에서 보존한다. 외부 배포를 추가할 때 배포물에 원문과 저작권 고지를 포함하는 검수를 수행한다.

| 패키지 | 사용 | 라이선스 |
|---|---|---|
| FastAPI | 로컬 API | MIT |
| Uvicorn | 로컬 서버 | BSD-3-Clause |
| HTTPX | 제공기관 요청·모의 시험 | BSD-3-Clause |
| Pydantic | 입력 검증 | MIT |
| pytest | 내부 시험 | MIT |
| Leaflet 1.9.4 | 지도 표시 | BSD-2-Clause |
| Playwright | 내부 브라우저 시험 | Apache-2.0 |
| Shapely 2.1.2 | 유효성·합집합·차집합·면적 | BSD-3-Clause |
| pyproj 3.7.2 | CRS·좌표 왕복 | MIT |
| NumPy 2.5.4 | Shapely 전이 의존성 | BSD-3-Clause 및 번들별 별도 고지 |

Leaflet의 LICENSE 원문은 node_modules/leaflet/LICENSE에 있으며 WMTS 표시에는 국토교통부·VWorld 출처를 표시한다. 서버는 조회 결과·타일을 영구 저장하지 않는다. 연구용 오픈소스 후보(GAIA·ParkSolver 등)의 설치·코드 편입은 이 의존성 도입과 별개이며 수행하지 않았다.

Shapely Windows wheel의 GEOS 3.13.1은 LGPLv2.1 고지를 포함하고 Microsoft Visual C++ Runtime 재배포 고지도 별도로 포함한다. 원문은 설치한 shapely-2.1.2.dist-info/licenses의 LICENSE.txt·LICENSE_GEOS·LICENSE_win32에 있다. pyproj의 PROJ 9.5.1 고지는 pyproj-3.7.2.dist-info/licenses의 LICENSE·LICENSE_proj에 있다. NumPy 번들의 고지는 numpy-2.5.4.dist-info/licenses 하위의 원문을 따른다. 서로 다른 번들의 권리를 단일 BSD 또는 MIT로 합치지 않는다. 현재 로컬 설치와 향후 외부 재배포 검수는 별개다.

P02의 전체 전이 의존성과 설치된 라이선스 경로·버전은 research/implementation/dependency-manifest-p02.json에 기록한다. EPSG v11.022와 PROJ 데이터 버전은 좌표 재현 증거에 함께 기록한다.

## P08 연구 평가에만 사용한 외부 구성

ParkSolver 0.1.0 / SHA73c5dd0bca64636e8e0a36af920a59556b610faa의 MIT 고지·원파일 해시를 확인하고 직교열 모듈만 격리 실행했다. Copyright (c) 2026 ParkSolver contributors. 제품에는 코드/의존성을 편입하지 않았다. [고정 허가문](https://github.com/ucalyptus/ParkSolver/blob/73c5dd0bca64636e8e0a36af920a59556b610faa/LICENSE). 별도 평가 경로의 PyYAML6.0.3 역시 제품 의존성이 아니다. 평가/종속 파일 해시와 범위는 research/implementation/p08-parksolver-result.json을 따른다.

## P10 DXF I/O

- ezdxf1.4.3 — MIT, https://pypi.org/project/ezdxf/1.4.3/
- fonttools4.60.1 — MIT 및 배포본에 보존된 외부 MIT/BSD/Apache/OFL 고지, https://pypi.org/project/fonttools/4.60.1/
- pyparsing3.2.5 — MIT, https://pypi.org/project/pyparsing/3.2.5/

고정 Windows CPython3.12 휠 SHA256·복사한 허가문 경로/해시는 research/implementation/p10-dependencies.json, 허가문 전문은 research/implementation/p10-licenses/에 보존한다. 원본 소스는 수정하지 않았다. DXF 입출력 어댑터에만 사용하며 법규·주차·구조 판정 엔진으로 취급하지 않는다. 글꼴을 출력물에 내장하지 않는다. 기존 numpy/typing_extensions 고정 버전을 공유하며 새 의존성 3개를 requirements.lock.txt에 추가했다.
# 원격 서비스 추가: korean-law-mcp

- 프로젝트: https://github.com/chrisryugj/korean-law-mcp
- 공개 서버: https://mcp.gomdori.app/law
- 확인 버전:4.15.21 / MCP2024-11-05 / upstream MIT 라이선스
- 사용 형태: 자체 HTTP 어댑터의 읽기 전용 원격 호출. upstream 소스·NPM 패키지·의존성은 이 전달본에 포함하지 않음.
- 공용 한도와 원문 제공조건이 적용됨. 법령명·ID·조문만 전송하며 기존 사용자 인증값을 자동 공유하지 않음. 원문은 일시 열람, 적용성·완전성은 별도 검수.

## 공식 고시 PDF 일시 해석

pypdf6.21.4 — BSD-3-Clause. https://pypi.org/project/pypdf/6.21.4/
고정 휠·공식 PyPI SHA256·허가문은 research/implementation/site-plan-dependencies.json 및 site-plan-licenses/pypdf-LICENSE.txt를 따른다. 추가 extras나 새로운 전이 의존성 없이 PDF의 텍스트를 일시 추출한다. OCR·도면 판독·법정 적용성 승인 도구가 아니다.
