'use strict';
(() => {
  let epoch=0, preview=null, versions=[], boundRevision=null, shown=null;
  const el=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const note=(text,error=false)=>{$('evaluation-message').textContent=text;$('evaluation-message').classList.toggle('error',error);};
  function invalidate(){preview=null;$('evaluation-state').textContent='입력 변경 · 재검토 필요';note('입력이 변경됐습니다. 독립 평가를 다시 실행하세요.');syncControls();}
  function changed(){epoch++;window.siteEvaluation.unsaved=true;invalidate();}
  function syncControls(){
    if(boundRevision!==null&&project&&project.revision!==boundRevision){preview=null;$('evaluation-state').textContent='프로젝트 변경 · 재검토 필요';boundRevision=project.revision;}
    const locked=editorLocked()||!project||dirty;
    $('evaluation-example').disabled=locked||project?.data_class!=='SYNTHETIC_TEST';
    $('evaluation-preview').disabled=locked||!$('evaluation-editor').value;
    $('evaluation-save').disabled=locked||!preview;
  }
  function reset(){epoch++;preview=null;shown=null;versions=[];boundRevision=null;window.siteEvaluation.unsaved=false;$('evaluation-editor').value='';$('evaluation-file').value='';$('evaluation-state').textContent='평가 준비 전';$('evaluation-history').replaceChildren(new Option('저장한 평가 없음',''));for(const id of ['evaluation-svg','evaluation-checks','evaluation-ledger','evaluation-unknown','evaluation-parking','evaluation-shadow','evaluation-version'])$(id).replaceChildren();note('선택한 주동 버전의 배치를 독립적으로 검사합니다.');}
  async function load(p){const token=++epoch;if(!p)return;const rows=await api(`/api/projects/${p.id}/evaluations/versions`);if(token!==epoch||project?.id!==p.id)return;versions=rows;boundRevision=p.revision;$('evaluation-history').replaceChildren(new Option('저장한 평가 선택',''),...rows.map(r=>new Option(`v${r.version} · ${r.name} · ${r.is_current?'현재 입력':'이전 입력'}`,r.id)));syncControls();}
  const svgNode=(tag,attrs)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,v);return n;};
  function draw(r){
    const svg=$('evaluation-svg');svg.replaceChildren();const features=[...(r.display.site?[{geometry:r.display.site,kind:'SITE',id:'시험/사업 경계'}]:[]),...r.display.roads.map(g=>({geometry:g,kind:'ROAD',id:'도로'})),...(r.display.buildable?[{geometry:r.display.buildable,kind:'LINE',id:'건축선 시험 영역'}]:[]),...r.display.buildings.map(b=>({...b,kind:'BUILDING'}))];
    const polys=g=>g.type==='Polygon'?[g.coordinates]:g.coordinates;
    const points=features.flatMap(f=>polys(f.geometry).flat(2));if(!points.length)return;
    const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]),minx=Math.min(...xs),maxx=Math.max(...xs),miny=Math.min(...ys),maxy=Math.max(...ys),pad=Math.max(maxx-minx,maxy-miny)*.04||1;
    svg.setAttribute('viewBox',`${minx-pad} ${-maxy-pad} ${maxx-minx+2*pad} ${maxy-miny+2*pad}`);
    for(const f of features){const d=polys(f.geometry).map(p=>p.map(ring=>'M'+ring.map(p=>`${p[0]},${-p[1]}`).join('L')+'Z').join('')).join('');
      const n=svgNode('path',{d,fill:{SITE:'#eff4ed',ROAD:'#d5dce2',LINE:'none',BUILDING:'#a9c8db'}[f.kind],stroke:f.kind==='LINE'?'#c17444':'#496456','stroke-width':1.2,'vector-effect':'non-scaling-stroke','fill-rule':'evenodd'});n.append(el('title',f.id));svg.append(n);
    }
    for(const condition of r.site_distance_application?.conditions||[])for(const c of condition.checks){
      const points=c.geometry_witness?.coordinates;if(c.geometry_witness?.type!=='LineString'||points?.length!==2)continue;
      const line=svgNode('path',{d:'M'+points.map(p=>`${p[0]},${-p[1]}`).join('L'),fill:'none',stroke:c.model_status==='FAIL'?'#bf492d':'#387c95','stroke-width':2,'stroke-dasharray':'5 3','vector-effect':'non-scaling-stroke','data-distance-kind':condition.kind});
      line.append(el('title',`${condition.kind}: ${fmt(c.measured_distance_m)}m / ${fmt(c.required_distance_m)}m · ${c.model_status}`));svg.append(line);
    }
  }
  const fmt=v=>v==null?'미정':typeof v==='number'?new Intl.NumberFormat('ko-KR',{maximumFractionDigits:4}).format(v):String(v);
  const countSummary=counts=>counts?Object.entries(counts).sort(([a],[b])=>a.localeCompare(b,'ko',{numeric:true})).map(([key,value])=>`${/^[0-9.]+$/.test(key)?key+'형':key} ${fmt(value)}`).join(' / ')||'유형별 집계 없음':'유형별 집계 미정';
  const names={CONTEXT_SOURCE:'시험 자료 출처',SITE_INPUT:'사업경계 준비',CONTAINMENT:'사업경계 안에 포함',COLLISION:'주동 겹침·접촉',USE_ELIGIBILITY:'공동주택 입지',BOUNDARY_SETBACK:'경계 이격 (m)',ROAD_SETBACK:'도로 이격 (m)',BUILDING_LINE:'건축 가능 영역',BUILDING_SEPARATION:'동간 이격 (m)',HEIGHT:'모델 높이 (m)',STOREYS:'전체 층수',COVERAGE:'시험 건폐율 (%)',FAR:'시험 용적률 (%)',SUNLIGHT:'법정 일조',FACILITIES:'부대시설·조경 면적',PARKING_DEMAND:'주차 필요량 산정',FIRE_EGRESS_ACCESS:'소방·피난·접근',MIX:'대지별 세대 구성',PLANNING_UNIT_TYPES:'계획조건의 허용 주택형',PLANNING_EXCLUSIVE_AREA:'계획조건의 실제 전용면적',PLANNING_STOREYS:'계획조건의 층수',PLANNING_COVERAGE:'계획조건의 건폐율',PLANNING_FAR:'계획조건의 용적률',PLANNING_BRIEF:'조건부 계획 검토 범위',OTHER_USE_AREA:'비주거 면적 관계'};
  function render(r,historical=false){
    Object.assign(names,{REAL_DAYLIGHT_BOUNDARY:'채광창 대지경계 이격',REAL_NORTH_SUNLIGHT:'정북 일조 이격',REAL_BUILDING_SEPARATION:'인동거리 · 검토 조건'});
    shown=r;preview=historical?null:r;boundRevision=project.revision;
    $('evaluation-state').textContent=(historical&&r.is_current===false?'이전 입력 · ':'')+({PASS:'검사 범위 통과',FAIL:'필수 항목 실패',UNKNOWN:'미정 항목 있음'}[r.status])+' · '+r.data_class+' · 실대지 적합 미확정';
    $('evaluation-checks').replaceChildren();const table=document.createElement('table'),head=document.createElement('tr');for(const t of ['검사','판정','실측 / 기준','범위·사유'])head.append(el('th',t));table.append(head);
    for(const c of r.checks){const tr=document.createElement('tr');tr.dataset.rule=c.rule_id;tr.dataset.status=c.status;const result=el('td',c.status);result.className='evaluation-'+c.status.toLowerCase();const label=el('td',names[c.rule_id]||c.rule_id);label.title=c.rule_id;let measure=typeof c.measured==='boolean'?(c.measured?'허용':'불허'):c.measured==null&&c.limit==null?'사유 참조':fmt(c.measured)+(c.limit==null?'':' / '+fmt(c.limit));if(c.rule_id==='MIX'&&c.details?.unit_counts)measure=countSummary(c.details.unit_counts);tr.append(label,result,el('td',measure),el('td',c.reason));table.append(tr);}
    $('evaluation-checks').append(table);$('evaluation-ledger').replaceChildren();
    for(const d of r.site_distance_application?.conditions||[]){
      const detail=el('details',''),head=el('summary',`${names['REAL_'+d.kind]||d.kind} · 거리 ${d.check_count}건 · ${d.model_status}`);detail.className='distance-review';detail.dataset.kind=d.kind;detail.append(head,el('p','검토한 경계·기준고·배율의 조건부 계산입니다. 법규 적합 승인과 다릅니다.'));
      for(const c of d.checks){detail.append(el('p',`${c.building_id||c.source_building_id||''} ${c.wall_id||''} · ${c.model_status} · 측정 ${fmt(c.measured_distance_m)}m / 필요 ${fmt(c.required_distance_m)}m${c.part_height_m!=null?' · 부분 높이 '+fmt(c.part_height_m)+'m':''}`));}
      if(d.omitted_check_count)detail.append(el('p',`추가 ${d.omitted_check_count}건은 집계에 포함되며 화면에서는 생략했습니다.`));
      for(const reason of d.unresolved_reasons||[])detail.append(el('p','추가 확인: '+reason));$('evaluation-checks').append(detail);
    }
    for(const [label,value]of [['전체 세대수',r.ledger.total_units],['주택형별 세대수',countSummary(r.ledger.unit_counts)],['전용면적 합계 (㎡)',r.ledger.exclusive_area_m2],['외곽 투영 합집합 (㎡)',r.ledger.gross_footprint_union_m2],['시험 용적률 (%)',r.ledger.test_far_pct],['법정 용적률 (%)',r.ledger.regulatory_far_pct],['시험 주차 필요량',r.ledger.parking_demand?.total_required],['실제 유효 주차대수',null]]){const box=document.createElement('div');box.append(el('span',label),el('strong',fmt(value)));$('evaluation-ledger').append(box);}
    $('evaluation-unknown').replaceChildren(...r.unknown_reasons.map(t=>el('li',t)));
    $('evaluation-version').replaceChildren(el('p',`경계: ${r.dependencies.site_version_id||'미정'} · 규칙표 초안: ${r.dependencies.rule_draft_id||'미정'} · 주동 ${r.template_versions.length}개 버전 · 입력 해시 ${r.dependencies_sha256}`));
    $('evaluation-parking').replaceChildren();const parking=r.ledger.parking_demand;
    if(parking){$('evaluation-parking').append(el('p',`올림 단위: ${parking.rounding_scope} · 중간 계산: 정확한 유리수 · 전체 필요량 ${fmt(parking.total_required)}대. 공급 충족은 미검증.`));const pre=el('pre',JSON.stringify({groups:parking.groups,quotas:parking.quotas},null,2));$('evaluation-parking').append(pre);}else $('evaluation-parking').append(el('p','주차 적용 기준·산정 구간 미정'));
    $('evaluation-shadow').replaceChildren(el('p',r.shadow_limits),...r.shadow_diagnostics.map(s=>el('p',`${s.probe_id}: 표본 일조 합계 ${s.sampled_sunlit_minutes}분 · 연속시간/법정 일조 미정`)));
    draw(r);syncControls();
  }
  async function run(save){
    if(editorLocked()||!project||dirty)return;const token=++epoch,id=project.id;window.siteEvaluation.busy=true;lockEditor();note('저장한 주동 입력에서 형상·원장·규칙을 독립 재계산합니다.');
    try{const d=JSON.parse($('evaluation-editor').value);delete d.expected_revision;const r=await api(`/api/projects/${id}/evaluations/${save?'versions':'preview'}`,{method:'POST',body:JSON.stringify({...d,expected_revision:project.revision})});if(token!==epoch||project?.id!==id)return;
      if(save){project=r.project;boundRevision=project.revision;window.siteEvaluation.unsaved=false;await load(project);render(r.evaluation,true);$('evaluation-history').value=r.evaluation.id;note(`평가 v${r.evaluation.version}을 불변 버전으로 저장했습니다.`);$('save-state').textContent=`저장 완료 · v${project.revision} · 독립 평가`;}else{render(r);note('독립 평가 완료. 미정 검사는 전체 적합 판정으로 바뀌지 않습니다.');}
    }catch(e){if(token===epoch)note(e.message,true);}finally{window.siteEvaluation.busy=false;lockEditor();}
  }
  window.siteEvaluation={busy:false,unsaved:false,reset,load,invalidate,syncControls,showSearchEvaluation:r=>{$('evaluation-editor').value=JSON.stringify(r.input,null,2);window.siteEvaluation.unsaved=true;render(r);note('탐색 후보를 현재 입력으로 독립 재검사했습니다. 평가 저장은 가능하며 최종 배치 선택은 별도 절차입니다.');}};
  $('evaluation-editor').oninput=changed;
  $('evaluation-file').onchange=async()=>{if(editorLocked())return;const token=++epoch;try{const f=$('evaluation-file').files[0];if(!f)return;if(f.size>2_000_000)throw Error('평가 JSON은 2MB 이하로 준비하세요.');const d=JSON.parse(await f.text());if(token!==epoch)return;$('evaluation-editor').value=JSON.stringify(d,null,2);changed();note('배치 입력 JSON을 읽었습니다. 독립 평가를 실행하세요.');}catch(e){note(e.message,true);}};
  $('evaluation-example').onclick=async()=>{if(editorLocked()||!project)return;const token=++epoch;window.siteEvaluation.busy=true;lockEditor();try{const d=await api(`/api/projects/${project.id}/evaluations/test-example`);if(token!==epoch)return;$('evaluation-editor').value=JSON.stringify(d,null,2);window.siteEvaluation.unsaved=true;preview=null;boundRevision=project.revision;$('evaluation-state').textContent='SYNTHETIC_TEST 배치 준비 · 평가 전';note('독자 시험 대지·가정 규칙을 불러왔습니다. 실제 3개 필지와 관계없는 회귀 입력입니다.');}catch(e){note(e.message,true);}finally{window.siteEvaluation.busy=false;lockEditor();}};
  $('evaluation-preview').onclick=()=>run(false);$('evaluation-save').onclick=()=>run(true);
  $('evaluation-history').onchange=()=>{const r=versions.find(v=>v.id===$('evaluation-history').value);if(!r)return;$('evaluation-editor').value=JSON.stringify(r.input,null,2);window.siteEvaluation.unsaved=false;render(r,true);note(`저장한 평가 v${r.version}. ${r.is_current?'현재 입력 버전과 일치합니다.':'프로젝트 입력이 바뀌어 재평가가 필요합니다.'}`);};
  reset();syncControls();
})();
