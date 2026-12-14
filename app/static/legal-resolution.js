'use strict';
(() => {
  const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  let host,body,dateInput,note,retry,controller,progressBox,progressLabel,progressBar,progressNumber,key='',data=null,error='',loading=false;
  let dateProject='',explicitDate=false,progress=null,manualRefreshRequired=false,manualRefreshProject='';
  function todayKst(){const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());return ['year','month','day'].map(k=>parts.find(p=>p.type===k).value).join('-');}
  function syncDate(){if(dateProject!==(project?.id||'')){dateProject=project?.id||'';explicitDate=false;}if(!explicitDate)dateInput.value=todayKst();}
  function effectiveDate(){return explicitDate?dateInput.value:todayKst();}
  const labels={COVERAGE:'건폐율',FAR:'용적률',BOUNDARY_SETBACK:'대지 안의 공지·건축선',HEIGHT:'최고높이·최고층수',DAYLIGHT_BOUNDARY:'채광창 대지경계 이격',NORTH_SUNLIGHT:'정북 일조 이격',BUILDING_SEPARATION:'인동거리'};
  const reasons={SITE_PLAN_PARCEL_DATE_AND_AMENDMENTS_REQUIRED:'해당 필지의 계획·변경 고시를 우선 대조해야 합니다.',PLAN_NOT_IDENTIFIED_IS_NOT_ABSENCE_PROOF:'갑지에서 계획 지정을 찾지 못했습니다. 계획이 없다는 확정은 아닙니다.',OTHER_DESIGNATIONS_REQUIRE_APPLICABILITY_REVIEW:'함께 지정된 시설·구역의 제한을 대조해야 합니다.',ZONE_SPATIAL_ALLOCATION_REQUIRED:'필지에 걸친 용도지역의 범위·면적을 구분해야 합니다.',CLAUSE_EXCEPTIONS_REQUIRE_FACTS:'단서·예외의 적용 조건을 확인해야 합니다.',BOUNDARY_CLASSIFICATION_REQUIRED:'도로·인접대지 등 경계별 구분이 필요합니다.',HEIGHT_DATUM_AND_PARTS_REQUIRED:'높이 기준면과 건축물 각 부분의 높이가 필요합니다.',NO_VERIFIED_SITE_MAXIMUM_HEIGHT:'확인된 해당 대지의 최고높이가 아직 없습니다. 무제한으로 계산하지 않습니다.',LOCAL_ORDINANCE_ANNEX_REQUIRED:'대지 안의 공지는 관할 조례 별표를 대조해야 합니다.',PLANNED_USE_REQUIRED:'건축물 용도를 선택해 주세요.',REFERENCE_DATE_REQUIRED:'검토 기준일이 필요합니다.',OFFICIAL_PROVISION_NOT_COLLECTED:'공식 조문을 아직 확보하지 못했습니다.',ORIGINAL_NOT_VERIFIED:'토지이음 제공 조문이며 법령 원문 대조가 남아 있습니다.',CONFLICTING_SOURCE_VALUES_NO_AUTOMATIC_MINIMUM:'서로 다른 기준이 있어 작은 값으로 임의 선택하지 않았습니다.'};
  function identity(){return project?JSON.stringify([project.id,project.revision,[...selected].sort(),project.regulations?.context,effectiveDate(),window.siteDesktopAccounts?.identity()||'']):'';}
  let handoffStatus, handoffButton, handoffKey='';
  async function exportLayout(){
    if(!project || dirty || !selected.size)return;
    const requestKey=identity();
    handoffKey=requestKey;
    handoffButton.disabled=true;
    try{
      const current=window.siteLegalResolution.snapshot();
      const payload={expected_revision:project.revision,reference_date:effectiveDate(),
        lookup_parcels:current?(current.parcels||[]).map(p=>({pnu:p.pnu,found:Object.keys(labels).filter(kind=>p.fields?.[kind]?.candidates?.length)})):null,
        failed_parcels:current?.failures?.length||0};
      const packet=await api(`/api/projects/${encodeURIComponent(project.id)}/layout-handoff`,{method:'POST',body:JSON.stringify(payload)});
      if(requestKey!==identity()||dirty)return;
      handoffStatus.textContent=[packet.name+' 대지를 보냈습니다. 독립 동배치에서 ‘규모검토 대지 불러오기’를 누르세요.',...packet.issues].join(' ');
    }catch(e){if(requestKey===identity())handoffStatus.textContent=e.message;}
    finally{handoffButton.disabled=dirty||!project||!selected.size;}
  }
  function link(source,label){const a=el('a',label||source.title||source.reference);try{const u=new URL(source.reference||source.url);if(!['https:','http:'].includes(u.protocol))return el('span',a.textContent);a.href=u.href;}catch{return el('span',a.textContent);}a.target='_blank';a.rel='noopener noreferrer';return a;}
  function heightDocumentLink(source,page){
    const a=link(source,[source.notice_number,source.title,page&&'PDF '+page+'쪽'].filter(Boolean).join(' · ')||'고시·지침 원문');
    if(page&&a.href&&/\.pdf$/i.test(new URL(a.href).pathname))a.hash='page='+page;
    return a;
  }
  function formula(c){
    if(c.value!=null)return `${c.value}${c.unit==='percent'?'%':c.unit==='storeys'?'층':c.unit==='m'?'m':''}`;
    const p=c.policy;if(!p)return '조문 연결';
    if(p.format==='NORTH_SUNLIGHT_BASE_1')return p.height_bands.map(b=>b.max_height_m!=null?`높이 ${b.max_height_m}m 이하: ${b.min_distance_m}m 이상`:`높이 ${b.min_height_m}m 초과: H×${b.height_ratio} 이상`).join(' / ');
    if(p.format==='DAYLIGHT_BOUNDARY_BASE_1')return `창의 직각방향 거리 ≥ H×${p.minimum_distance_per_height}`;
    if(p.format==='FACING_DAYLIGHT_BASE_1')return `채광벽 직각방향 거리 ≥ H×${p.height_ratio}`;
    return p.scope||'조건별 거리 산식';
  }
  const tiers={FACILITY_COVERAGE:'건축시설계획 건폐율',MAINTENANCE_PLAN:'정비계획 용적률',CONDITIONAL_LEGAL_UPPER:'조건부 법적상한 용적률',FACILITY_HEIGHT:'건축시설계획 최고높이',FACILITY_STOREYS:'건축시설계획 최고층수',DISTRICT_COVERAGE:'지구단위계획 건폐율',BASE:'기준용적률',ALLOWED:'허용용적률',UPPER:'상한용적률',DISTRICT_STOREYS:'지구단위계획 층수',BUILDING_LINE:'건축선 이격'};
  function renderPlan(plans,trace){
    const docs=new Map(),seen=new Set();
    for(const c of trace.numeric_candidates||[]){
      const signature=JSON.stringify([c.document_sha256,c.page,c.scope,c.tier,c.plan_block,c.value,c.source?.record_id]);
      if(seen.has(signature)||c.tier==='PROSE_VALUE')continue;
      seen.add(signature);
      const origin=c.source||{}, key=origin.record_id||'';
      if(!docs.has(key)){const block=el('details');block.open=docs.size===0;
        block.append(el('summary',origin.notice_number||origin.title||'계획 조서'));plans.append(block);docs.set(key,block);}
      const unit={percent:'%',storeys:'층',m:'m','%':'%'}[c.unit]||'';
      const label=c.plan_block ? c.plan_block+' 블록 최고높이' : tiers[c.tier]||c.label||'계획 기준';
      docs.get(key).append(el('p', label+' '+c.value+unit+' · '+c.page+'쪽'));
    }
    const sources=el('details');sources.append(el('summary','고시 원문과 변경 이력'));
    for(const source of trace.sources||[]){const line=el('p');line.append(link(source,[source.issued_on,source.title].filter(Boolean).join(' · ')));sources.append(line);}
    for(const ref of trace.issuer_references||[]){const line=el('p');line.append(link(ref,ref.title));sources.append(line);}
    if(trace.missing_cited_notice_numbers?.length)sources.append(el('p','토지이음에서 원문 추가 확인이 필요한 인용 고시 '+trace.missing_cited_notice_numbers.join(', ')));
    plans.append(sources);
  }
  function renderHeightReview(parent,review){
    if(!review)return;
    const panel=el('details');panel.className='height-review';panel.open=true;
    panel.append(el('summary','높이 제한 경로별 확인'),el('p',review.summary));
    const states={DESIGNATION_FOUND_REVIEW_REQUIRED:'구역 기재 · 적용 기준 확인 필요',NOT_LISTED_ON_SHEET:'갑지에 미기재 · 부존재 확정 아님',SHEET_INCOMPLETE:'갑지 수집 미완료',REVIEW_REQUIRED:'별도 고시·조건 확인 필요',CONSULTATION_SCOPE_REVIEW_REQUIRED:'협의·승인 대상 범위 확인 필요',SOURCE_FETCH_INCOMPLETE:'원문 조회 미완료',SOURCE_CONDITION_FOUND_SCOPE_UNVERIFIED:'계획 수치 확인 · 획지 적용 미확정'};
    for(const route of review.routes||[]){
      const item=el('details');item.open=!!route.designations?.length;
      item.append(el('summary',route.label+' — '+(states[route.status]||'확인 필요')));
      if(route.designations?.length)item.append(el('p',route.designations.map(z=>z.name).join(' · ')));
      item.append(el('p',route.next_evidence));
      for(const framework of route.framework_references||[]){
        const collected=(route.collected_sources||[]).find(s=>s.title===framework.title&&s.article===framework.clause),source=collected||framework;
        const line=el('p');line.append(link(source,[source.title,source.article||source.clause].filter(Boolean).join(' ')));
        line.append(el('span',collected?(collected.reference_date_verified?' · 조문 조회됨, 완전성·필지 적용 별도 확인':' · 조문 조회됨, 기준일·완전성·필지 적용 별도 확인'):' · 검토 법령 링크, 이번 조회 원문 미확보'));item.append(line);
      }
      for(const error of route.collection_errors||[])item.append(el('p',error.message||'자료 조회 보완 필요'));
      panel.append(item);
    }
    if(review.unclassified_designations?.length){const other=el('details');other.append(el('summary','높이 경로로 분류되지 않은 지정사항'),el('p',review.unclassified_designations.map(z=>z.name).join(' · ')),el('p','별도 높이 조건 유무를 확인한 것은 아닙니다.'));panel.append(other);}
    panel.append(el('p',review.absence_requirement),el('p',review.automation_limit));
    parent.append(panel);
  }
  function renderHeightResearch(parent,research){
    if(!research)return;
    const subscription=research.provider==='CHATGPT_CODEX',name=subscription?'ChatGPT 구독 검색':'GPT 검색';
    const messages={
      DISABLED:'GPT 공식자료 검색 꺼짐 · AI시작.cmd에서 연결할 수 있습니다.',
      DATE_REQUIRED:'GPT 검색에 사용할 기준일을 확인하세요.',
      IDENTITY_REQUIRED:'토지이음에서 지번을 확인한 뒤 GPT 검색을 진행합니다.',
      ACCESS_DENIED:'GPT 검색 인증 실패 · AI시작.cmd에서 키와 모델 권한을 확인하세요.',
      QUOTA_OR_RATE_LIMIT:'GPT 사용 한도 또는 호출 빈도 제한에 도달했습니다.',
      REQUEST_UNSUPPORTED:'GPT 검색 요청이 거절됐습니다. 선택한 모델의 웹 검색 지원과 설정을 확인하세요.',
      SEARCH_FAILED:'GPT 검색 결과를 읽지 못했습니다. 법규 다시 조회로 재시도할 수 있습니다.',
      NO_CITED_LEADS:'GPT가 이 필지의 높이 근거로 제시할 공식 출처를 찾지 못했습니다.'
    };
    if(subscription){
      Object.assign(messages,{
        DISABLED:'ChatGPT 구독 검색이 꺼져 있습니다. ChatGPT 구독 검색을 선택한 실행 방식으로 앱을 시작하세요.',
        DATE_REQUIRED:'ChatGPT 구독 검색에 사용할 기준일을 확인하세요.',
        IDENTITY_REQUIRED:'토지이음에서 지번을 확인한 뒤 ChatGPT 구독 검색을 진행합니다.',
        CLI_MISSING:'이 PC에서 Codex CLI를 찾지 못했습니다. Codex CLI 설치와 실행 경로를 확인한 뒤 법규 다시 조회를 누르세요.',
        CHATGPT_LOGIN_REQUIRED:'ChatGPT 로그인이 필요합니다. 같은 PC의 Codex CLI에서 ChatGPT 계정으로 로그인한 뒤 법규 다시 조회를 누르세요.',
        MODEL_SELECTION_REQUIRED:'계정에서 사용할 모델을 선택해 주세요.',
        QUOTA_OR_RATE_LIMIT:'ChatGPT 구독 사용 한도 또는 호출 빈도 제한에 도달했습니다. 계정의 사용 한도와 재개 시각을 확인한 뒤 법규 다시 조회로 재시도하세요.',
        SEARCH_BUSY:'다른 ChatGPT 구독 검색이 진행 중이어서 이번에는 공식 고시·첨부 조회 결과를 표시합니다.',
        SEARCH_TIMEOUT:'ChatGPT 구독 검색의 대기 시간이 끝났습니다. 법규 다시 조회로 재시도할 수 있습니다.',
        SEARCH_FAILED:'ChatGPT 구독 검색을 완료하지 못했습니다. Codex CLI의 로그인·연결 상태를 확인한 뒤 법규 다시 조회로 재시도하세요.',
        NO_CITED_LEADS:'ChatGPT 구독 검색을 마쳤습니다. 이번 검색 결과에서 이 필지의 최고높이 근거로 확인된 공식 출처는 0건입니다.'
      });
      parent.append(el('p','이 검색은 Codex의 ChatGPT 로그인과 구독 사용량을 사용합니다. OpenAI API 키·API 과금 설정과 별개입니다.'));
    }
    if(!research.leads?.length){
      parent.append(el('p',messages[research.status]||name+' 상태 확인 필요'));
      return;
    }
    const panel=el('details');panel.open=true;
    panel.append(el('summary',(subscription?'ChatGPT 구독으로 찾은 공식 높이 근거 ':'GPT가 찾은 공식 높이 근거 ')+research.leads.length+'건'));
    const units={height_m:['최고높이','m'],max_floors:['최고층수','층'],altitude_m:['해발 기준','m']};
    for(const lead of research.leads){
      const unit=units[lead.kind];
      const number=unit&&lead.value!=null?unit[0]+' '+lead.value+unit[1]:'고시·지침 확인 후보';
      const finding=el('p',[lead.block&&'획지 '+lead.block,number].filter(Boolean).join(' · '));
      const label=[lead.issued_on,lead.notice_number||lead.title,lead.page&&'PDF '+lead.page+'쪽'].filter(Boolean).join(' · ');
      const url=new URL(lead.url);if(lead.page&&/\.pdf$/i.test(url.pathname))url.hash='page='+lead.page;
      finding.append(document.createElement('br'),link({reference:url.href},label),
        document.createElement('br'),el('span',lead.check==='LOCAL_SOURCE_MATCH'?'원문 쪽·획지·수치 대조됨 · 현재 적용성 검토 필요':name+' 후보 · 원문 대조 필요'));
      if(lead.remaining)finding.append(document.createElement('br'),el('span',lead.remaining));
      panel.append(finding);
    }
    parent.append(panel);
  }
  function render(){
    window.siteYield?.sync();
    if(handoffButton){
      handoffButton.disabled=dirty||!project||!selected.size;
      if(handoffKey!==identity()||dirty)handoffStatus.textContent='';
    }
    if(!host)return;syncDate();host.hidden=!project||project.data_class!=='REAL';body.replaceChildren();retry.disabled=loading||dirty||!!window.siteDesktopAccounts?.busy;
    progressBox.hidden=!progress;
    if(progress){progressLabel.textContent=progress.label+(loading?' · 진행 중':'');progressBar.value=progress.percent;progressNumber.textContent=progress.percent+'%';progressBox.dataset.state=error?'failed':loading?'running':progress.failed?'failed':'complete';}
    host.setAttribute('aria-busy',String(loading));
    if(dirty){note.textContent='대지·용도가 변경됐습니다. 저장한 뒤 현재 조건으로 다시 조회합니다.';return;}
    if(loading){note.textContent='진행률은 필지별 조회 단계의 완료 비율입니다. 자료 응답을 기다리는 동안에는 같은 비율을 유지합니다.';return;}
    if(error){note.textContent=error;return;}
    if(!data){note.textContent=manualRefreshRequired?'계정 또는 모델 설정이 변경됐습니다. 법규 다시 조회를 누르면 현재 설정으로 조회합니다.':'대안 보기에서 선택한 필지의 법규를 자동 조회합니다.';return;}
    note.textContent=`검토 기준일 ${data.reference_date}${data.reference_date_origin==='TODAY_DEFAULT'?' · 기준일 미지정으로 오늘 기준 조회':''} · 용도 ${data.planned_use||'미선택'}`;
    if(!data.planned_use){
      const choose=el('button','건축물 용도 선택');choose.type='button';choose.className='secondary';
      choose.onclick=()=>{window.siteWorkspace.show('site');$('legal-use').focus();};
      body.append(choose);
    }
    for(const failed of data.failures||[]){
      const line=el('p',`필지 ${failed.pnu}: ${failed.message} `);
      if(failed.sheet_reference)line.append(link({reference:failed.sheet_reference},'토지이음 갑지 열기'));
      body.append(line);
      if(failed.publication_example)window.siteSourceScenarios?.renderPublication(body,failed.publication_example);
    }
    if(!data.parcels?.length)return;
    for(const parcel of data.parcels||[]){
      const section=el('section');section.append(el('h4',parcel.location||parcel.pnu));
      const sheet=parcel.sheet_area_observation;
      if(sheet?.status==='VIEWED_NOT_SURVEYED'&&sheet.pnu===parcel.pnu&&sheet.returned_pnu===parcel.pnu&&Number(sheet.value_m2)>0){
        const area=el('p');area.className='parcel-sheet-area';
        area.append(el('strong',`토지이음 열람 면적 ${Number(sheet.value_m2).toLocaleString('ko-KR',{maximumFractionDigits:8})}㎡`));
        if(sheet.reference)area.append(' · ',link({reference:sheet.reference},'갑지 원문'));
        section.append(area);
      }
      section.append(el('p',(parcel.zones||[]).map(z=>z.name).join(' · ')||'용도지역 확인 필요'));
      const restrictions=(parcel.other_designations||[]).filter(z=>/정비구역|지구단위|고도|방어|사회복지|도시계획시설|경관지구/.test(z.name));
      if(restrictions.length)section.append(el('p','함께 검토할 지정: '+restrictions.map(z=>z.name).join(' · ')));
      window.siteSourceScenarios?.render(section,data.source_scenarios,parcel,{project_id:project.id,input_revision:project.revision,reference_date:data.reference_date,planned_use:data.planned_use});
      if(parcel.collection_errors?.length){
        const errors=el('details');errors.append(el('summary','일부 법령 원문 조회 보완 필요'));
        for(const err of parcel.collection_errors){errors.append(el('p',[err.title,err.article,err.message||'조회 범위 밖의 자료가 있습니다.'].filter(Boolean).join(' · ')));}
        section.append(errors);
      }
      const trace=parcel.plan_trace;
      if(trace){
        const plans=el('details');plans.open=true;plans.append(el('summary','1. 해당 부지의 계획·변경 고시'));
        renderPlan(plans,trace);
        for(const version of (data.source_scenarios ? [] : parcel.plan_height_scenarios||[])){
          const budget=version.budget,counts=budget.rows.map(r=>r.body_storeys);
          if(!counts.length)continue;
          const floors=[...new Set(counts)].sort((a,b)=>a-b).join('~');
          const panel=el('details');panel.append(el('summary',version.notice+' '+version.page+'쪽 · 층수 산정 예시'));
          panel.append(el('p',budget.height_limit_m+'m와 '+budget.storeys_limit+'층 조건을 함께 적용했습니다. 기준층 2.85m, 하부 1~2개 층과 옥탑 3~4m를 반영하면 본체 '+floors+'층입니다. 적용 획지와 높이 기준면 확인 전의 예시입니다.'));plans.append(panel);
        }
        if((trace.blockers||[]).length)plans.append(el('p','변경 이력·획지·첨부 도면의 대조가 남아 있습니다. 계획의 서로 다른 수치를 일반 상한으로 합치지 않습니다.'));
        const gazette=parcel.site_plan_height_reference?.source;
        if(gazette)plans.append(link(gazette,[gazette.issued_on,gazette.title,'건축시설계획 원문'].filter(Boolean).join(' · ')));
        if(!(trace.sources||[]).length&&!gazette)plans.append(el('p','일치하는 계획 원문을 아직 확보하지 못했습니다. 검색 결과 없음은 계획 없음이 아닙니다.'));
        section.append(plans);
      }
      const table=el('table'),head=el('tr');['검토 항목','계획·조례·법령에서 확인한 기준','적용 판단'].forEach(t=>head.append(el('th',t)));table.append(head);
      for(const [kind,title] of Object.entries(labels)){
        const field=parcel.fields?.[kind],row=el('tr'),value=el('td'),decision=el('td');
        const candidates=(field?.candidates||[]).filter(c=>c.status!=='PLAN_SOURCE_CONDITION_IDENTIFIED'),unique=new Map();for(const c of candidates)unique.set(c.policy?.format==='BOUNDARY_ANNEX_ROWS_1'?JSON.stringify([c.source,c.policy.rows]):formula(c),c);
        const planValues=kind==='HEIGHT'?[]:(field?.candidates||[]).filter(c=>c.status==='PLAN_SOURCE_CONDITION_IDENTIFIED');
        const capReview=parcel.height_review;
        const caps=capReview?.direct_cap_parcel_matches||[];
        for(const c of planValues){
          value.append(el('p',`계획 문서 기재: ${formula(c)} · 적용 획지 미확정`),link(c.source,c.clause||'계획 원문'));
        }
        if(!unique.size&&!planValues.length&&(kind!=='HEIGHT'||!caps.length)){
          const linkedAnnex=parcel.boundary_annexes?.some(a=>a.reference);
          const missing=kind==='HEIGHT'?(parcel.height_review?.summary||(trace?.sources?.length?'계획 원문 연결 · 이 필지의 최고높이 특정 필요':'해당 필지의 높이 계획 원문 미확보')):kind==='BOUNDARY_SETBACK'?(linkedAnnex?'해당 조례 버전의 공지 별표 확보 · 용도·경계별 행 확인':'공지 별표의 용도·경계별 기준 미연결'):field?.source_links?.length?'조문 확보 · 적용 수치 미확정':'원문 연결 필요';
          value.append(el('span',missing));
        }
        for(const [text,c] of unique){
          if(c.policy?.format==='BOUNDARY_ANNEX_ROWS_1'){
            for(const r of c.policy.rows||[])value.append(el('p',`${r.use} · ${r.boundary_scope==='BUILDING_LINE'?'건축선':'인접대지경계선'}에서 ${r.distance_m}m 이상`));
            value.append(el('p','별표 열람값 · 지구계획·특례·적용 버전 확인 필요'));
          }else value.append(el('p',text));
          value.append(link(c.source,c.clause||c.source?.title||'근거 보기'));
        }
        if(kind==='BOUNDARY_SETBACK')for(const annex of parcel.boundary_annexes||[]){
          if(annex.reference)value.append(link({reference:annex.viewer_reference||annex.reference},'해당 조례 별표 원문'));
          else if(annex.source?.reference)value.append(link(annex.source,'조례 본문에서 별표/서식 확인'));
          for(const err of annex.collection_errors||[])value.append(el('p',err.message||'별표 조회 보완 필요'));
        }
        if(kind==='HEIGHT'){
          for(const cap of caps){
            const limit=cap.kind==='height_m'?'최고높이 '+cap.value+'m':'최고층수 '+cap.value+'층';
            const caption=[cap.source.issued_on,cap.plan_block&&cap.plan_block+' 획지',limit].filter(Boolean).join(' · ');
            value.append(el('p',caption),heightDocumentLink(cap.source,cap.page));
          }
          const searchState=capReview?.direct_cap_search_status;
          if(searchState==='CAP_DOCUMENT_PARCEL_UNMATCHED'){
            decision.append(el('strong','[검토필요]'));
            for(const source of capReview.direct_cap_review_sources){
              const line=el('p');line.append(heightDocumentLink(source,source.page));decision.append(line);
            }
          }else if(searchState==='PARCEL_CAP_FOUND'){
            decision.append(el('strong','선택 필지 기재 확인'),el('p','고시·지침에 기재된 값입니다. 기준일까지의 변경 이력과 적용 조건을 확인해야 합니다.'));
          }else if(searchState==='NO_CAP_FOUND_IN_REVIEWED_NOTICES'){
            decision.append(el('strong','채광거리·인동거리·정북일조로 높이 검토'));
          }else{
            decision.append(el('strong','거리 기준 예비 검토'),el('p','채광거리·인동거리·정북일조를 검토합니다.'));
          }
          renderHeightResearch(value,parcel.gpt_height_research);
        }else decision.append(el('p',trace?'계획 수치·예외와 대조':field?.source_condition_enabled?'기본 규정 확인 · 적용 범위 검토':'조건별 적용 검토'));
        const activeRule=project?.real_rules?.decisions?.find(r=>r.kind===kind && r.calculation_enabled);
        if(activeRule){const sameDate=project.real_rules.reference_date===data.reference_date;if(kind!=='HEIGHT')decision.replaceChildren();decision.append(el('strong',sameDate?'배치 계산에 연결된 검토 조건':`기존 계산조건 · 기준일 ${project.real_rules.reference_date||'미정'} (이번 조회와 다름)`),el('p',activeRule.value!=null?activeRule.value+({percent:'%',m:'m',storeys:'층'}[activeRule.unit]||''):'거리 정책 연결'));if(activeRule.source)decision.append(link(activeRule.source,activeRule.clause));}
        const details=el('details');details.append(el('summary','근거·남은 조건'));
        for(const c of candidates)if(c.policy?.format==='BOUNDARY_ANNEX_ROWS_1')for(const r of c.policy.rows||[]){
          details.append(el('p',r.use+' · '+(r.boundary_scope==='BUILDING_LINE'?'건축선':'인접대지경계선')));
          for(const condition of r.conditions||[])details.append(el('p',condition));
        }
        for(const source of field?.source_links||[]){
          if(kind==='HEIGHT' && /일조|채광|인동거리|정북/.test(source.clause||''))continue;
          const line=el('p');line.append(link(source,`${source.title||''} ${source.clause||''}`));details.append(line);
        }
        const messages=[...new Set((field?.unresolved_reasons||[]).map(r=>reasons[r]).filter(Boolean))];
        for(const msg of messages)details.append(el('p',msg));
        for(const action of field?.next_actions||[])details.append(el('p',action));
        for(const c of candidates){if(c.excerpt){const quote=el('details');quote.append(el('summary',c.clause||'조회 조문'),el('p',c.excerpt));details.append(quote);}}
        const rowTitle=el('th',title);rowTitle.scope='row';
        decision.append(details);row.append(rowTitle,value,decision);table.append(row);
      }
      section.append(table);renderHeightReview(section,parcel.height_review);body.append(section);
    }
    body.append(el('p','H는 해당 규정이 정한 건축물 각 부분의 높이입니다. 위 표는 출처에서 확인한 기본값·조건식이며, 계획·예외·경계별 적용이 확인된 계산조건과 구분합니다.'));
  }
  async function readStream(url,input,signal,onProgress){
    let response;
    try{response=await fetch(url,{method:'POST',cache:'no-store',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify(input)});}
    catch(e){if(e.name==='AbortError')throw e;serverUnavailable();throw new Error('로컬 앱 서버에 연결할 수 없습니다. 서버 실행 상태를 확인한 뒤 다시 조회하세요.');}
    if(!response.ok){const failure=await response.json();throw new Error(failure.message||'법규 조회 요청에 실패했습니다.');}
    if(!response.headers.get('content-type')?.includes('application/x-ndjson')||!response.body)throw new Error('실행 중인 서버의 진행률 조회 기능을 확인하세요. 앱을 재시작한 뒤 다시 조회하세요.');
    const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',result=null;
    const consume=line=>{if(!line.trim())return;const event=JSON.parse(line);
      if(event.type==='error')throw new Error(event.message||'법규 조회에 실패했습니다.');
      if(event.type==='progress'){if(!Number.isInteger(event.percent)||event.percent<0||event.percent>99||typeof event.label!=='string')throw new Error('법규 조회 진행 응답을 확인하지 못했습니다.');onProgress(event);}
      else if(event.type==='result'){if(result)throw new Error('법규 조회 결과가 중복됐습니다.');result=event.data;}
      else throw new Error('법규 조회 진행 응답을 확인하지 못했습니다.');
    };
    try{while(true){const {value,done}=await reader.read();buffer+=decoder.decode(value||new Uint8Array(),{stream:!done});
      const lines=buffer.split('\n');buffer=lines.pop();for(const line of lines)consume(line);
      if(done){consume(buffer);break;}
    }if(!result)throw new Error('법규 조회가 완료되기 전에 연결이 끝났습니다. 다시 조회하세요.');return result;}
    finally{await reader.cancel().catch(()=>{});reader.releaseLock();}
  }
  async function ensure(force=false){
    if(!host||!project||project.data_class!=='REAL'||dirty||!selected.size)return;
    if(manualRefreshRequired&&manualRefreshProject!==project.id)manualRefreshRequired=false;
    if(window.siteDesktopAccounts?.busy||(!force&&manualRefreshRequired))return;
    if(force)manualRefreshRequired=false;
    syncDate();
    if(status?.legal_progress_version!=='site-legal-progress-1'){error='실행 중인 서버에 법규 진행률 조회가 아직 적용되지 않았습니다. 앱을 재시작한 뒤 다시 조회하세요.';render();return;}
    const requested=identity();if(!force&&requested===key)return;
    controller?.abort();controller=new AbortController();const thisRequest=controller;key=requested;data=null;error='';loading=true;progress={percent:0,label:'선택 필지 법규 조회 준비'};render();
    const current=()=>controller===thisRequest&&key===requested&&requested===identity()&&!dirty;
    try{const response=await readStream(`/api/projects/${project.id}/legal-resolution/stream`,{expected_revision:project.revision,reference_date:explicitDate?dateInput.value:null},thisRequest.signal,event=>{
        if(!current()){thisRequest.abort();return;}if(event.percent>=progress.percent){progress={percent:event.percent,label:event.label};render();}
      });
      if(!current())return;data=response;
      const allFailed=!!response.failures?.length&&!response.parcels?.length;
      const partial=response.status==='PARTIAL'||response.failures?.length||response.parcels?.some(p=>p.collection_errors?.length||['FETCH_FAILED','COLLECTOR_UNAVAILABLE'].includes(p.plan_trace?.status));
      progress=allFailed?{...progress,label:'조회 실패 · 선택 필지 자료를 확보하지 못했습니다.',failed:true}:{percent:100,label:partial?'조회 완료 · 일부 자료 확인 필요':'조회 완료 · 법규 적용 판단은 항목별 확인'};
    }catch(e){if(e.name!=='AbortError'&&current()){error=e.message;progress={...progress,label:'조회 실패 · '+e.message,failed:true};}}
    finally{if(controller===thisRequest&&key===requested){loading=false;render();}}
  }
  window.siteLegalResolution={
    executionStateChanged(){if(retry)retry.disabled=loading||dirty||!!window.siteDesktopAccounts?.busy;},
    executionChanged(){manualRefreshRequired=manualRefreshRequired||!!(key||data||loading);manualRefreshProject=project?.id||'';controller?.abort();controller=null;key='';data=null;loading=false;error='';progress=null;render();},
    mount(target){host=target;host.className='legal-resolution-panel';host.append(el('h3','이 땅에 적용할 법규 확인'));
      const controls=el('div'),label=el('label','검토 기준일');dateInput=el('input');dateInput.type='date';dateInput.id='resolution-date';dateInput.value=todayKst();label.htmlFor=dateInput.id;
      retry=el('button','법규 다시 조회');retry.type='button';retry.className='secondary';retry.onclick=()=>ensure(true);dateInput.onchange=()=>{explicitDate=!!dateInput.value;syncDate();ensure(true);};
      handoffButton=el('button','동배치로 보내기');handoffButton.type='button';handoffButton.className='secondary';handoffButton.onclick=exportLayout;
      handoffStatus=el('p');handoffStatus.setAttribute('role','status');
      controls.append(label,dateInput,retry,handoffButton);note=el('p');note.setAttribute('role','status');body=el('div');progressBox=el('div');progressBox.className='legal-query-progress';progressBox.hidden=true;progressLabel=el('p');progressLabel.id='legal-query-task';progressLabel.setAttribute('role','status');progressBar=el('progress');progressBar.id='legal-query-progress';progressBar.max=100;progressBar.setAttribute('aria-labelledby',progressLabel.id);progressNumber=el('span');const progressTrack=el('div');progressTrack.append(progressBar,progressNumber);progressBox.append(progressLabel,progressTrack);host.append(controls,handoffStatus,progressBox,note,body);render();},
    ensure,sync(active){if(!host)return;syncDate();const current=identity();if(dirty||key&&key!==current){controller?.abort();key='';data=null;loading=false;error='';progress=null;render();}if(active&&!dirty)ensure();},
    snapshot(){return data&&identity()===key&&!dirty?data:null;}
  };
})();
