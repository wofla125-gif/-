'use strict';
(() => {
  let busy=false, epoch=0, provider=null, loaded=null;
  const panel=document.createElement('section');panel.id='planning-panel';panel.className='boundary-panel';
  const heading=document.createElement('h2');heading.textContent='AI 계획 · 대지 조건에 맞춘 구성';
  const intro=document.createElement('p');intro.textContent='법규·지침의 근거를 바탕으로 주택형과 구성 조건을 조정하고, 등록 주동과 탐색 결과를 검토합니다.';
  const state=document.createElement('p');state.id='planning-state';
  const body=document.createElement('dl');body.id='planning-conditions';
  const note=document.createElement('p');note.id='planning-note';
  const applied=document.createElement('button');applied.type='button';applied.id='planning-published';applied.className='secondary';applied.textContent='공개 근거 조건 적용';
  const prepare=document.createElement('button');prepare.type='button';prepare.id='planning-prepare';prepare.className='secondary';prepare.textContent='필지 근거 · 검토계획 연결';
  const sourceState=document.createElement('p');sourceState.id='planning-source-state';sourceState.className='hint';
  const assist=document.createElement('button');assist.type='button';assist.id='planning-assist';assist.textContent='AI 분석 · 다음 탐색';
  const result=document.createElement('p');result.id='planning-result';result.setAttribute('aria-live','polite');
  const clausePreview=document.createElement('div');clausePreview.id='planning-clause-preview';clausePreview.setAttribute('aria-live','polite');
  panel.append(heading,intro,state,body,sourceState,note,prepare,applied,assist,result,clausePreview);document.getElementById('library-panel').before(panel);
  function entry(label,value){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;body.append(dt,dd);}
  function reset(){epoch++;loaded=null;provider=null;body.replaceChildren();clausePreview.replaceChildren();state.textContent='프로젝트를 열면 대지별 계획 조건을 확인할 수 있습니다.';note.textContent='';result.textContent='';syncControls();}
  function syncControls(){const locked=editorLocked()||hasUnsavedChanges()||!project;const sources=window.siteParcelLaws?.planningSources()||{sources:[],omitted:0};
    if(hasUnsavedChanges())clausePreview.replaceChildren();
    const ready=status?.planning_flow_version==='planning-improvement-1';
    sourceState.textContent=!ready?'서버 업데이트 적용 대기 · 실행창을 종료하고 같은 폴더의 시작.cmd를 다시 실행하세요.':`자동 조회 근거 ${sources.sources.length}건 · 저장 근거 ${loaded?.inputs.regulatory_basis?.sources.length||0}건${sources.omitted?' · 이번 연결 한도 밖 '+sources.omitted+'건':''}. 자료별 원문 이용범위·법규 적용성은 별도 검토합니다.`;
    prepare.disabled=locked||!ready||!(sources.sources.length||loaded?.inputs.regulatory_basis);
    applied.disabled=locked||!ready||!loaded?.inputs.bound_constraints.length;assist.disabled=locked||!ready||!provider?.configured;}
  async function load(p){const priorId=loaded?.brief?.id,priorProject=loaded?.inputs?.project_id;const ticket=++epoch;body.replaceChildren();loaded=null;if(!p){reset();return;}if(priorProject!==p.id)clausePreview.replaceChildren();
    try{const data=await api(`/api/projects/${p.id}/planning`);if(ticket!==epoch)return;if(priorId!==data.brief?.id)clausePreview.replaceChildren();loaded=data;provider=data.provider;
      const brief=data.brief;
      if(brief){const c=brief.effective;const executionLabel=brief.execution.mode==='LIVE_AI'?'AI 분석 기록':brief.execution.mode==='PUBLISHED_RULE_ADAPTATION'?'공개 근거 적용 · AI 실호출 아님':brief.execution.mode==='SOURCE_REVIEW_PREPARATION'?'근거 연결·검토 준비 · AI 실호출 아님':'시험 응답 · AI 실호출 아님';state.textContent=`계획 v${brief.version} · ${brief.is_current?'현재 대지 조건':'입력 변경 · 재분석 필요'} · ${executionLabel}`;
        entry('전용면적 상한',c.maximum_exclusive_area_m2===null?'미확인':`${c.maximum_exclusive_area_m2}㎡ 이하`);
        entry('구성비',c.mix_policy==='UNCONSTRAINED'?'고정 비율 없이 허용 주택형 조합 탐색':Object.entries(c.mix_targets||{}).map(([k,v])=>`${k}형 ${v}%`).join(' · ')||'미정');
        entry('계획 층수 / 건폐율 / 용적률',`${c.maximum_storeys??'미정'}층 / ${c.coverage_limit_percent??'미정'}% / ${c.far_limit_percent??'미정'}%`);
        entry('계획 설명',brief.proposal.summary);entry('탐색 방향',brief.proposal.search_reason);
        entry('선택 가능한 주동',`${data.inputs.templates.filter(x=>x.eligible).length}개`);
        entry('남은 입력',brief.missing_inputs.join(' · ')||'추가 입력 항목 없음');
        if(brief.input.source_interpretation?.receipts?.length)entry('조문 수치 대조 기록',`${brief.input.source_interpretation.receipts.length}건 · 원문·수치 후보 비보관 · 계산 미적용·실제 적용성 미검증`);
        if(brief.input.source_interpretation?.gaps?.length)entry('이번 조문 분석의 누락',`${brief.input.source_interpretation.gaps.length}건의 자료·형식·범위 제한 · 전체 법규 수집 완료가 아님`);
      }else{state.textContent='대지별 계획 조건을 만들기 전입니다.';entry('연결된 공개 조건',`${data.inputs.bound_constraints.length}개`);}
      const feedback=data.inputs.design_feedback;
      if(brief&&data.feedback_is_current===false)entry('분석 이후 검토 변경','새 지상 선택 또는 배치·주차 검사 결과가 있습니다. 다음 분석에 반영하세요.');
      if(feedback){for(const [kind,label]of [['search','배치'],['parking','주차'],['integration','통합']]){const item=feedback[kind];if(item)entry(label+' 검토 피드백',kind==='search'?`${Object.keys(item.failed_by_rule).length}종 실패 · ${Object.keys(item.unknown_by_rule).length}종 미검증`:`모델 유효 ${item.model_verified_count}면 · 시험 부족 ${item.test_shortage??'미정'}면 · 실제 공급 미정`);}if(feedback.excluded.length)entry('과거 결과 제외',`${feedback.excluded.length}건 · 현재 조건에 사용하지 않음`);}
      note.textContent=provider.configured?'AI는 연결된 순수 법령 조문·출처 요약·주동 집계·실패를 분석합니다. 조문은 일시 분석하고 적용성 미검증 수치는 후보로 구분합니다. 기존 계획조건에서 지속 배치 탐색을 시작하며 새 지상 선택은 직접 결정합니다.':'AI 서버 연결 전입니다. 필지 근거 연결과 공개 조건 적용은 먼저 사용할 수 있습니다. AI시작.cmd에서 마스크 입력창에 OpenAI 키·계정의 모델 ID를 넣으면 연결할 수 있습니다. 시작 자체로 모델을 호출하지 않습니다.';
      const legal=document.createElement('p');legal.textContent='계획 조건에 따른 기획 검토입니다. 실제 법규 적용성·사업경계·상세 안전 검수는 별도로 표시합니다.';body.append(legal);
    }catch(e){state.textContent=e.message;}finally{syncControls();}
  }
  async function run(mode){if(editorLocked()||hasUnsavedChanges()||!project)return;if(status?.planning_flow_version!=='planning-improvement-1'){result.textContent='서버 업데이트 적용 후 다시 실행하세요.';return;}const ticket=epoch,pid=project.id;clausePreview.replaceChildren();busy=true;lockEditor();result.textContent='계획 조건을 분석하고 있습니다…';
    try{const response=await api(`/api/projects/${pid}/planning/${mode}`,{method:'POST',body:JSON.stringify({expected_revision:project.revision,run_search:mode==='assist',background_search:mode==='assist',parcel_sources:window.siteParcelLaws?.planningSources().sources||[]})});
      if(ticket!==epoch||project?.id!==pid)return;
      busy=false;await refreshProjects(response.project.id);if(ticket!==epoch||project?.id!==pid)return;await openProject(response.project.id);
      if(project?.id!==pid||loaded?.brief?.id!==response.brief.id)return;
      result.textContent=response.search?.reason||'대지 조건을 적용하고 계획 버전을 저장했습니다.';
      const labels={coverage_limit_percent:'건폐율',far_limit_percent:'용적률',maximum_storeys:'층수',maximum_exclusive_area_m2:'전용면적'};
      for(const candidate of response.interpretation_preview||[]){const p=document.createElement('p');p.textContent=`조문 해석 후보 · ${labels[candidate.field]} ${candidate.value}${candidate.field.includes('percent')?'%':candidate.field==='maximum_storeys'?'층':'㎡'} · ${candidate.law_title} ${candidate.article_title} · 선택 PNU ${candidate.parcel_ids.length}개 연결${candidate.selected_pnu_set_complete?'':'(일부)'} · 문단 수치 대조만 완료 · 기준일·공간 적용성 미검증 · 계산 미적용`;clausePreview.append(p);}
      if(response.analysis_preview){const p=document.createElement('p');p.textContent=response.analysis_preview.summary;clausePreview.append(p);}
      if(response.interpretation_preview?.length){const p=document.createElement('p');p.className='hint';p.textContent='원문과 해석 후보 숫자는 화면에서 일시 검토하며, 기록에는 출처·조문·해시·미검증 사유만 남깁니다.';clausePreview.append(p);}
    }catch(e){if(project?.id===pid)result.textContent=e.message;}finally{busy=false;lockEditor();}
  }
  prepare.onclick=()=>run('prepare');applied.onclick=()=>run('published');assist.onclick=()=>run('assist');
  window.sitePlanning={get busy(){return busy;},load,reset,syncControls,invalidate(){epoch++;clausePreview.replaceChildren();state.textContent='편집 내용을 저장한 뒤 계획 조건을 다시 분석하세요.';}};
  for(const type of ['input','change'])document.addEventListener(type,()=>queueMicrotask(syncControls));
  reset();
})();
