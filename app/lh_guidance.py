"""Source-linked drawing checklist; never an executable statutory RuleSet."""
import json
from pathlib import Path
from .geometry import canonical_hash

def registry():
    return json.loads((Path(__file__).resolve().parents[1]/'config/lh-reference-guidance.json').read_text(encoding='utf-8'))

def contract_hash():
    return canonical_hash(registry())

def drawing_checklist():
    source=registry()
    stages={
        'LH-R03':('DRAWING_PRESENT','등록 주동의 동별 층수·높이 표시'),
        'LH-R04':('PARTIAL','방위·미터축척·선택 경계·동간 측정 표시 / 법정 건축선·도로폭·조경 미정'),
        'LH-R05':('PARTIAL','공통 원장의 세대수·층수·형상지표 표시 / 법정 건폐율·용적률·주차 미정'),
        'LH-R06':('PARTIAL','등록된 층별 세대·코어·계단·승강기 형상 표시 / 실도면 검수 미완료'),
        'LH-R09':('NOT_APPLIED','실제 주차 요구 산정과 LH 적용범위 검토 필요'),
        'LH-R10':('NOT_APPLIED','보행·차량 진입·램프는 현재 배치도에서 미설계'),
        'LH-R16':('NOT_APPLIED','조경·지하 구조·토심은 별도 검토 필요'),
        'LH-R17':('REFERENCE_ONLY','표준코어 예시 참조 / 실제 코어 설계 승인 아님'),
    }
    return {'title':'LH 제공자료 연결','version':source['version'],'sha256':canonical_hash(source),
            'applicability':'NOT_REVIEWED','currentness':'NOT_VERIFIED','compliance_status':'UNKNOWN',
            'sources':source['sources'],
            'notice':'설계지침은 제17차 개정·2024.11.27 시행본, 표준상세도는 파일 V2025.01입니다. 현재 사업 적용성·최신성은 미검수이며 이 목록은 LH 적합 판정이 아닙니다.',
            'items':[{'id':r['id'],'title':r['summary_ko'],'status':stages[r['id']][0],
                      'detail':stages[r['id']][1],'locators':r['locators']} for r in source['requirements']]}
