"""Read-only next-action projection. Stored evidence is never an actual approval."""
from .geometry import GeometryError,canonical_hash
from .store import ConflictError


def overview(store,pid):
    p=store.get(pid);steps=[]

    def add(key,title,state,reason,target,reference=None):
        steps.append({'id':key,'title':title,'state':state,'reason':reason,'target':target,'reference':reference})

    site=p['site'];scope=site['selection_status']=='SCOPE_CONFIRMED'
    reference=p.get('reference_conditions',{}).get('case',{})
    named_block=reference.get('scope',{}).get('named_block_confirmed_by_user') and p['input_address']==reference.get('input_address')
    add('SCOPE','사업 포함 필지','RECORDED' if scope or named_block else 'NEEDS_INPUT',
        f"저장한 {len(site['selected_parcel_ids'])}개 필지 전체 사업범위 확인 기록" if scope else '사용자 지정 A-2 블록 기록. 지번·실경계 대조는 별도 진행' if named_block else '필지 선택·사업범위 확인 기록 필요','#site-start')
    add('BOUNDARY','경계·산정 면적','RECORDED' if site.get('boundary_is_current') and site.get('project_boundary') else 'STALE' if site.get('boundary_version_id') and not site.get('boundary_is_current') else 'NEEDS_INPUT',
        '기하 검토 기록과 법규 산정 면적은 별도입니다. 법규 산정 면적은 '+('미정' if site['site_area_m2'] is None else '입력 기록 있음'),
        '#boundary-panel',{'id':site['boundary_version_id']} if site['boundary_version_id'] else None)
    regs=p['regulations']
    add('RULES','법규 근거·적용성','DRAFT_ONLY' if regs.get('draft_id') and regs.get('is_current') else 'STALE' if regs.get('draft_id') else 'NEEDS_INPUT',
        '공식 근거·기준일·필지별 적용성 검수 필요. 초안 등록은 실제 법규 확정이 아닙니다.','#legal-panel',
        {'id':regs['draft_id']} if regs.get('draft_id') else None)
    library=p['library'];ids=library['selected_version_ids']
    bound=p.get('real_rules')
    if p['data_class']=='REAL':
        enabled=sum(d['calculation_enabled'] for d in bound['decisions']) if bound else 0
        add('CALCULATION_RULES','검토 조건 계산 연결','RECORDED' if enabled else 'STALE' if p.get('real_rule_binding') else 'NEEDS_INPUT',
            f'{enabled}개 조건이 독립 계산에 연결됨. 법규 적용 확정과 별도.' if enabled else '현재 대지·기준일에 맞는 검토 조건을 연결하세요.',
            '#real-rules-panel',p.get('real_rule_binding'))
    add('LIBRARY','주동 기준층','RECORDED' if ids else 'NEEDS_INPUT',
        f'선택한 주동 버전 {len(ids)}개. 실제 도면·면적표 검수와 법규·피난·구조 검토는 별도입니다.','#library-panel')
    brief=p.get('planning_brief')
    if brief:
        add('INTEGER_POLICY','대지별 계획 구성','RECORDED' if brief.get('is_current') else 'STALE',
            '고정 구성비 없이 대지 조건에 맞는 주동 조합 탐색' if brief['effective']['mix_policy']=='UNCONSTRAINED'
            else '계획 버전에 기록한 구성비·정수 정책으로 비교','#planning-panel',{'id':brief['id']})
    else:
        add('INTEGER_POLICY','대지별 계획 구성','RECORDED' if library['integer_policy'] is not None else 'NEEDS_INPUT',
            'AI 계획에서 적용 지침과 구성 조건을 정합니다. 초기 59·84 구성은 선호값입니다.','#planning-panel')
    # Read only the latest run ID, not every historical population/checkpoint.
    with store.connect() as db:
        row=db.execute('SELECT id FROM search_runs WHERE project_id=? ORDER BY rowid DESC LIMIT 1',(pid,)).fetchone()
    if row:
        try:
            run=store.get_search(pid,row[0]);job=store.get_job(pid,row[0])
            add('SEARCH','배치 탐색','REVIEW_REQUIRED' if run.get('corrupt') else 'RECORDED' if run['is_current'] else 'HISTORICAL',
                '저장점 무결성 확인 필요. 탐색 화면의 복구 기능을 확인하세요.' if run.get('corrupt') else '탐색 '+run['state']['status']+' / 워커 '+job['status']+' · 발견값은 실대지 최대값 증명이 아닙니다.',
                '#layout-search-panel',{'id':run['id'],'revision':run['revision']})
        except GeometryError:
            add('SEARCH','배치 탐색','REVIEW_REQUIRED','저장점 무결성 확인 필요. 탐색 화면의 복구 기능을 확인하세요.','#layout-search-panel',{'id':row[0]})
    else:add('SEARCH','배치 탐색','NEEDS_INPUT','주동·조건·유한 탐색 범위를 등록하세요.','#layout-search-panel')
    selected=p.get('selected_layout');selected_state=None
    if selected:
        selected_state=store.get_selection(pid,selected['id'])
    add('SELECTION','사용자 지상 선택','RECORDED' if selected_state and selected_state['is_current'] else 'HISTORICAL' if selected else 'NEEDS_SELECTION',
        '명시 선택한 지상 버전만 지하로 전달합니다. 후보 최고점은 자동 선택되지 않습니다.','#layout-search-panel',selected)
    for key,title,table,read,target in [
        ('UNDERGROUND','지하 입력','parking_context_versions',store.parking_context,'#parking-panel'),
        ('INTEGRATION','지상·지하 연결','parking_integration_versions',store.integration,'#integration-panel'),
        ('OUTPUT','통합 출력','export_versions',store.export_record,'#export-panel')]:
        with store.connect() as db:row=db.execute(f'SELECT id FROM {table} WHERE project_id=? ORDER BY version DESC LIMIT 1',(pid,)).fetchone()
        state='NEEDS_INPUT';reason='고정 지상에 연결한 입력·검사 버전을 준비하세요.';ref=None
        if row:
            result=read(pid,row[0]);record=result[{'UNDERGROUND':'context','INTEGRATION':'integration','OUTPUT':'export'}[key]]
            state='RECORDED' if result['is_current'] else 'HISTORICAL';ref={k:record[k] for k in ['id','version','sha256']}
            reason='현재 입력의 저장 기록. 실제 적합성/안전 승인은 별도입니다.' if result['is_current'] else '이전 입력 또는 복원 이력입니다. 현재 조건으로 재검사하세요.'
            if key=='INTEGRATION':
                ledger=record['evaluation']['ledger'];reason+=f" 시험 요구 {ledger['test_required']} / 연결 {ledger['connected_model_verified_count']} / 부족 {ledger['test_shortage']}"
                if result['is_current'] and (record['evaluation']['status']=='FAIL' or ledger['test_requirement_status']=='FAIL'):state='FAIL'
            if key=='OUTPUT':
                review=record['summary'].get('model_review');reason+=' 모델 판정 '+(review['status'] if review else '요약 없음')
                if result['is_current'] and review and review['status']=='FAIL':state='FAIL'
        add(key,title,state,reason,target,ref)
    result={'format':'SITE_WORKFLOW_V1','project':{k:p[k] for k in ['id','name','revision','data_class']},
            'steps':steps,'first_action':next((s['id'] for s in steps if s['state'] not in ['RECORDED']),None),
            'actual_case_ready':False,'actual_approval':False,
            'reason':'현재 제품의 기록과 필요한 입력을 안내합니다. 실제 경계·법규·도면·정수정책·상세 안전 검수를 대신하지 않습니다.'}
    if store.get(pid)['revision']!=p['revision']:raise ConflictError()
    result['sha256']=canonical_hash(result)
    return result
