'use strict';
(() => {
  let rows=new Map(), active=0, scope=null;
  const node=(tag,text,cls='')=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
  const alive=row=>rows.get(row.pnu)===row&&!row.controller.signal.aborted;
  function sourceRole(s){if(s.planning_role)return s.planning_role;const t=s.title||'';let role;
    if(s.provider==='EUM_ZONE')role='EUM_ACTION';else if(s.provider==='ORDIN')role='LOCAL_ORDINANCE';else if(s.provider==='LAW')role='NATIONAL_FRAMEWORK';
    else if(/조례$/.test(t)||/규칙$/.test(t)&&(!/시행규칙$/.test(t)||t.includes('조례')))role='LOCAL_ORDINANCE';
    else if(/법$|법률$|시행령$|시행규칙$/.test(t))role='NATIONAL_FRAMEWORK';
    else if(/지구\s*단위\s*계획|지구계획|상세계획구역/.test(t))role='DISTRICT_PLAN';
    else if(/보호|보전|구역|농지|산지|문화유산|토지거래/.test(t))role='SITE_RESTRICTION';else role='SUPPLEMENTARY';
    const keys=['DISTRICT_PLAN','LOCAL_ORDINANCE','NATIONAL_FRAMEWORK','EUM_ACTION','SITE_RESTRICTION','SUPPLEMENTARY'],labels=['1. 지구단위계획·지침·결정 및 변경','2. 관할 조례·규칙','3. 상위 법령·시행령·시행규칙','행위제한 부속자료 · 연결 조문','입지·개별 제한','기타 후보 · 적용성 선별'];if(s.planning_review_policy==='district-first-evidence-1'&&keys.includes(s.planning_review_role))role=s.planning_review_role;return{role,order:keys.indexOf(role),label:labels[keys.indexOf(role)]};}
  function reset(){for(const row of rows.values())row.controller.abort();rows.clear();scope=null;render();}
  function updateSelection(ids=[...selected]){
    const nextScope=project?.id||'UNSAVED';
    if(scope!==nextScope){reset();scope=nextScope;}
    const wanted=new Set(ids);
    for(const [pnu,row] of rows)if(!wanted.has(pnu)){row.controller.abort();rows.delete(pnu);}
    for(const pnu of wanted)if(!rows.has(pnu))rows.set(pnu,{pnu,controller:new AbortController(),state:'QUEUED'});
    window.siteRegulations?.pruneParcelSources(ids);
    render();pump();
  }
  function pump(){
    if(connectionLost)return;
    if(status?.parcel_legal_flow_version!=='parcel-eum-1'){
      for(const row of rows.values())if(row.state==='QUEUED')row.state='UPDATE_REQUIRED';
      render();return;
    }
    for(const row of rows.values()){
      if(active>=2)break;
      if(row.state!=='QUEUED')continue;
      active++;row.state='SHEET_LOADING';render();
      run(row).finally(()=>{active--;pump();});
    }
  }
  async function run(row){
    try{
      row.sheet=await api(`/api/legal/parcels/${row.pnu}`,{signal:row.controller.signal});
      if(!alive(row))return;
      if(row.sheet.pnu!==row.pnu)throw new Error('선택 필지와 다른 갑지 응답은 사용하지 않습니다.');
      row.state='NOTICES_LOADING';render();
      try{row.notices=await api(`/api/legal/parcels/${row.pnu}/materials?kind=notices`,{signal:row.controller.signal});}
      catch(e){if(e.name==='AbortError')throw e;row.noticeError=e.message;}
      if(!alive(row))return;
      if(row.notices&&row.notices.pnu!==row.pnu){row.notices=null;row.noticeError='선택 필지와 다른 고시 응답은 사용하지 않습니다.';}
      row.state='REGULATIONS_LOADING';render();
      try{row.regulations=await api(`/api/legal/parcels/${row.pnu}/materials?kind=regulations`,{signal:row.controller.signal});}
      catch(e){if(e.name==='AbortError')throw e;row.regulationError=e.message;}
      if(!alive(row))return;
      if(row.regulations&&row.regulations.pnu!==row.pnu){row.regulations=null;row.regulationError='선택 필지와 다른 규제법령 응답은 사용하지 않습니다.';}
      row.state=row.sheet.status==='SHEET_PARTIAL'||row.regulationError||row.noticeError||row.regulations?.status==='PARTIAL'||row.notices?.status==='PARTIAL'?'PARTIAL':'DONE';render();
    }catch(e){if(!alive(row)||e.name==='AbortError')return;row.state='FAILED';row.error=e.message;render();}
  }
  function retry(row){if(editorLocked())return;row.controller.abort();rows.set(row.pnu,{pnu:row.pnu,controller:new AbortController(),state:'QUEUED'});render();pump();}
  function sourceCard(source){
    const detail=document.createElement('details'),head=document.createElement('summary');head.textContent=source.title;detail.append(head);
    const a=node('a','공식 자료 열기');a.href=source.reference;a.target='_blank';a.rel='noopener noreferrer';
    const states={EUM_PROVISIONS_COLLECTED:'행위제한 조문 조회',BODY_COLLECTED:'본문 조회',PARTIAL_BODY:'본문 수신·완전성 미검수',BODY_WITH_ATTACHMENT_LIST:'고시 본문·첨부 목록 조회',LIST_ONLY:'목록만 조회',LISTED_NOT_FETCHED:'목록 확인·본문 대기',FETCH_FAILED:'조회 실패'};
    detail.append(node('p',`${source.planning_role?.label||'근거 후보'} · ${states[source.collection_status]||'수집 상태 확인 필요'} · 필지 적용 미검증`),a);
    detail.append(node('p',`고시·공포일 ${source.issued_on||'미확인'} / 시행일 ${source.effective_on||'미확인'} · 최신 변경·기준일 적용은 별도 확인`,'hint'));
    if(source.error_message)detail.append(node('p',source.error_message,'error'));
    if(source.collection_transport==='KOREAN_LAW_MCP'){
      detail.append(node('p','korean-law-mcp 원문 연결 · 전체 본문·별표·기준일 적용성 검수 전','hint'));
      detail.append(node('p',source.requested_articles?.length?`토지이음 연결 조문: ${source.requested_articles.join(', ')} · 추가 조회 필요 ${source.omitted_article_count||0}개`:'목차·개요 조회 · 개별 조문 본문을 확보한 것으로 보지 않습니다.','hint'));
      if(source.view_text){const full=document.createElement('details');full.append(node('summary','MCP 수신 조문 보기 · 일시 열람'),node('pre',source.view_text));detail.append(full);}
    }
    if(source.attachments?.length)detail.append(node('p','첨부 목록 · 내용 미검토: '+source.attachments.join(' / '),'hint'));
    if(source.law_sections_coverage?.unattributed_blocks)detail.append(node('p',`법령명·조문 연결을 확정하지 못한 ${source.law_sections_coverage.unattributed_blocks}개 문단은 분류하지 않았습니다. 공식 자료에서 확인하세요.`,'hint'));
    if(source.law_sections?.length){const sections=document.createElement('details');sections.className='parcel-action-provisions';sections.append(node('summary','행위제한 관련 조문 · 조례 → 상위법 · 건폐율·용적률 우선'));
      const names={LOCAL_ORDINANCE:'조례',LOCAL_RULE:'자치 규칙',ACT:'법률',PRESIDENTIAL_DECREE:'시행령',MINISTERIAL_RULE:'시행규칙',UNCLASSIFIED:'법형식 확인 필요'};
      for(const s of source.law_sections){const clause=document.createElement('details');clause.className='parcel-law-clause';clause.append(node('summary',`${names[s.authority_kind]} · ${s.law_title} · ${s.article_title}${s.topics.includes('coverage_pct')?' · 건폐율':''}${s.topics.includes('far_pct')?' · 용적률':''}`),node('p','토지이음 제공 조문 · 기준일·관할 조례·특례·적용성은 별도 대조 · 계산 미적용','hint'));
        if(s.view_text)clause.append(node('pre',s.view_text));if(s.truncated)clause.append(node('p','표시 분량 또는 계획 주제 밖의 본문은 생략했습니다. 공식 자료에서 전체 문단·예외·별표를 확인하세요.','hint'));sections.append(clause);}
      detail.append(sections);
    }else if(source.article_titles?.length)detail.append(node('p','연결된 법령: '+source.article_titles.join(' / '),'hint'));
    if(source.candidates?.length){const ex=document.createElement('details');ex.append(node('summary','미검증 수치 발췌 · 계산 미적용'),node('pre',source.candidates.map(c=>`${c.location} · ${c.excerpt}`).join('\n')));detail.append(ex);}
    const use=node('button','규칙표 근거 후보로 추가','secondary');use.type='button';use.disabled=editorLocked();use.onclick=()=>window.siteRegulations?.addParcelSources([source]);detail.append(use);return detail;
  }
  function orderedEvidence(box,row){
    const all=[...(row.notices?.groups||[]),...(row.regulations?.groups||[])].flatMap(g=>g.sources),unique=[...new Map(all.map(s=>[`${s.provider}:${s.record_id}`,s])).values()];
    const info=row.notices?.evidence_hierarchy||row.regulations?.evidence_hierarchy,part=document.createElement('section');part.className='parcel-planning-hierarchy';
    part.append(node('h5','건축계획 근거 검토 순서'),node('p','지구단위계획·지침 → 관할 조례 → 국토계획·건축·주택·주차 법령. 이는 먼저 확인할 순서이며 법적 우열을 뒤집지 않습니다.'),node('p',`조회된 ${unique.length}건은 검토 후보입니다. 모두 계산에 적용하지 않으며 적용 규칙은 별도 확정합니다.`,'hint'));
    const d=info?.district_plan;
    if(d){const labels={DESIGNATED_ON_CURRENT_SHEET:'갑지에서 지구단위계획구역 지정 확인 · 적용 도서 추적이 먼저입니다.',OTHER_PLAN_DESIGNATION_REVIEW:'공공주택·택지·도시개발 등 사업지구 관련 기재 확인 · 지정·해제 상태, 지구계획·실시계획과 지구단위계획 포함·의제 여부를 먼저 확인합니다.',NOT_IDENTIFIED_ON_CURRENT_SHEET:'현재 갑지에서 지구단위계획 지정이 확인되지 않았습니다. 행위제한을 기본 검토자료로 첨부합니다. 계획 없음 확정은 아닙니다.',UNKNOWN:'지구단위계획 지정 여부 미정 · 조회 불완전/명칭·해제·수립 여부 추가 확인 필요'};
      part.append(node('p',labels[d.presence],'district-plan-state'));if(['DESIGNATED_ON_CURRENT_SHEET','OTHER_PLAN_DESIGNATION_REVIEW'].includes(d.presence)||d.plan_candidate_ids.length)part.append(node('p','먼저 확보: '+d.required_documents.join(' / '),'hint'));
      const plans=unique.filter(s=>s.planning_role?.role==='DISTRICT_PLAN');part.append(node('p',plans.length?`지구단위계획·지구계획 후보 ${plans.length}건 · 제목/목록 후보이며 해당 획지·최신 변경·첨부 적용성은 미확정`:['DESIGNATED_ON_CURRENT_SHEET','OTHER_PLAN_DESIGNATION_REVIEW'].includes(d.presence)?'지구단위계획·사업지구계획 도서 연결 미완료 · 검색 0건/조회 실패를 계획 없음으로 처리하지 않습니다.':'지정이 확인되지 않은 필지는 행위제한을 기본 검토자료로 사용하고, 별도 계획·특례가 확인되면 그 근거를 추가합니다.','hint'));
    }else part.append(node('p',row.noticeError||row.regulationError?'자료 조회 실패 · 지구단위계획 여부를 판단할 수 없습니다.':'지구단위계획과 행위제한 근거를 추적 중입니다.','hint'));
    for(const error of [row.noticeError,row.regulationError])if(error)part.append(node('p',error,'error'));
    for(const group of [...(row.notices?.groups||[]),...(row.regulations?.groups||[])]){if(group.has_more)part.append(node('p',`${group.designation}: 추가 페이지·변경 이력 미수집`,'hint'));if(group.error_message)part.append(node('p',`${group.designation}: ${group.error_message}`,'error'));}
    for(const bucket of info?.review_order||[]){const sources=unique.filter(s=>s.planning_role?.role===bucket.role);if(!sources.length)continue;const list=document.createElement('details');list.className='parcel-evidence-tier';list.dataset.role=bucket.role;list.open=bucket.role==='DISTRICT_PLAN'||bucket.role==='EUM_ACTION'&&d?.presence==='NOT_IDENTIFIED_ON_CURRENT_SHEET';list.append(node('summary',`${bucket.label} · ${sources.length}건`));for(const s of sources)list.append(sourceCard(s));part.append(list);}
    for(const r of [row.notices,row.regulations])if(r&&(r.unqueried_count||r.uncollected_notice_count))part.append(node('p',`추가 수집 필요: 지정사항 ${r.unqueried_count} / 고시 본문 ${r.uncollected_notice_count}. 누락을 적용 제외로 판단하지 않습니다.`,'error'));
    if(info?.legal_relation_references){const refs=document.createElement('details');refs.append(node('summary','검토 순서와 법적 관계를 확인한 공식 근거'));for(const ref of info.legal_relation_references){const p=document.createElement('p'),a=node('a',ref.title);a.href=ref.url;a.target='_blank';a.rel='noopener noreferrer';p.append(a);refs.append(p);}part.append(refs);}
    box.append(part);
  }
  function materials(box,result,error,label){
    const part=document.createElement('details');part.className='parcel-materials';
    const all=(result?.groups||[]).flatMap(g=>g.sources),unique=new Map(all.map(s=>[`${s.provider}:${s.record_id}`,s]));
    const count=[...unique.values()].filter(s=>!['FETCH_FAILED','LISTED_NOT_FETCHED'].includes(s.collection_status)).length;
    part.append(node('summary',`${label} · ${count}건 수집${unique.size>count?' / 후보 '+unique.size+'건':''}`));
    if(error)part.append(node('p',error,'error'));
    if(result?.mcp_unqueried_law_count)part.append(node('p',`MCP 추가 원문 조회 필요: ${result.mcp_unqueried_law_count}개 법령명 · 한 번에 최대4개 명칭을 대조합니다.`,'hint'));
    if(!result){part.append(node('p',error?'다시 조회해 주세요.':'갑지 조회 후 순서대로 수집합니다.','hint'));box.append(part);return;}
    const labels={EUM_PROVISIONS_COLLECTED:'규제법령 조문 조회됨',BODY_COLLECTED:'고시 본문 조회됨',BODY_WITH_ATTACHMENT_LIST:'고시 본문 조회·첨부 목록 확인',LIST_ONLY:'고시 목록만 확인',LISTED_NOT_FETCHED:'목록 확인·본문 대기',FETCH_FAILED:'본문 조회 실패'};
    for(const group of result.groups){
      const item=document.createElement('div');item.className='parcel-source-group';
      item.append(node('strong',`${group.designation} · ${group.status==='FETCH_FAILED'?'조회 실패':group.sources.length+'건'}`));
      if(group.error_message)item.append(node('p',group.error_message,'error'));
      if(group.has_more)item.append(node('p','추가 페이지가 있습니다. 전체 변경 이력은 미수집입니다.','hint'));
      for(const source of group.sources){
        const detail=document.createElement('details'),head=document.createElement('summary');head.textContent=source.title;detail.append(head);
        const a=node('a','공식 자료 열기');a.href=source.reference;a.target='_blank';a.rel='noopener noreferrer';
        detail.append(node('p',`${labels[source.collection_status]||'수집 상태 미확인'} · 필지 적용 미검증`),a);
        if(source.error_message)detail.append(node('p',source.error_message,'error'));
        if(source.article_titles?.length)detail.append(node('p','연결된 법령: '+source.article_titles.join(' / '),'hint'));
        if(source.candidates?.length){const ex=document.createElement('details');ex.append(node('summary','미검증 수치 발췌'),node('pre',source.candidates.map(c=>`${c.location} · ${c.excerpt}`).join('\n')));detail.append(ex);}
        const use=node('button','규칙표 근거 후보로 추가','secondary');use.type='button';use.disabled=editorLocked();use.onclick=()=>window.siteRegulations?.addParcelSources([source]);detail.append(use);item.append(detail);
      }
      part.append(item);
    }
    if(!result.groups.length)part.append(node('p','수집할 연결 근거가 확인되지 않았습니다. 규제 없음으로 판정하지 않습니다.','hint'));
    if(result.unqueried_count||result.uncollected_notice_count)part.append(node('p',`자동 조회 범위 밖: 지정사항 ${result.unqueried_count}건 / 고시 본문 ${result.uncollected_notice_count}건. 추가 수집 필요`,'error'));
    box.append(part);
  }
  function render(){
    const out=$('parcel-evidence');if(!out)return;
    queueMicrotask(()=>{window.sitePlanning?.syncControls();window.siteReview?.schedule();window.siteWorkspace?.schedule();});
    out.replaceChildren();
    const finished=[...rows.values()].filter(r=>['DONE','PARTIAL','FAILED'].includes(r.state)).length,partial=[...rows.values()].filter(r=>['PARTIAL','FAILED'].includes(r.state)).length;
    $('parcel-evidence-state').textContent=rows.size?(partial?`${rows.size}개 필지 · ${finished}개 조회 처리 · ${partial}개 보완 필요`:`${rows.size}개 필지 · ${finished}개 조회 완료`):'필지를 선택하세요';
    if(!rows.size){out.append(node('p','지도에서 필지를 선택하면 저장 전에도 토지이음 갑지와 관련 공식자료를 조회합니다.','hint'));return;}
    const states={QUEUED:'갑지 조회 대기',UPDATE_REQUIRED:'업데이트 적용 대기 · 앱 실행창을 종료하고 시작.cmd로 다시 시작하세요.',SHEET_LOADING:'토지이음 갑지 조회 중',REGULATIONS_LOADING:'갑지의 지역지구별 규제법령 수집 중',NOTICES_LOADING:'지정사항·시군구 기반 고시 수집 중',DONE:'조회 완료 · 적용성 미검증',PARTIAL:'일부 자료 미수집 · 보완 필요 · 적용성 미검증',FAILED:'갑지 조회 실패'};
    for(const row of rows.values()){
      const box=document.createElement('article');box.className='parcel-evidence-card';box.dataset.pnu=row.pnu;
      box.append(node('h4',row.sheet?.location||row.pnu),node('p',`PNU ${row.pnu} · ${states[row.state]}`,'hint'));
      if(row.error)box.append(node('p',row.error,'error'));
      if(row.sheet){
        const s=row.sheet,a=node('a','토지이음 갑지 열기');a.href=s.reference;a.target='_blank';a.rel='noopener noreferrer';
        box.append(node('p',`${s.land_category||'지목 미확인'} · 열람 면적 ${s.viewed_area_m2}㎡ · ${new Date(s.acquired_at).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})}`),a);
        for(const [group,label] of [['NATIONAL_PLANNING_ACT','국토계획법'],['OTHER_ACTS','다른 법령'],['OTHER_NOTATIONS','기타 기재사항']]){
          const values=s.designations.filter(z=>z.group===group).map(z=>z.name);
          box.append(node('p',`${label}: ${values.join(' / ')||'응답에서 확인되지 않음'}`));
        }
        if(s.status==='SHEET_PARTIAL')box.append(node('p','일부 지정사항의 응답이 비어 있습니다. 전체 조회 완료가 아닙니다.','error'));
        if(status?.evidence_hierarchy_flow_version==='district-first-evidence-1')orderedEvidence(box,row);
        else{box.append(node('p','근거 위계 기능은 서버 정상 재시작 뒤 적용됩니다. 현재 목록은 적용 순서가 아닙니다.','hint'));materials(box,row.notices,row.noticeError,'관련 고시 후보');materials(box,row.regulations,row.regulationError,'지역지구별 규제법령');}
        const sources=(row.regulations?.groups||[]).flatMap(g=>g.sources);
        if(sources.length){const use=node('button','이 필지의 규제법령을 근거 후보로 추가','secondary');use.type='button';use.disabled=editorLocked();use.onclick=()=>window.siteRegulations?.addParcelSources(sources);box.append(use);}
      }
      if(['FAILED','DONE','PARTIAL'].includes(row.state)){const b=node('button','이 필지 다시 조회','secondary');b.type='button';b.disabled=editorLocked();b.onclick=()=>retry(row);box.append(b);}
      out.append(box);
    }
    if(status?.evidence_hierarchy_flow_version==='district-first-evidence-1'){
      const c=planningSources(),p=document.createElement('p');p.id='parcel-evidence-coverage';
      const gaps=c.coverage.filter(x=>x.selected_count===0||x.omitted_roles.length);
      p.textContent=`계획 입력 검토후보 ${c.sources.length}건 · 이는 필지 적용성/전체 근거 확보 판정이 아닙니다.${c.omitted?' 연결 한도 밖 '+c.omitted+'건.':''}${gaps.length?' 필지별 보완: '+gaps.map(x=>`${x.pnu} (선택 ${x.selected_count}/${x.available_count}, 미선택 분류 ${x.omitted_roles.join(', ')||'없음'})`).join(' / '):' 모든 선택 필지에 조회된 후보의 연결 여부를 확인했습니다.'}`;
      out.append(p);
    }
  }
  function syncControls(){document.querySelectorAll('#parcel-evidence button').forEach(b=>b.disabled=editorLocked());}
  function reconnect(){for(const row of rows.values())if(['FAILED','UPDATE_REQUIRED'].includes(row.state))row.state='QUEUED';pump();}
  function planningSources(){
    const merged=new Map();
    for(const row of rows.values())if(row.sheet&&selected.has(row.pnu)){
      for(const group of [...(row.regulations?.groups||[]),...(row.notices?.groups||[])])for(const s of group.sources){
        if(['FETCH_FAILED','LISTED_NOT_FETCHED'].includes(s.collection_status))continue;
        const key=`${s.provider}:${s.record_id}`,old=merged.get(key)||{provider:s.provider,record_id:s.record_id,parcel_ids:[],role:s.planning_role?.role||'SUPPLEMENTARY',order:s.planning_role?.order??9};
        if(!old.parcel_ids.includes(row.pnu))old.parcel_ids.push(row.pnu);merged.set(key,old);
      }
    }
    const sorted=[...merged.values()].sort((a,b)=>a.order-b.order||a.record_id.localeCompare(b.record_id)),chosen=[];
    const take=s=>{if(s&&!chosen.includes(s)&&chosen.length<20)chosen.push(s);};
    for(const pnu of [...selected].sort()){take(sorted.find(s=>s.parcel_ids.includes(pnu)));take(sorted.find(s=>s.role==='EUM_ACTION'&&s.parcel_ids.includes(pnu)));}
    for(const role of [...new Set(sorted.map(s=>s.role))])take(sorted.find(s=>s.role===role));
    for(const s of sorted)take(s);chosen.sort((a,b)=>a.order-b.order||a.record_id.localeCompare(b.record_id));
    const coverage=[...selected].sort().map(pnu=>{const available=sorted.filter(s=>s.parcel_ids.includes(pnu)),picked=chosen.filter(s=>s.parcel_ids.includes(pnu)),roles=[...new Set(available.map(s=>s.role))];return{pnu,available_count:available.length,selected_count:picked.length,omitted_roles:roles.filter(r=>!picked.some(s=>s.role===r))};});
    return {sources:chosen.map(({role,order,...s})=>s),omitted:Math.max(0,merged.size-chosen.length),parcels:rows.size,coverage};
  }
  // Return only the transient sheet and source bibliography needed by the review summary.
  function reviewSnapshot(){return [...rows.values()].filter(r=>selected.has(r.pnu)).map(r=>({pnu:r.pnu,state:r.state,
    incomplete:Boolean(r.noticeError||r.regulationError||r.notices?.unqueried_count||r.notices?.uncollected_notice_count||r.regulations?.unqueried_count||r.regulations?.uncollected_notice_count||[...(r.notices?.groups||[]),...(r.regulations?.groups||[])].some(g=>g.has_more||g.error_message)),
    sheet:r.sheet?{location:r.sheet.location,status:r.sheet.status,reference:r.sheet.reference,designations:r.sheet.designations.map(d=>({name:d.name,group:d.group}))}:null,
    sources:[...(r.notices?.groups||[]),...(r.regulations?.groups||[])].flatMap(g=>g.sources).map(s=>({provider:s.provider,record_id:s.record_id,title:s.title,reference:s.reference,issued_on:s.issued_on,effective_on:s.effective_on,collection_status:s.collection_status}))}));}
  window.siteParcelLaws={reset,updateSelection,syncControls,reconnect,planningSources,sourceRole,reviewSnapshot};
  updateSelection();
})();
