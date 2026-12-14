'use strict';
(() => {
  let epoch=0, choices=new Map(), drafts=[], preview=null, searchPage=1, query='', provider='EUM';
  const note=(text,error=false)=>{$('legal-message').textContent=text;$('legal-message').classList.toggle('error',error);};
  const key=s=>`${s.provider}:${s.record_id}`;
  const line=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  function change(){epoch++;window.siteRegulations.unsaved=true;preview=null;note('조건 변경이 있습니다. 초안을 다시 검토·저장하세요.');syncControls();}
  function renderChoices(){
    $('legal-selected').replaceChildren();
    const ordered=[...choices.values()].map(s=>({s,role:window.siteParcelLaws?.sourceRole?.(s)||{role:'SUPPLEMENTARY',order:9,label:'근거 후보'}})).sort((a,b)=>a.role.order-b.role.order||a.s.title.localeCompare(b.s.title));let lastRole=null;
    for(const {s,role} of ordered){
      if(lastRole!==role.role){const head=line('li',role.label);head.className='legal-candidate-tier';head.dataset.role=role.role;$('legal-selected').append(head);lastRole=role.role;}
      const row=document.createElement('li'),remove=line('button','제외');remove.type='button';remove.className='secondary';remove.disabled=editorLocked();
      remove.onclick=()=>{choices.delete(key(s));change();renderChoices();};
      row.append(line('span',`${s.provider} · ${s.title} · ${s.issued_on||'공포·고시일 미확인'}${s.parcel_ids?.length?' · 갑지 연결 '+s.parcel_ids.length+'개 필지':''}`),remove);$('legal-selected').append(row);
    }
    if(!choices.size)$('legal-selected').append(line('li','선택한 공식 근거가 없습니다.'));
  }
  function addParcelSources(sources){
    if(editorLocked())return;
    let added=0,skipped=0;
    for(const s of sources){
      const id=key(s),old=choices.get(id),ids=[...new Set([...(old?.parcel_ids||[]),...(s.parcel_evidence||[]).map(e=>e.pnu)])].filter(p=>selected.has(p));
      if(!ids.length)continue;
      if(!old&&choices.size>=20){skipped++;continue;}
      choices.set(id,{provider:s.provider,record_id:s.record_id,title:s.title,issued_on:s.issued_on,reference:s.reference,parcel_ids:ids,planning_review_role:s.planning_review_role,planning_review_policy:s.planning_review_policy});added++;
    }
    if(added){change();renderChoices();}
    note(`${added}건의 갑지 연결 근거 후보를 추가했습니다.${skipped?' 초안당 20건 한도로 '+skipped+'건은 추가하지 못했습니다.':''} 저장 때 현재 필지와의 연결을 다시 조회합니다.`);
  }
  function pruneParcelSources(ids){
    const wanted=new Set(ids);let changed=false;
    for(const [id,s] of choices){
      if(!s.parcel_ids?.length)continue;
      const keep=s.parcel_ids.filter(p=>wanted.has(p));
      if(keep.length===s.parcel_ids.length)continue;
      changed=true;if(keep.length)s.parcel_ids=keep;else choices.delete(id);
    }
    if(changed){change();renderChoices();}
  }
  function syncControls(){
    window.siteReview?.schedule();
    const locked=editorLocked();
    $('legal-preview').disabled=locked||!project||dirty;
    $('legal-save').disabled=locked||!project||dirty||!preview;
    document.querySelectorAll('#legal-selected button').forEach(b=>b.disabled=locked);
  }
  function reset(){epoch++;choices.clear();drafts=[];preview=null;window.siteRegulations.unsaved=false;
    for(const id of ['legal-date','legal-use','legal-route','scenario-base','scenario-cap'])$(id).value='';
    for(const id of ['legal-selected','legal-results','legal-pages','legal-ledger','legal-missing','legal-source-reviews','scenario-steps'])$(id).replaceChildren();
    $('legal-history').replaceChildren(new Option('저장된 초안 없음',''));$('legal-state').textContent='적용 기준 미정';$('scenario-result').textContent='가정 없음';renderChoices();note('프로젝트를 열거나 저장한 뒤 검토하세요.');
  }
  function invalidate(){epoch++;preview=null;syncControls();note('대지 입력이 변경됐습니다. 프로젝트 저장 후 근거를 다시 검토하세요.');}
  function render(result,historical=false){
    preview=historical?null:result;
    $('legal-state').textContent='규칙표 초안 · 적합성 미정';$('legal-ledger').replaceChildren();$('legal-missing').replaceChildren();$('legal-source-reviews').replaceChildren();
    for(const r of result.rules){const row=document.createElement('div');row.append(line('span',r.label),line('strong',`미정${r.candidate_count?' · 추출 후보 '+r.candidate_count+'건':''}`));$('legal-ledger').append(row);}
    for(const m of result.missing)$('legal-missing').append(line('li',m));
    for(const s of result.sources){
      const box=document.createElement('article');box.className='legal-source-review';const a=line('a',s.title);a.href=s.reference;a.target='_blank';a.rel='noopener noreferrer';box.append(a);
      box.append(line('p',(window.siteParcelLaws?.sourceRole?.(s)?.label||'근거 후보')+' · 검토 순서이며 자동 적용 규칙이 아닙니다.'));
      const stateLabels={EUM_PROVISIONS_COLLECTED:'토지이음 규제법령 조문 조회됨',BODY_WITH_ATTACHMENT_LIST:'본문 조회됨',BODY_COLLECTED:'본문 조회됨',LIST_ONLY:'목록만 조회됨',METADATA_ONLY:'서지 정보만 조회됨',PARTIAL_BODY:'본문 일부만 조회됨',FETCH_FAILED:'조회 실패',MISSING_OR_UNLISTED:'미확보',LISTED_NOT_FETCHED:'목록 확인·내용 미검토',ANNEX_CONTENT_NOT_VERIFIED:'별표 내용 미검토',FUTURE_EFFECTIVE:'기준일 이후 시행',DATE_REACHED_SCOPE_UNVERIFIED:'시행일 도달·적용성 미검토',UNKNOWN:'미확인'};
      box.append(line('p',`수집: ${stateLabels[s.collection_status]||'미확인'} / 첨부: ${stateLabels[s.attachment_status]||'미확인'} / 시점: ${stateLabels[s.temporal_status]||'미확인'} / 공간 적용·전체 이력: 미검증`));
      if(s.original_law_status)box.append(line('p','토지이음 제공 조문입니다. 국가법령정보 원문·요청 관할의 독립 대조는 미검증입니다.'));
      if(s.history_flags?.length)box.append(line('p','변경·적용례 검토 단서: '+s.history_flags.join(', ')));
      if(s.error_message)box.append(line('p',s.error_message));
      if(s.collection_transport==='KOREAN_LAW_MCP'){box.append(line('p','korean-law-mcp 원문 연결 · 전체 내용·별표·적용성 검수 전'),line('p',s.article?`요청 조문: ${s.article}`:'목차·개요 조회 · 개별 조문 본문 확보와 다릅니다.'));if(s.view_text){const full=document.createElement('details');full.append(line('summary','MCP 수신 자료 · 일시 열람'),line('pre',s.view_text));box.append(full);}}
      if(s.candidates?.length){const raw=document.createElement('details');raw.append(line('summary','미검증 발췌 보기 · 적용값 아님'),line('p','예외 배율·다른 지역 기준이 섞일 수 있습니다. 수치별 적용 조문·대상·기준일 검토가 필요합니다.'),line('pre',s.candidates.map(c=>`${c.location} · ${result.rules.find(r=>r.metric===c.metric)?.label||'수치'} ${c.value}${c.unit} · 미검증 추출\n${c.excerpt}`).join('\n\n')));box.append(raw);}
      if(s.attachments?.length)box.append(line('p','첨부 목록만 확인: '+s.attachments.join(' / ')));
      $('legal-source-reviews').append(box);
    }
    if(result.scenario)renderScenario(result.scenario);
    note(historical?`저장 초안 v${result.version} · 원문·추출 내용은 다시 조회하세요. 적합성은 미정입니다.`:'원문 수집과 규칙표 초안을 검토했습니다. 적용 기준은 미정이며 초안으로 저장할 수 있습니다.');syncControls();
  }
  function context(){return {business_mode:project?.business_scope?.business_mode||'GENERAL_NEW_CONSTRUCTION',reference_date:$('legal-date').value||null,planned_use:$('legal-use').value.trim()||null,approval_route:$('legal-route').value.trim()||null};}
  function scenario(){
    const rows=[...document.querySelectorAll('.scenario-step')];
    if(!$('scenario-base').value&&!$('scenario-cap').value&&!rows.length)return null;
    return {base_far_pct:$('scenario-base').value||null,assumed_cap_pct:$('scenario-cap').value||null,steps:rows.map(row=>({label:row.children[0].value.trim(),operation:row.children[1].value,value:row.children[2].value,exclusive_group:row.children[3].value.trim()||null}))};
  }
  function addStep(step={}){
    const row=document.createElement('div');row.className='scenario-step';
    const name=document.createElement('input'),op=document.createElement('select'),value=document.createElement('input'),group=document.createElement('input'),remove=line('button','삭제');
    name.placeholder='조건 이름';name.ariaLabel='인센티브 조건 이름';name.maxLength=100;name.value=step.label||'';
    op.append(new Option('+ %p','ADD_PERCENTAGE_POINTS'),new Option('× 배율','MULTIPLY'));op.ariaLabel='가산 또는 배율';op.value=step.operation||'ADD_PERCENTAGE_POINTS';
    value.type='number';value.step='0.0001';value.min='0.0001';value.max='1000';value.ariaLabel='인센티브 값';value.value=step.value||'';
    group.placeholder='상호배타 그룹';group.ariaLabel='상호배타 그룹';group.maxLength=100;group.value=step.exclusive_group||'';
    remove.type='button';remove.className='secondary';remove.onclick=()=>{row.remove();change();};row.append(name,op,value,group,remove);row.oninput=change;row.onchange=change;$('scenario-steps').append(row);
  }
  function renderScenario(s){$('scenario-result').textContent=`사용자 가정 · 기본 ${s.base_far_pct??'미정'}% → ${s.result_far_pct??'미정'}%${s.cap_applied?' (가정 상한 적용)':''} · 법정 기준 변경 없음`;}
  function setUse(value){
    const select=$('legal-use');select.querySelectorAll('[data-legacy-use]').forEach(n=>n.remove());
    if(value&&![...select.options].some(o=>o.value===value)){const option=new Option('기존 저장 용도 · '+value,value);option.dataset.legacyUse='true';select.append(option);}
    select.value=value||'';useHint();
  }
  function useHint(){const value=$('legal-use').value;const help=$('building-use-help');if(help)help.textContent=value&&!value.startsWith('공동주택')?'선택한 용도를 법규 검토 조건으로 저장합니다. 현재 자동 배치는 공동주택용입니다.':'건축법 시행령 별표 1의 용도 구분입니다. 세부 용도·입지 허용 여부는 법규 검토에서 확인합니다.';}
  $('legal-use').addEventListener('change',useHint);
  async function load(p){
    setUse(p?.regulations?.context?.planned_use);
    if(window.siteRegulations.unsaved){invalidate();return;}
    const token=++epoch;if(!p){syncControls();return;}
    const rows=await api(`/api/projects/${p.id}/rules/drafts`);if(token!==epoch||project?.id!==p.id)return;
    drafts=rows;$('legal-history').replaceChildren(new Option('저장한 초안 선택',''));
    for(const r of rows)$('legal-history').append(new Option(`v${r.version} · 적합성 미정 · ${r.created_at.slice(0,10)}`,r.id));
    const active=rows.find(r=>r.id===p.regulations?.draft_id);
    if(active){
      for(const [id,value] of Object.entries({'legal-date':active.context.reference_date,'legal-route':active.context.approval_route}))$(id).value=value||'';
      if(active.business_scope?.policy_version!==p.business_scope?.policy_version)$('legal-route').value='';
      choices=new Map(active.sources.map(s=>[key(s),{...s,parcel_ids:[...new Set((s.parcel_evidence||[]).map(e=>e.pnu))]}]));renderChoices();$('scenario-steps').replaceChildren();
      $('scenario-base').value=active.scenario_input?.base_far_pct??'';$('scenario-cap').value=active.scenario_input?.assumed_cap_pct??'';
      for(const step of active.scenario_input?.steps||[])addStep(step);render(active,true);$('legal-history').value=active.id;
      if(!p.regulations.is_current){$('legal-state').textContent='대지 변경 · 과거 초안';note('대지 입력이 달라진 과거 초안입니다. 현재 대지에 적용할 수 없습니다.',true);}
    }syncControls();
  }
  async function search(page=1){
    if(editorLocked())return;
    query=$('legal-query').value.trim();provider=$('legal-provider').value;if(query.length<2){note('검색어를 2자 이상 입력하세요.',true);return;}
    const token=++epoch;window.siteRegulations.busy=true;lockEditor();$('legal-results').replaceChildren();$('legal-pages').replaceChildren();note('공식 목록을 조회하고 있습니다.');
    try{
      const regions=new Set([...(project?.site.selected_parcel_ids||[])].map(p=>p.slice(0,5)));const region=provider==='EUM'&&regions.size===1?'&region='+[...regions][0]:'';
      const result=await api(`/api/legal/search?provider=${provider}&q=${encodeURIComponent(query)}&page=${page}${region}`);if(token!==epoch)return;searchPage=page;
      for(const item of result.items){const b=line('button',item.title);b.type='button';b.className='candidate';b.append(line('small',`${item.issued_on||'날짜 미확인'} · ${item.issuer||item.provider} · 근거 후보 추가`));b.onclick=()=>{if(editorLocked())return;if(choices.size>=20&&!choices.has(key(item))){note('한 초안에 근거 후보를 최대 20개 선택하세요.',true);return;}choices.set(key(item),item);change();renderChoices();};$('legal-results').append(b);}
      const prev=line('button','이전'),next=line('button','다음');prev.disabled=page<=1;next.disabled=!result.has_more;prev.onclick=()=>search(page-1);next.onclick=()=>search(page+1);$('legal-pages').append(prev,line('span',`${page} 페이지`),next);
      note(`${result.items.length}건 조회. ${result.coverage}`);
    }catch(e){if(token===epoch)note(e.message,true);}finally{window.siteRegulations.busy=false;lockEditor();}
  }
  async function run(save=false){
    if(editorLocked()||!project||dirty)return;
    const token=++epoch,id=project.id;window.siteRegulations.busy=true;lockEditor();note('공식 원문을 수집하고 누락·시점·초안 규칙표를 확인하고 있습니다.');
    try{
      const input={expected_revision:project.revision,context:context(),sources:[...choices.values()].map(s=>({provider:s.provider,record_id:s.record_id,parcel_ids:s.parcel_ids||[]})),scenario:scenario(),change_reason:$('legal-reason').value.trim()};
      const result=await api(`/api/projects/${id}/rules/${save?'drafts':'preview'}`,{method:'POST',body:JSON.stringify(input)});if(token!==epoch||project?.id!==id)return;
      if(save){project=result.project;await window.siteRealRules?.load(project);window.siteRegulations.unsaved=false;$('save-state').textContent=`저장 완료 · v${project.revision} · 규칙표 초안`;await load(project);window.siteIntegration?.invalidate();window.siteExport?.invalidate();await window.siteIntegration?.load(project);await window.siteExport?.load(project);}else render(result);
    }catch(e){if(token===epoch)note(e.message,true);}finally{window.siteRegulations.busy=false;lockEditor();}
  }
  window.siteRegulations={busy:false,unsaved:false,reset,invalidate,load,syncControls,addParcelSources,pruneParcelSources};
  $('legal-search').onclick=()=>search();$('legal-preview').onclick=()=>run();$('legal-save').onclick=()=>run(true);
  for(const id of ['legal-date','legal-route','legal-reason','scenario-base','scenario-cap'])$(id).oninput=change;
  $('scenario-add').onclick=()=>{if(document.querySelectorAll('.scenario-step').length>=20)return;addStep();change();};
  $('scenario-calculate').onclick=async()=>{const token=epoch;try{const input=scenario();if(!input){$('scenario-result').textContent='가정 기본값 또는 조건을 입력하세요.';return;}const result=await api('/api/legal/scenario',{method:'POST',body:JSON.stringify(input)});if(token===epoch)renderScenario(result);}catch(e){if(token===epoch)$('scenario-result').textContent=e.message;}};
  $('legal-history').onchange=()=>{const row=drafts.find(d=>d.id===$('legal-history').value);if(row)render(row,true);};
  for(const b of document.querySelectorAll('[data-law]'))b.onclick=()=>{const [p,q]=b.dataset.law.split('|');$('legal-provider').value=p;$('legal-query').value=q;search();};
  reset();syncControls();
})();
