'use strict';
(() => {
  let epoch=0,context=null,evaluation=null,contexts=[],plans=[],contextDirty=false;
  const el=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const fmt=n=>n==null?'미정':new Intl.NumberFormat('ko-KR',{maximumFractionDigits:2}).format(n);
  const note=(s,error=false)=>{$('parking-message').textContent=s;$('parking-message').classList.toggle('error',error);};
  let alternatives=null,stopRequested=false,exploring=false;
  let handoff=null,handoffRequest=0;
  const handoffPanel=el('section',''),handoffText=el('p',''),handoffList=el('ul',''),handoffAction=el('button','주차안 준비'),handoffRefresh=el('button','준비 상태 확인');
  handoffPanel.id='parking-handoff';handoffText.id='parking-handoff-summary';handoffAction.id='parking-handoff-prepare';handoffRefresh.id='parking-handoff-refresh';
  handoffAction.type=handoffRefresh.type='button';handoffRefresh.className='secondary';
  handoffPanel.append(el('h3','선택 배치에서 주차안으로'),handoffText,handoffList,handoffAction,handoffRefresh);$('parking-ground').after(handoffPanel);
  function showHandoff(){
    const current=handoff&&handoff.project_id===project?.id&&handoff.input_revision===project?.revision&&!dirty;
    const edited=contextDirty||window.siteParking.unsaved;
    handoffList.replaceChildren();
    if(!status?.parking_handoff_version)handoffText.textContent='주차 준비 안내는 다음 정상 서버 재시작 후 사용할 수 있습니다.';
    else if(!current)handoffText.textContent=contextDirty?'편집한 지하 입력을 저장한 뒤 준비 상태를 다시 확인하세요.':'현재 선택의 준비 상태를 확인하세요.';
    else{
      const t=handoff.transferred,d=t?.parking_demand;
      handoffText.textContent=(t?`${fmt(t.total_units)}세대 · 코어 ${t.core_count}개 · 검토 조건 주차 요구 ${fmt(d?.total_required)}대. `:'')+(contextDirty?'제안된 지하 입력을 저장한 뒤 후보를 재검사하세요.':window.siteParking.unsaved?'주차안 미리보기를 확인하고 후보를 저장하세요.':handoff.reason);
      for(const text of (edited?[]:handoff.required_inputs))handoffList.append(el('li','필요: '+text));
      for(const text of (edited?[]:handoff.generated_inputs))handoffList.append(el('li','자동 구성 가능: '+text));
    }
    handoffAction.disabled=editorLocked()||!current||edited||!handoff.can_prepare;
    handoffAction.textContent=current&&handoff.next_action==='PREPARE_CIRCULATION'?'동선과 주차안 함께 준비':'주차안 준비';
    handoffRefresh.disabled=editorLocked()||!project||dirty||contextDirty||window.siteParking.unsaved||!status?.parking_handoff_version;
  }
  async function refreshHandoff(){
    if(!project||!status?.parking_handoff_version)return;
    const token=++handoffRequest,pid=project.id,revision=project.revision,cid=matchesSelection(context)?context.context.id:null;
    const r=await api(`/api/projects/${pid}/parking/handoff`+(cid?'?context_id='+encodeURIComponent(cid):''));
    if(token!==handoffRequest||pid!==project?.id||revision!==project.revision||cid!==(matchesSelection(context)?context.context.id:null))return;
    handoff=r;showHandoff();window.siteWorkspace?.schedule();
  }
  handoffRefresh.onclick=()=>act(refreshHandoff);
  handoffAction.onclick=()=>act(async()=>{
    if(contextDirty||window.siteParking.unsaved)throw Error('편집한 입력을 먼저 저장하거나 정리하세요.');
    await refreshHandoff();const h=handoff,pid=project.id,revision=project.revision,token=epoch;
    if(!h?.can_prepare||h.input_revision!==revision)throw Error(h?.reason||'현재 선택의 준비 상태를 다시 확인하세요.');
    const r=await api(url()+'/prepare-alternative',{method:'POST',body:JSON.stringify({expected_revision:revision,selected_layout_id:h.selected_layout.id,selected_layout_sha256:h.selected_layout.sha256,context_id:h.context.id,context_sha256:h.context.sha256,variant:autoVariant%3})});
    if(token!==epoch||project?.id!==pid||project.revision!==revision)return;
    context=contexts.find(c=>c.context.id===h.context.id&&c.context.sha256===h.context.sha256)||null;
    if(!matchesSelection(context))throw Error('지하 입력이 바뀌었습니다. 새 선택으로 다시 준비하세요.');
    $('parking-rows-editor').value=JSON.stringify(r.candidate.row_inputs,null,2);$('parking-candidate-editor').value=JSON.stringify(r.candidate,null,2);
    if(r.requires_context_save){$('parking-context-editor').value=JSON.stringify(r.context,null,2);contextDirty=true;}
    window.siteParking.unsaved=true;clearResult();render(r.evaluation,!r.requires_context_save);if(r.requires_context_save)evaluation=null;
    if(r.requires_context_save)$('parking-state').textContent='자동 구성 제안 · 입력 저장 후 재검사 필요';
    else autoVariant++;
    note(`주차안 미리보기: 모델 유효 ${r.evaluation.ledger.model_verified_stall_count}면 · 부족 ${fmt(r.evaluation.ledger.test_shortage)}대. `+(r.requires_context_save?'제안된 지하 입력을 저장한 뒤 재검사하면 후보를 저장할 수 있습니다.':'독립 검사 결과를 확인하고 후보를 저장하세요.')+' 실제 유효 공급은 미정입니다.');syncControls();
  });

  const compare=el('button','주차열 대안 탐색'),pause=el('button','비교 일시정지'),alternativeState=el('p',''),alternativeList=document.createElement('div');
  const comparisonHistory=document.createElement('select'),refreshComparisons=el('button','비교 이력 새로고침'),cancelComparison=el('button','이 비교 취소'),recoverComparison=el('button','정상 저장점 복구');
  comparisonHistory.id='parking-comparison-history';comparisonHistory.ariaLabel='서버에 저장한 주차 비교';
  refreshComparisons.id='parking-comparison-refresh';cancelComparison.id='parking-comparison-cancel';recoverComparison.id='parking-comparison-recover';
  for(const b of [refreshComparisons,cancelComparison,recoverComparison]){b.type='button';b.className='secondary';}
  compare.id='parking-explore';compare.type=pause.type='button';pause.id='parking-explore-pause';compare.className=pause.className='secondary';
  const offsets=document.createElement('input'),deltas=document.createElement('input');offsets.id='parking-offsets';deltas.id='parking-count-deltas';offsets.value='0, -1, 1';deltas.value='0, 1, 2';
  const offsetLabel=el('label','열 시작점 이동 범위(m)'),countLabel=el('label','열별 구획 수 변경 범위');offsetLabel.htmlFor=offsets.id;countLabel.htmlFor=deltas.id;
  const alternativePanel=document.createElement('section');alternativePanel.id='parking-alternatives';alternativePanel.append(el('h3','고정 지상 기반 주차 대안 비교'),el('p','비교 진행점을 서버에 저장합니다. 창을 닫은 뒤 비교 이력을 열어 이어갈 수 있습니다. 후보는 재검사 후 직접 저장하세요.'),comparisonHistory,refreshComparisons,offsetLabel,offsets,countLabel,deltas,compare,pause,cancelComparison,recoverComparison,alternativeState,alternativeList);
  $('parking-generate').parentElement.after(alternativePanel);
  const automatic=el('button','지하 조건으로 주차열 자동 생성');automatic.type='button';automatic.id='parking-auto-generate';$('parking-generate').after(automatic);let autoVariant=0;
  automatic.onclick=()=>act(async()=>{if(!matchesSelection(context)||contextDirty)throw Error('현재 지상 선택에 맞는 지하 입력을 먼저 준비하세요.');const r=await api(url()+'/auto-generate',{method:'POST',body:JSON.stringify({context_id:context.context.id,context_sha256:context.context.sha256,variant:autoVariant%3})});autoVariant++;$('parking-rows-editor').value=JSON.stringify(r.candidate.row_inputs,null,2);$('parking-candidate-editor').value=JSON.stringify(r.candidate,null,2);window.siteParking.unsaved=true;render(r.evaluation);note('고정 지하 조건에서 주차열을 생성하고 차량·보행 연결을 검사했습니다. '+r.automatic_generation.scope);});
  const prepareCirculation=el('button','누락된 차로·보행 자동 구성');prepareCirculation.id='parking-prepare-circulation';prepareCirculation.type='button';$('parking-context-save').before(prepareCirculation);
  prepareCirculation.onclick=()=>act(async()=>{if(!matchesSelection(context)||contextDirty||window.siteParking.unsaved)throw Error('편집 중인 입력을 먼저 저장하고 현재 지하 입력을 선택하세요.');
    const r=await api(url()+'/prepare-circulation',{method:'POST',body:JSON.stringify({expected_revision:project.revision,context_id:context.context.id,context_sha256:context.context.sha256})});
    $('parking-context-editor').value=JSON.stringify(r.context,null,2);$('parking-rows-editor').value=JSON.stringify(r.candidate.row_inputs,null,2);$('parking-candidate-editor').value=JSON.stringify(r.candidate,null,2);
    contextDirty=true;window.siteParking.unsaved=true;clearResult();render(r.evaluation,false);evaluation=null;
    $('parking-state').textContent='자동 구성 제안 · 입력 저장 후 재검사 필요';note(`누락된 공간을 제안했습니다. 모델 유효 ${r.evaluation.ledger.model_verified_stall_count}면 / 부족 ${fmt(r.evaluation.ledger.test_shortage)}대. 지하 입력 버전 저장 후 주차 후보를 재검사하세요. `+r.proposal.scope);syncControls();});
  function clearAlternatives(){alternatives=null;alternativeList.replaceChildren();alternativeState.textContent='';compare.textContent='주차열 대안 탐색';}
  function syncControls(){showHandoff();window.siteWorkspace?.schedule();const locked=editorLocked()||!project||dirty;const selected=Boolean(project?.selected_layout);
    prepareCirculation.disabled=locked||!status?.circulation_proposal_version||!matchesSelection(context)||contextDirty||window.siteParking.unsaved||!context.context.missing.some(x=>['차로 미정','walkway_geometry 미정','core_connections 미정','모든 고정 코어의 지하 연결 가정 필요'].includes(x));
    $('parking-example').disabled=locked||!selected||project?.data_class!=='SYNTHETIC_TEST';
    $('parking-context-save').disabled=locked||!selected||!$('parking-context-editor').value;
    $('parking-generate').disabled=locked||contextDirty||!context?.is_current||!['READY_TEST_MODEL','READY_CONDITIONAL_MODEL'].includes(context.context.readiness)||!$('parking-rows-editor').value;
    automatic.disabled=!status?.real_connection_version||locked||contextDirty||!context?.is_current||!['READY_TEST_MODEL','READY_CONDITIONAL_MODEL'].includes(context?.context.readiness);
    $('parking-preview').disabled=locked||contextDirty||!context?.is_current||!$('parking-candidate-editor').value;
    $('parking-save').disabled=locked||contextDirty||!context?.is_current||!evaluation;
    compare.disabled=locked||contextDirty||!context?.is_current||!['READY_TEST_MODEL','READY_CONDITIONAL_MODEL'].includes(context.context.readiness)||!$('parking-rows-editor').value||status?.parking_comparison_flow_version!=='parking-comparison-resume-1'||Boolean(alternatives?.recovery_required)||Boolean(alternatives?.working);
    pause.disabled=!exploring;offsets.disabled=deltas.disabled=locked;
    comparisonHistory.disabled=refreshComparisons.disabled=locked||status?.parking_comparison_flow_version!=='parking-comparison-resume-1';
    cancelComparison.disabled=locked||!alternatives?.runId||['EXHAUSTED','CANCELLED'].includes(alternatives?.status);
    recoverComparison.disabled=locked||!alternatives?.recovery_required||!alternatives?.is_current||alternatives?.working;
    alternativeList.querySelectorAll('button').forEach(b=>b.disabled=locked||exploring||b.dataset.unavailable==='true'||!alternatives?.is_current||Boolean(alternatives?.recovery_required));
  }
  function invalidate(){handoff=null;handoffRequest++;epoch++;evaluation=null;stopRequested=true;clearAlternatives();if(context)context.is_current=false;$('parking-state').textContent='입력 변경 · 다시 확인 필요';syncControls();}
  function reset(){handoff=null;handoffRequest++;epoch++;context=null;evaluation=null;contexts=[];plans=[];contextDirty=false;window.siteParking.unsaved=false;window.siteParking.shown=null;
    stopRequested=true;clearAlternatives();
    comparisonHistory.replaceChildren(new Option('저장한 주차 비교 없음',''));
    for(const id of ['parking-context-editor','parking-rows-editor','parking-candidate-editor','parking-file'])$(id).value='';
    for(const id of ['parking-ledger','parking-svg','parking-checks','parking-quotas','parking-structure'])$(id).replaceChildren();
    for(const id of ['parking-context-history','parking-plan-history','parking-stall'])$(id).replaceChildren(new Option('저장한 버전 없음',''));
    $('parking-state').textContent='지상 선택 필요';$('parking-ground').textContent='';note('지상 선택 버전을 먼저 고정하세요.');
  }
  function history(){
    $('parking-context-history').replaceChildren(new Option('지하 입력 선택',''),...contexts.map(c=>new Option(`v${c.context.version} · ${c.context.name} · ${c.is_current?'현재 선택':'이전 선택'}`,c.context.id)));
    if(context)$('parking-context-history').value=context.context.id;
    $('parking-plan-history').replaceChildren(new Option('주차 후보 선택',''),...plans.map(c=>new Option(`v${c.plan.version} · 모델 유효 ${c.plan.evaluation.ledger.model_verified_stall_count}면 · ${c.is_current?'현재 입력':'이전 입력'}`,c.plan.id)));
  }
  function matchesSelection(c){return Boolean(c?.is_current&&c.context.selected_layout.id===project?.selected_layout?.id&&c.context.selected_layout.sha256===project?.selected_layout?.sha256);}
  async function load(p){if(!p)return;const token=++epoch;const [cs,ps,rs]=await Promise.all([api(`/api/projects/${p.id}/parking/contexts`),api(`/api/projects/${p.id}/parking/plans`),status?.parking_comparison_flow_version==='parking-comparison-resume-1'?api(`/api/projects/${p.id}/parking/comparisons`):Promise.resolve([])]);if(token!==epoch||project?.id!==p.id)return;contexts=cs;plans=ps;if(context){
      const previous=context;context=cs.find(c=>c.context.id===previous.context.id&&c.context.sha256===previous.context.sha256)||{...previous,is_current:false};
      if(!matchesSelection(context)){context.is_current=false;stopRequested=true;clearAlternatives();const old=window.siteParking.shown;evaluation=null;if(old)render(old,false);else $('parking-state').textContent='이전 지상 입력 · 새 지하 입력 필요';}
    }if(!context&&!contextDirty&&!window.siteParking.unsaved){context=cs.find(c=>c.is_current)||null;if(context)$('parking-context-editor').value=JSON.stringify(context.context.input,null,2);}history();comparisonOptions(rs);$('parking-ground').textContent=p.selected_layout?`고정 지상 선택 v${p.selected_layout.version} · ${p.data_class}`:'아직 선택한 지상 배치가 없습니다. 후보 비교에서 직접 선택하세요.';syncControls();try{await refreshHandoff();}catch(e){handoffText.textContent=e.message;}}
  const url=()=>`/api/projects/${project.id}/parking`;
  async function act(fn){if(editorLocked()||!project||dirty)return;window.siteParking.busy=true;lockEditor();try{await fn();}catch(e){note(e.message,true);}finally{window.siteParking.busy=false;lockEditor();}}
  function clearResult(){evaluation=null;clearAlternatives();window.siteParking.shown=null;for(const id of ['parking-ledger','parking-svg','parking-checks','parking-quotas','parking-structure'])$(id).replaceChildren();$('parking-state').textContent='재검사 필요';syncControls();}
  function table(target,headers,rows){const t=el('table',''),head=el('tr','');for(const h of headers)head.append(el('th',h));t.append(head);for(const r of rows){const tr=el('tr','');for(const c of r)tr.append(el('td',String(c)));t.append(tr);}$(target).replaceChildren(t);}
  function selectedChecks(){const result=evaluation||window.siteParking.shown;if(!result)return;const id=$('parking-stall').value,rows=id?result.stalls.filter(r=>r.id===id):result.stalls;table('parking-checks',['구획','모델 판정','검사·사유'],rows.map(r=>[r.id,r.status,r.checks.filter(c=>c.status!=='PASS').map(c=>`${c.rule_id}: ${c.reason}`).join(' / ')||'표시한 형상·동선 검사 통과']));draw();}
  function render(r,current=true){evaluation=current?r:null;const l=r.ledger;$('parking-state').textContent=`${current?'현재 입력':'이전 입력'} · ${r.data_class==='REAL'?'조건부 모델':'시험 모델'} ${l.model_verified_stall_count}면 · 실제 수용량 미정`;
    $('parking-ledger').replaceChildren();for(const [label,n]of [['생성 구획',l.raw_stall_count],['모델 검사 유효',l.model_verified_stall_count],['실패 제외',l.excluded_fail_count],['미검증 제외',l.excluded_unknown_count],[r.data_class==='REAL'?'검토 조건 요구':'시험 요구',l.test_required],[r.data_class==='REAL'?'검토 조건 부족':'시험 부족',l.test_shortage],['실제 유효 주차 공급',l.actual_valid_capacity],['지하 면적 ㎡',l.basement_area_m2]]){const d=el('div','');d.append(el('span',label),el('strong',fmt(n)));$('parking-ledger').append(d);}
    table('parking-quotas',['종류',r.data_class==='REAL'?'검토 조건 의무':'시험 의무','모델 유효','판정'],l.quotas.map(q=>[q.kind,fmt(q.required),fmt(q.provided),q.status]));
    $('parking-structure').replaceChildren(el('p','구조 안전: 미평가 · 하중 전달/전이: 미정 · 확정 굴착량: 미정'),...r.unknown_reasons.map(x=>el('p',x)),el('p',r.scope));
    for(const ramp of r.ramps)$('parking-structure').append(el('p',`${ramp.id}: ${ramp.status} · ${ramp.reasons.join(', ')||'표시한 직선 램프 모델 검사 통과'}`));
    $('parking-stall').replaceChildren(new Option('전체 구획',''),...r.stalls.map(s=>new Option(`${s.id} · ${s.status}`,s.id)));
    // Historical results remain visible, but save is disabled until reinspection.
    window.siteParking.shown=r;selectedChecks();if(!current){evaluation=r;selectedChecks();evaluation=null;}syncControls();
  }
  function draw(){const r=evaluation||window.siteParking.shown,svg=$('parking-svg');svg.replaceChildren();if(!r)return;const polys=g=>g.type==='Polygon'?[g.coordinates]:g.coordinates;
    let minx=Infinity,miny=Infinity,maxx=-Infinity,maxy=-Infinity;
    function path(g,color,stroke='#547069',id='',opacity=1){if(!g)return;const coords=polys(g);const n=document.createElementNS('http://www.w3.org/2000/svg','path');n.setAttribute('d',coords.map(p=>p.map(r=>'M'+r.map(p=>{minx=Math.min(minx,p[0]);maxx=Math.max(maxx,p[0]);miny=Math.min(miny,p[1]);maxy=Math.max(maxy,p[1]);return `${p[0]},${-p[1]}`;}).join('L')+'Z').join('')).join(''));for(const [k,v]of Object.entries({fill:color,stroke,'stroke-width':1,'fill-rule':'evenodd','vector-effect':'non-scaling-stroke',opacity}))n.setAttribute(k,v);n.append(el('title',id));if(id)n.dataset.id=id;svg.append(n);return n;}
    path(r.display.envelope,'#f5f7f2','#58715d','허용 지하 외곽');for(const a of r.display.aisles)path(a.geometry,'#e1e7e8','#a7b6b9',a.id);for(const a of r.ramps)path(a.geometry,'#dde3ed','#8290a4',a.id);path(r.display.walkway,'#c4dce8','#91b8ce','보행');for(const a of Object.values(r.display.accesses))path(a,'#e5edf2','#b6c7ce');for(const a of Object.values(r.display.chargers))path(a,'#d4dfb0','#7c9063');for(const c of r.display.cores)path(c.geometry,'#d6b475','#997d48',c.building_id+'/'+c.id);for(const c of r.display.reservations)path(c.geometry,'#788786','#4f6360',c.id);
    for(const s of r.stalls){const n=path(s.geometry,{PASS:'#b4d2bb',FAIL:'#e6b8b3',UNKNOWN:'#ead8a6'}[s.status],'#5b7762',s.id);n.onclick=()=>{$('parking-stall').value=s.id;selectedChecks();};}
    const selected=r.stalls.find(s=>s.id===$('parking-stall').value);if(selected)for(const m of selected.motion)path(m.sweep,'none',m.kind==='ENTRY_PARK'?'#1b68a0':'#a05824',m.kind,.85);
    if(Number.isFinite(minx)){const pad=Math.max(maxx-minx,maxy-miny)*.025||1;svg.setAttribute('viewBox',`${minx-pad} ${-maxy-pad} ${maxx-minx+2*pad} ${maxy-miny+2*pad}`);}
  }
  window.siteParking={busy:false,unsaved:false,shown:null,reset,load,invalidate,syncControls,
    handoffSnapshot:()=>handoff&&handoff.project_id===project?.id&&handoff.input_revision===project?.revision&&!dirty&&!contextDirty&&!window.siteParking.unsaved?handoff:null,
    prepareAlternative:()=>handoffAction.onclick(),
    automaticReady:()=>Boolean(matchesSelection(context)&&!contextDirty&&['READY_TEST_MODEL','READY_CONDITIONAL_MODEL'].includes(context?.context.readiness)),
    generateAutomatic:()=>automatic.onclick(),
    workspaceSnapshot:()=>{const row=plans.find(r=>r.is_current&&r.plan.selected_layout?.id===project?.selected_layout?.id&&r.plan.selected_layout?.sha256===project?.selected_layout?.sha256);return row?{key:row.plan.id+':'+row.plan.sha256,current:!dirty&&!contextDirty&&!window.siteParking.unsaved,model_verified_count:row.plan.evaluation.ledger.model_verified_stall_count,selectionName:project?.selected_layout?.version?'v'+project.selected_layout.version:null}:null;}};
  $('parking-context-history').addEventListener('change',()=>{handoff=null;handoffRequest++;queueMicrotask(()=>refreshHandoff().catch(e=>{handoffText.textContent=e.message;}));});
  $('parking-context-editor').oninput=()=>{handoff=null;contextDirty=true;window.siteParking.unsaved=true;clearResult();showHandoff();};
  $('parking-rows-editor').oninput=()=>{window.siteParking.unsaved=true;clearResult();showHandoff();};
  $('parking-candidate-editor').oninput=()=>{window.siteParking.unsaved=true;clearResult();showHandoff();};
  $('parking-stall').onchange=()=>{if(evaluation)selectedChecks();else draw();};
  $('parking-file').onchange=async()=>{if(editorLocked())return;const token=++epoch;try{const f=$('parking-file').files[0];if(!f)return;if(f.size>2_000_000)throw Error('입력은 2MB 이하로 준비하세요.');const d=JSON.parse(await f.text());if(token!==epoch)return;$('parking-context-editor').value=JSON.stringify(d.context,null,2);$('parking-rows-editor').value=JSON.stringify(d.rows,null,2);contextDirty=true;window.siteParking.unsaved=true;clearResult();note('보유 지하 입력을 읽었습니다. 버전 저장 후 생성하세요.');}catch(e){note(e.message,true);}};
  $('parking-example').onclick=()=>act(async()=>{const r=await api(url()+'/test-example');$('parking-context-editor').value=JSON.stringify(r.context,null,2);$('parking-rows-editor').value=JSON.stringify(r.rows,null,2);contextDirty=true;window.siteParking.unsaved=true;clearResult();note('실제 조건과 분리된 시험 가정을 읽었습니다. 지상 코어를 옮기지 않습니다.');});
  $('parking-context-save').onclick=()=>act(async()=>{const input=JSON.parse($('parking-context-editor').value);delete input.expected_revision;const r=await api(url()+'/contexts',{method:'POST',body:JSON.stringify({...input,expected_revision:project.revision})});project=r.project;context={context:r.context,is_current:r.is_current};contexts.unshift(context);await window.siteIntegration?.load(project);contextDirty=false;window.siteParking.unsaved=false;clearResult();history();$('parking-state').textContent=r.context.readiness==='NEEDS_INPUT'?'입력 미정 · '+r.context.missing.join(' / '):r.context.readiness==='READY_CONDITIONAL_MODEL'?'실제 기획 조건부 계산 준비':'시험 모델 입력 준비';note('지하 입력·구조 기획 버전을 저장했습니다. 지상 선택은 그대로입니다.');$('save-state').textContent=`저장 완료 · v${project.revision} · 지하 입력`;await refreshHandoff();});
  $('parking-generate').onclick=()=>act(async()=>{const r=await api(url()+'/generate',{method:'POST',body:JSON.stringify({context_id:context.context.id,context_sha256:context.context.sha256,rows:JSON.parse($('parking-rows-editor').value)})});$('parking-candidate-editor').value=JSON.stringify(r.candidate,null,2);window.siteParking.unsaved=true;render(r.evaluation);note('단층 후보를 독립 검사했습니다. 모델 유효면·제외면·부족량을 확인하세요.');});
  offsets.oninput=deltas.oninput=clearAlternatives;
  pause.onclick=()=>{stopRequested=true;alternativeState.textContent='현재 검사 묶음까지 서버에 저장한 뒤 비교를 멈춥니다. 이력에서 이어 비교할 수 있습니다.';};
  function comparisonTime(raw){const d=new Date(raw);return Number.isFinite(d.getTime())?d.toLocaleString('ko-KR',{timeZone:'Asia/Seoul',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'시각 미정';}
  function comparisonOptions(rows){const labels={READY:'준비',PAUSED:'일시정지',EXHAUSTED:'범위 검사 마침',CANCELLED:'취소',CORRUPT:'저장점 손상'};comparisonHistory.replaceChildren(new Option('저장한 비교를 열어 입력·진행점 불러오기',''),...rows.map(r=>new Option(`${comparisonTime(r.created_at)} · ${r.cursor??'?'} / ${r.total_variants??'?'} · ${r.recovery_required?'복구 필요':r.is_current?labels[r.status]||'상태 확인 필요':'이전 조건'}`,r.id)));if(alternatives?.runId)comparisonHistory.value=alternatives.runId;}
  function acceptComparison(r){alternatives={runId:r.run.id,revision:r.control.revision,status:r.control.status,working:r.working,is_current:r.is_current,recovery_required:r.recovery_required,inputKey:JSON.stringify(r.run.input),cursor:r.checkpoint?.cursor===r.total_variants?null:r.checkpoint?.cursor??0,results:r.checkpoint?.results||[],total:r.total_variants};showAlternatives();}
  async function refreshHistory(){const token=epoch,id=project.id,rows=await api(url()+'/comparisons');if(token===epoch&&project?.id===id)comparisonOptions(rows);}
  refreshComparisons.onclick=()=>act(async()=>{const token=epoch,id=project.id,rid=alternatives?.runId;await refreshHistory();if(rid){const r=await api(url()+'/comparisons/'+rid);if(token===epoch&&project?.id===id&&alternatives?.runId===rid)acceptComparison(r);}});
  comparisonHistory.onchange=()=>act(async()=>{const rid=comparisonHistory.value;if(!rid)return;const token=epoch,id=project.id,r=await api(url()+'/comparisons/'+rid);if(token!==epoch||project?.id!==id)return;
    context=contexts.find(c=>c.context.id===r.run.input.context_id)||null;contextDirty=false;if(context)$('parking-context-editor').value=JSON.stringify(context.context.input,null,2);
    $('parking-rows-editor').value=JSON.stringify(r.run.input.rows,null,2);offsets.value=r.run.input.x_offsets_m.join(', ');deltas.value=r.run.input.count_deltas.join(', ');$('parking-candidate-editor').value='';window.siteParking.unsaved=false;clearResult();history();acceptComparison(r);note(r.is_current?'저장한 비교 입력·진행점을 불러왔습니다. 후보는 선택 후 다시 검사하세요.':'이전 조건의 비교 이력입니다. 현재 입력에서 새 비교가 필요합니다.');});
  async function commandComparison(action){const token=epoch,id=project.id,rid=alternatives.runId;const fresh=await api(url()+'/comparisons/'+rid);if(token!==epoch||project?.id!==id)return;const r=await api(url()+'/comparisons/'+rid+'/control',{method:'POST',body:JSON.stringify({expected_control_revision:fresh.control.revision,action})});if(token!==epoch||project?.id!==id)return;acceptComparison(r);await refreshHistory();}
  cancelComparison.onclick=()=>act(()=>commandComparison('CANCEL'));recoverComparison.onclick=()=>act(()=>commandComparison('RECOVER'));
  function showAlternatives(){
    if(!alternatives)return;
    alternativeList.replaceChildren();
    const table=document.createElement('table'),head=document.createElement('tr');
    for(const label of ['이동 / 구획 변경','생성 / 모델 유효','시험 부족','종류별 미달','상태','검토'])head.append(el('th',label));table.append(head);
    const labels={MODEL_REQUIREMENTS_MET:'모델 요구 충족',PARTIAL_SUPPLY:'공급 부족',REVIEW_REQUIRED:'요구 미정',EXCLUDED_RAMP_FAILURE:'램프 실패 제외'};
    for(const row of alternatives.results){const tr=document.createElement('tr'),s=row.summary,l=s?.ledger;
      for(const text of [`${row.offset_m}m / ${row.count_delta>=0?'+':''}${row.count_delta}`,l?`${l.raw_stall_count} / ${l.model_verified_stall_count}`:'미평가',fmt(l?.test_shortage),l?l.quotas.filter(q=>q.status!=='PASS').map(q=>`${q.kind} ${q.provided??'?'} / ${q.required??'?'}`).join(' · ')||'미달 없음':'미평가',s?labels[s.classification]:row.reason])tr.append(el('td',text));
      const cell=document.createElement('td'),choose=el('button','이 대안 재검사');choose.type='button';choose.className='secondary';choose.dataset.unavailable=String(row.status!=='EVALUATED');choose.disabled=row.status!=='EVALUATED'||exploring||editorLocked();
      choose.onclick=()=>act(async()=>{const token=epoch,id=project.id,cid=context.context.id;
        const r=await api(url()+'/comparisons/'+alternatives.runId+'/candidates/'+row.index+'/reinspect',{method:'POST',body:'{}'});
        if(token!==epoch||project?.id!==id||context?.context.id!==cid)return;
        $('parking-rows-editor').value=JSON.stringify(row.rows,null,2);$('parking-candidate-editor').value=JSON.stringify(r.candidate,null,2);window.siteParking.unsaved=true;render(r.evaluation);note('선택한 열 대안을 새로 검사했습니다. 저장 버튼으로 불변 후보를 남길 수 있습니다.');});
      cell.append(choose);tr.append(cell);table.append(tr);
    }
    alternativeList.append(table);alternativeState.textContent=`서버 저장 ${alternatives.results.length} / ${alternatives.total}개 검사 · ${alternatives.recovery_required?'저장점 손상 · 정상 저장점 복구 필요':!alternatives.is_current?'이전 조건 · 새 입력 필요':alternatives.working?'다른 요청 검사 중 · 잠시 후 이력 새로고침':alternatives.status==='CANCELLED'?'사용자 취소':alternatives.cursor===null?'유한 범위 검사 마침':'창을 닫아도 이력에서 이어 비교 가능'} · 창을 닫으면 진행 중인 묶음까지만 저장합니다. 비교 이력은 이 PC에 남고, 명시 저장한 후보만 재개 파일에 포함됩니다. 실제 주차 공급·전역 최적 미확정`;
    compare.textContent=alternatives.cursor===null||alternatives.status==='CANCELLED'?'새 주차 비교 시작':'저장점에서 이어 비교';syncControls();
  }
  compare.onclick=()=>act(async()=>{
    if(status?.parking_comparison_flow_version!=='parking-comparison-resume-1'){note('새 주차 비교 기능은 서버를 정상 재시작한 뒤 사용할 수 있습니다.',true);return;}
    const input={context_id:context.context.id,context_sha256:context.context.sha256,rows:JSON.parse($('parking-rows-editor').value),x_offsets_m:offsets.value.split(',').map(x=>Number(x.trim())),count_deltas:deltas.value.split(',').map(x=>Number(x.trim()))};
    const inputKey=JSON.stringify(input),token=epoch,id=project.id;
    exploring=true;stopRequested=false;syncControls();
    try{
    if(!alternatives||alternatives.inputKey!==inputKey||alternatives.cursor===null||alternatives.status==='CANCELLED'){
      const r=await api(url()+'/comparisons',{method:'POST',body:JSON.stringify({...input,expected_revision:project.revision})});if(token!==epoch||project?.id!==id)return;acceptComparison(r);await refreshHistory();
    }else if(alternatives.status==='PAUSED'){await commandComparison('RESUME');}
    do{
      const r=await api(url()+'/comparisons/'+alternatives.runId+'/step',{method:'POST',body:JSON.stringify({expected_control_revision:alternatives.revision,limit:2})});
      if(token!==epoch||project?.id!==id)return;
      acceptComparison(r);
    }while(alternatives.cursor!==null&&!stopRequested&&alternatives.status==='READY');
    if(stopRequested&&alternatives?.status==='READY')await commandComparison('PAUSE');
    await refreshHistory();
    }finally{exploring=false;if(token===epoch&&project?.id===id){showAlternatives();syncControls();}}
  });
  const planInput=()=>({expected_revision:project.revision,context_id:context.context.id,context_sha256:context.context.sha256,candidate:JSON.parse($('parking-candidate-editor').value)});
  $('parking-preview').onclick=()=>act(async()=>{const r=await api(url()+'/preview',{method:'POST',body:JSON.stringify(planInput())});render(r);note('수정 후보를 독립 재검사했습니다. 화면 숫자는 공통 원장 결과입니다.');});
  $('parking-save').onclick=()=>act(async()=>{const r=await api(url()+'/plans',{method:'POST',body:JSON.stringify(planInput())});project=r.project;plans.unshift({plan:r.plan,is_current:r.is_current});window.siteParking.unsaved=false;history();$('parking-plan-history').value=r.plan.id;render(r.plan.evaluation);await window.sitePlanning?.load(project);await window.siteIntegration?.load(project);note(`주차 후보 v${r.plan.version}을 불변 버전으로 저장했습니다.`);$('save-state').textContent=`저장 완료 · v${project.revision} · 주차 후보`;});
  $('parking-context-history').onchange=()=>{if(editorLocked())return;const c=contexts.find(x=>x.context.id===$('parking-context-history').value);if(!c)return;context=c;contextDirty=false;$('parking-context-editor').value=JSON.stringify(c.context.input,null,2);window.siteParking.unsaved=false;clearResult();note(c.is_current?'저장한 지하 입력을 열었습니다.':'이전 지상 선택의 입력입니다. 새 입력으로 재검사하세요.');syncControls();};
  $('parking-plan-history').onchange=()=>{if(editorLocked())return;const p=plans.find(x=>x.plan.id===$('parking-plan-history').value);if(!p)return;context=contexts.find(x=>x.context.id===p.plan.context.id)||null;contextDirty=false;if(context)$('parking-context-editor').value=JSON.stringify(context.context.input,null,2);$('parking-candidate-editor').value=JSON.stringify(p.plan.evaluation.candidate,null,2);window.siteParking.unsaved=false;render(p.plan.evaluation,p.is_current);note(p.is_current?'저장한 주차 후보를 열었습니다.':'이전 입력의 주차 후보입니다. 원본을 보존하고 현재 입력으로 새 검사를 진행하세요.');};
  reset();syncControls();
})();
