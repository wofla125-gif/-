'use strict';
(() => {
  const n=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e;};
  const button=(text,fn,cls='secondary')=>{const b=n('button',text,cls);b.type='button';b.onclick=fn;return b;};
  const area=document.querySelector('.workspace'),nav=document.querySelector('nav');
  let busy=false,scheduled=false,mode='site',messageText='',messageKey='',snapshotKey=null;
  let trialResult=null,trialContext='',trialRound=0;
  let designReadiness=null,readinessKey='';
  const advanced=n('details',null,'workspace-advanced');advanced.id='workspace-advanced';
  advanced.append(n('summary','상세 근거·전문가 설정'));
  const advancedBody=n('div');advancedBody.id='workspace-advanced-body';advanced.append(advancedBody);
  const mapPanel=n('section');mapPanel.id='workspace-map-panel';mapPanel.setAttribute('aria-label','사업대지 지도');
  for(const element of [...area.children]){
    if(element.matches('.map-heading,#message,.map-wrap,#parcel-pages'))mapPanel.append(element);
    else advancedBody.append(element);
  }
  const progress=n('section',null,'workspace-progress');progress.id='workspace-progress';progress.setAttribute('aria-label','자동 검토 진행');
  const title=n('h2','땅을 고르면 검토를 시작합니다'),subtitle=n('p','지도에서 사업에 포함할 필지를 선택하세요.','workspace-subtitle');
  const steps=n('ol',null,'workspace-steps'),action=n('div',null,'workspace-primary-row');
  const start=button('선택한 땅으로 대안 만들기',()=>startReview(false,true),'workspace-primary');start.id='workspace-start';
  const trialStart=button('시험 주동으로 배치 보기',()=>startReview(true));trialStart.id='workspace-trial-start';
  const notice=n('p',null,'workspace-notice');notice.id='workspace-notice';notice.setAttribute('role','status');
  const scopeNote=n('small','선택한 필지 전체를 이번 사업범위로 검토합니다.');action.append(start,trialStart,scopeNote);
  progress.append(title,subtitle,steps,action,notice);
  const results=n('section',null,'workspace-results');results.id='workspace-results';results.setAttribute('aria-label','배치·주차 대안');
  const resultHead=n('div',null,'workspace-result-heading');resultHead.append(n('h2','배치·주차 대안'));
  const pause=button('탐색 일시정지',()=>window.siteSearch?.pause()),resume=button('탐색 계속',()=>window.siteSearch?.resume());
  pause.id='workspace-pause';resume.id='workspace-resume';resultHead.append(pause,resume);
  const resultNote=n('p',null,'workspace-subtitle'),cards=n('div',null,'workspace-cards');cards.id='workspace-cards';
  const planHost=n('div');planHost.id='workspace-plan-view';
  const planView=window.sitePlanView?.create(planHost);
  planHost.addEventListener('planselect',event=>{for(const card of cards.querySelectorAll('[data-plan-key]'))card.classList.toggle('is-plan-active',card.dataset.planKey===event.detail.key);});
  const legalHost=n('div');legalHost.id='workspace-legal-resolution';window.siteLegalResolution?.mount(legalHost);
  const yieldPanel=window.siteYield.mount();
  const toYield=button('세대수 계산으로 이동',()=>yieldPanel.scrollIntoView({block:'start'}));
  resultHead.append(toYield);
  results.append(resultHead,resultNote,legalHost,yieldPanel,planHost,cards);area.append(mapPanel,progress,results,advanced);
  nav.replaceChildren();nav.className='workspace-nav';nav.setAttribute('aria-label','기본 작업');
  const tabs=[['site','대지 선택'],['results','대안 보기'],['advanced','상세 설정']].map(([id,label])=>{const b=button(label,()=>show(id));b.dataset.view=id;nav.append(b);return b;});
  const controls=$('site-start');controls.querySelector('h1').textContent='어디에 계획할까요?';controls.querySelector('.intro').textContent='주소를 찾고 지도에서 필지를 선택하세요.';
  const projectDetails=n('details',null,'workspace-project-details');projectDetails.append(n('summary','프로젝트 이름·저장 옵션'));
  for(const el of [document.querySelector('label[for="name"]'),$('name'),$('load-wangsuk-a2'),$('save'),$('save-state')])if(el)projectDetails.append(el);
  controls.append(projectDetails);
  const saveHint=controls.querySelector('#selected')?.previousElementSibling;if(saveHint?.classList.contains('hint'))saveHint.textContent='여러 필지를 선택하면 하나의 사업범위로 검토합니다.';
  document.body.classList.add('simple-workspace');
  const headerMeta=document.querySelector('.header-meta'),desktopAccounts=document.getElementById('desktop-accounts');
  headerMeta.replaceChildren(...(desktopAccounts?[desktopAccounts]:[]),n('span','공동주택 기획 검토','pill'));
  function show(value){mode=value;document.body.dataset.workspaceView=value;advanced.open=value==='advanced';tabs.forEach(b=>{b.setAttribute('aria-pressed',String(b.dataset.view===value));});if(value==='results')window.siteLegalResolution?.ensure();if(value==='site')requestAnimationFrame(()=>map?.invalidateSize());}
  document.addEventListener('click',event=>{const a=event.target.closest('a[href^="#"]');if(!a)return;const target=document.getElementById(a.getAttribute('href').slice(1));if(target&&advanced.contains(target)){show('advanced');for(let p=target.parentElement;p&&p!==advanced;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;}});
  function openDetails(target){show('advanced');const element=$(target);for(let p=element;p&&p!==advanced;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;element?.scrollIntoView({block:'start',behavior:'smooth'});}
  function schedule(){if(scheduled)return;scheduled=true;queueMicrotask(()=>{scheduled=false;render();});}
  function formKey(){return JSON.stringify([project?.id||null,[...selected].sort(),$('address').value,$('legal-use').value]);}
  function readinessIdentity(){return JSON.stringify([formKey(),project?.revision,project?.real_rules?.sha256,project?.library,project?.site?.boundary_version_id]);}
  function extraEdits(){return ['siteRealRules','siteRegulations','siteLibrary','siteEvaluation','siteSearch','siteParking','siteIntegration'].some(k=>window[k]?.unsaved);}
  function trialKey(){
    try{return JSON.stringify([formKey(),project?.revision,project?.planning_brief?.sha256,window.siteBoundary.liveInput()]);}
    catch{return null;}
  }
  async function runTrial(){
    if(status?.transient_trial_version!=='transient-trial-3')throw Error('창 방향 조건이 실행 중인 서버에 아직 적용되지 않았습니다. 서버 창에서 Ctrl+C로 종료한 뒤 시작.cmd를 다시 열고, 이 화면을 새로고침하세요.');
    const key=trialKey(),pid=project.id,revision=project.revision;
    const input=window.siteBoundary.liveInput();
    if(key!==trialContext){trialResult=null;trialRound=0;}
    messageText='현재 선택한 필지에 준비된 시험 주동을 배치하고 있습니다…';messageKey=formKey();schedule();
    const response=await api(`/api/projects/${pid}/trial-layout`,{method:'POST',body:JSON.stringify({...input,expected_revision:revision,project_scope_confirmed:true,change_reason:'사용자가 현재 대지의 시험 주동 임시 배치 요청',trial_seed:42+trialRound})});
    if(project?.id!==pid||project.revision!==revision||key!==trialKey()||dirty)return;
    const policyHash=response.separation_policy?.sha256;
    const engineVersion=response.separation_engine_version;
    const samePolicy=trialResult?.version===response.version&&trialResult?.separation_policy?.sha256===policyHash&&
        trialResult?.trial_contract_sha256===response.trial_contract_sha256&&trialResult?.separation_engine_version===engineVersion;
    const compatible=row=>row.separation_model?.profile_sha256===policyHash&&(!engineVersion||row.separation_model?.version===engineVersion);
    const merged=new Map((samePolicy?trialResult.candidates:[]).filter(compatible).map(row=>[row.key,row]));
    for(const row of response.candidates||[])if(compatible(row))merged.set(row.key,row);
    trialResult={...response,candidates:[...merged.values()].sort((a,b)=>b.total_units-a.total_units||a.building_count-b.building_count||a.key.localeCompare(b.key)).slice(0,24)};
    trialContext=key;trialRound++;messageText=response.reason||'준비된 시험 주동으로 배치를 계산했습니다. 아래에서 평면과 세대수를 확인하세요.';messageKey=formKey();show('results');
  }
  async function moreTrial(){
    if(busy||editorLocked()||dirty||extraEdits()||trialContext!==trialKey())return;
    busy=true;lockEditor();
    try{await runTrial();}catch(e){messageText=e.message;messageKey=formKey();}finally{busy=false;lockEditor();schedule();}
  }
  async function startReview(forceTrial=false, openYield=false){
    if(busy||editorLocked()||!selected.size)return;
    if(project?.data_class!=='REAL'&&!forceTrial&&!dirty&&!extraEdits()&&(window.siteSearch?.workspaceSnapshot()?.run?.is_current||(trialResult&&trialContext===trialKey()))){show('results');return;}
    if(extraEdits()){messageText='편집 중인 상세 입력이 있습니다. 상세 설정에서 저장하거나 검토를 마친 뒤 이어가세요.';messageKey=formKey();schedule();return;}
    start.disabled=true;
    try{
      if(!project||dirty||project.site.selection_status!=='SCOPE_CONFIRMED'){
        $('scope-confirmed').checked=true;markDirty({target:$('scope-confirmed')});await saveProject();
        if(dirty||!project)throw Error('대지를 저장하지 못했습니다. 연결 상태를 확인하세요.');
      }
      if([...selected].length===0)return;
      if(project.data_class==='REAL'&&openYield){show('results');schedule();return;}
      if(project.data_class==='REAL'&&status?.design_readiness_version!=='site-rules-before-layout-1')throw Error('실행 중인 서버에는 법규 선행 검토 연결이 아직 적용되지 않았습니다. 시작.cmd로 최신 서버를 실행한 뒤 새로고침하세요. 이전 시험 배치를 자동 생성하지 않습니다.');
      if(status?.automatic_domain_flow_version!=='automatic-domain-1'){
        messageText='갑지와 공식자료를 조회했습니다. 실행 중인 서버에는 새 자동 탐색 연결이 아직 적용되지 않았습니다. 서버 업데이트 후 이어서 대안을 만들 수 있습니다.';messageKey=formKey();schedule();return;
      }
      busy=true;lockEditor();messageText='선택한 대지의 근거와 등록 주동으로 탐색을 준비하고 있습니다…';messageKey=formKey();schedule();
      const pid=project.id;
      const brief=project.planning_brief;
      // A temporary preview must never replace an existing AI/user plan.
      // Stale explicit briefs are rejected by the engine, not silently reset.
      const response=await api(`/api/projects/${pid}/planning/prepare`,{method:'POST',body:JSON.stringify({expected_revision:project.revision,run_search:!forceTrial,background_search:!forceTrial,parcel_sources:window.siteParcelLaws?.planningSources().sources||[]})});
      if(project?.id!==pid)return;
      project=response.project;
      messageText=response.search?.reason||'검토 조건을 준비했습니다. 필요한 자료를 확인하고 있습니다.';messageKey=formKey();
      await window.sitePlanning?.load(project);await window.siteSearch?.load(project);await window.siteWorkflow?.load(true);
      if(project.data_class==='REAL'){
        const identity=readinessIdentity();
        const nextReadiness=response.search?.design_readiness||await api(`/api/projects/${pid}/planning/design-readiness`);
        if(project?.id!==pid||identity!==readinessIdentity()||nextReadiness.input_revision!==project.revision||dirty||extraEdits())return;
        designReadiness=nextReadiness;readinessKey=identity;trialResult=null;trialContext='';trialRound=0;
        messageText=designReadiness.reason;messageKey=formKey();show('results');
      }
      else if(response.search?.run_id)show('results');
    }catch(e){messageText=e.message;messageKey=formKey();}
    finally{busy=false;lockEditor();schedule();}
  }
  function step(label,state){const li=n('li');li.dataset.state=state;li.append(n('span',label),n('strong',state==='done'?(label==='배치 탐색'?'발견안 있음':label==='주차 대안'?'검토 기록':label==='자료 조회'?'조회됨':'선택됨'):state==='running'?'진행 중':state==='partial'?'보완 필요':'대기'));return li;}
  function preview(display,plan){
    if(plan?.version==='architectural-plan-1'&&window.sitePlanView)return window.sitePlanView.thumbnail(plan);
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('role','img');svg.setAttribute('aria-label','배치 후보 평면');
    const items=[];if(display?.site)items.push({geometry:display.site,fill:'#edf3e9'});
    for(const b of display?.buildings||[])items.push({geometry:b.geometry||b.outline,fill:'#a5c7ba'});
    const points=[];
    for(const item of items){const g=item.geometry;if(!g||!['Polygon','MultiPolygon'].includes(g.type))continue;const polys=g.type==='Polygon'?[g.coordinates]:g.coordinates;
      const rings=polys.flat();points.push(...rings.flat());const p=document.createElementNS(svg.namespaceURI,'path');p.setAttribute('d',rings.map(r=>'M'+r.map(([x,y])=>`${x},${-y}`).join('L')+'Z').join(''));p.setAttribute('fill',item.fill);p.setAttribute('fill-rule','evenodd');p.setAttribute('stroke','#496f60');p.setAttribute('stroke-width','.5');p.setAttribute('vector-effect','non-scaling-stroke');svg.append(p);
    }
    if(points.length){let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;for(const [x,y]of points){xmin=Math.min(xmin,x);xmax=Math.max(xmax,x);ymin=Math.min(ymin,-y);ymax=Math.max(ymax,-y);}const pad=Math.max(xmax-xmin,ymax-ymin)*.05||1;svg.setAttribute('viewBox',`${xmin-pad} ${ymin-pad} ${xmax-xmin+pad*2} ${ymax-ymin+pad*2}`);}
    return svg;
  }
  function openPlan(row,trial){
    const key=(trial?'trial:':'search:')+row.key;
    if(!planView?.select(key))return;
    planHost.scrollIntoView({block:'start',behavior:'smooth'});
  }
  function planButton(card,row,trial){
    if(row.plan_view?.version!=='architectural-plan-1')return;
    card.dataset.planKey=(trial?'trial:':'search:')+row.key;
    card.classList.toggle('is-plan-active',card.dataset.planKey===planView?.selectedKey);
    const view=button('배치도 크게 보기',()=>openPlan(row,trial),'pv-open-plan');view.disabled=editorLocked();card.append(view);
  }
  function render(){
    window.siteLegalResolution?.sync(mode==='results');
    window.siteYield.sync();toYield.hidden=yieldPanel.hidden;
    const key=formKey();if(messageKey!==key){messageText='';messageKey=key;}
    if(readinessKey!==readinessIdentity()||dirty||extraEdits())designReadiness=null;
    if(trialResult&&(dirty||extraEdits()||trialContext!==trialKey())){trialResult=null;trialContext='';trialRound=0;}
    const rows=window.siteParcelLaws?.reviewSnapshot()||[],loading=rows.some(r=>!['DONE','PARTIAL','FAILED','UPDATE_REQUIRED'].includes(r.state));
    const partial=rows.some(r=>r.incomplete||['PARTIAL','FAILED','UPDATE_REQUIRED'].includes(r.state));
    const search=window.siteSearch?.workspaceSnapshot(),current=Boolean(search?.run?.is_current&&!dirty&&!extraEdits());
    const candidates=current?[...(search.run.state.archives.verified||[]),...(search.run.state.archives.conditional||[])]:[];
    const trialCandidates=trialResult?.candidates||[];
    const parked=window.siteParking?.workspaceSnapshot(),parkingHandoff=window.siteParking?.handoffSnapshot();
    title.textContent=selected.size?`${selected.size}개 필지를 검토합니다`:'땅을 고르면 검토를 시작합니다';
    subtitle.textContent=selected.size?(loading?'갑지·관련 고시를 자동으로 찾고 있습니다.':'선택한 대지의 자료를 조회했습니다. 선택이 끝나면 이 범위로 대안을 만드세요.'):'주소를 찾은 뒤 지도에서 사업에 포함할 필지를 클릭하세요.';
    steps.replaceChildren(step('대지 선택',selected.size?'done':'waiting'),step('자료 조회',loading?'running':partial?'partial':rows.length?'done':'waiting'),step('배치 탐색',busy||search?.job?.desired==='RUN'&&current?'running':candidates.length||trialCandidates.length?'done':'waiting'),step('주차 대안',parked?.current?'done':'waiting'));
    start.disabled=busy||editorLocked()||!selected.size;start.textContent=busy?'대안 준비 중…':(!project||project.data_class==='REAL')?'선택 대지의 건축 제한·세대수 보기':current?'생성 중인 대안 보기':trialResult?'시험 배치 보기':`선택한 ${selected.size||''}개 필지로 대안 만들기`;
    trialStart.hidden=true;trialStart.disabled=true;
    scopeNote.hidden=!selected.size;
    notice.textContent=messageText||(!connectionLost?'필지를 선택하면 자료 조회가 먼저 시작됩니다. 배치와 주차는 확인된 입력 범위에서 계산합니다.':'서버 연결을 확인하고 있습니다.');
    pause.disabled=!current||$('search-run-pause').disabled;resume.disabled=!current||$('search-run-continue').disabled;pause.hidden=resume.hidden=!search?.run;
    const renderKey=JSON.stringify([project?.id,project?.revision,dirty,current,search?.run?.id,search?.run?.revision,parked?.key,parked?.current,window.siteParking?.automaticReady(),parkingHandoff,trialContext,trialRound,designReadiness]);
    for(const b of cards.querySelectorAll('button'))b.disabled=editorLocked();
    if(renderKey===snapshotKey)return;snapshotKey=renderKey;cards.replaceChildren();
    planView?.setCandidates([...trialCandidates.map((row,i)=>({key:'trial:'+row.key,label:`시험 배치 대안 ${String(i+1).padStart(2,'0')}`,plan_view:row.plan_view,trial:true})),...candidates.map((row,i)=>({key:'search:'+row.key,label:`배치 대안 ${String(i+1).padStart(2,'0')}`,plan_view:row.plan_view,trial:false}))]);
    resultNote.textContent=candidates.length?`${candidates.length}개 발견안 · 세대수와 주차 검토를 함께 비교하세요. 미정 조건이 남은 안은 조건부로 표시합니다.`:'대안을 만들면 이곳에서 평면·세대수·주차 검토를 비교할 수 있습니다.';
    if(!candidates.length&&!trialResult&&!designReadiness){const empty=n('div',null,'workspace-empty');empty.append(n('h3',selected.size?'먼저 대지의 법규·높이·거리 조건을 확인합니다.':'검토할 땅을 선택하세요.'),n('p','지구단위계획·지침, 조례, 관련 법령의 적용값을 연결한 뒤 층수·동 수·배치를 비교합니다. 시험 주동으로 자동 대체하지 않습니다.'));cards.append(empty);}
    if(designReadiness){
      const section=n('section',null,'workspace-empty');section.id='workspace-design-conditions';
      section.append(n('h3',status?.legal_resolution_version?'배치 계산 준비':'배치 전에 확인할 대지 조건'),n('p',designReadiness.reason));
      const table=n('table'),head=n('tr');for(const name of ['항목','현재 적용값','확인 상태'])head.append(n('th',name));table.append(head);
      for(const item of designReadiness.conditions){const row=n('tr'),state=n('td',item.source?'검토 조건 연결 · 적용성 확인 필요':'적용 근거 미연결');state.title=item.reason;row.append(n('th',item.title),n('td',item.policy_connected?'경계·높이·거리 조건 연결':item.value==null?'미정':`${item.value} ${{percent:'%',storeys:'층'}[item.unit]||item.unit}`),state);table.append(row);}if(!status?.legal_resolution_version)section.append(table);
      const profiles=designReadiness.height_profiles;
      if(profiles?.templates?.length){const detail=n('details');detail.id='workspace-height-profiles';detail.append(n('summary','높이에 따른 주동 층 구성 미리보기'),n('p','등록된 평면으로 하부층·기준층·옥탑 높이를 조합합니다. 본체 세대수이며 허용 층수나 승인된 완성 주동은 아닙니다.'));
        const heightModel=profiles.height_measurement;
        if(heightModel?.can_evaluate_placed_height)detail.append(n('p',`기준면 ${heightModel.reference_elevation_m}m · 계획 기준고 ${heightModel.proposed_base_elevation_m}m · 주동 자체 높이 예산 ${heightModel.available_profile_height_m}m. 옥탑·필로티를 포함한 전체 높이 모델입니다.`));
        else detail.append(n('p','높이 기준면 미연결: 아래는 층고 산술 미리보기이며 배치 높이 판정에는 사용할 수 없습니다.'));
        for(const profile of profiles.templates){const group=n('section');group.append(n('h4',profile.name));
          if(profile.missing.includes('ROOF_PLAN_MISSING_OR_AMBIGUOUS'))group.append(n('p','옥탑 평면 미등록: 높이는 예약하고 형상은 미정으로 남겼습니다.'));
          if(!profile.candidates.length)group.append(n('p','현재 높이 또는 등록 평면으로 층 구성을 특정하지 못했습니다.'));
          const t=n('table'),h=n('tr');for(const title of ['하부층 높이','2.85m 적용 층수','옥탑 높이','합계 높이','본체 층수','본체 세대수'])h.append(n('th',title));t.append(h);
          for(const c of profile.candidates){const tr=n('tr');for(const value of [c.lower_storey_heights_m.join('+')+'m',c.typical_storey_count+'층 × 2.85m',c.roof_structure_height_m+'m',c.physical_top_height_m+'m',c.body_storeys+'층',c.body_unit_count+'세대'])tr.append(n('td',value));t.append(tr);}group.append(t);
          if(profile.model_floor_limit_reached)group.append(n('p','계산기 층 원장 한도에 해당해 더 높은 구성은 미리보기에 포함하지 않았습니다. 법정 층수 한도가 아닙니다.'));detail.append(group);
        }
        if(profiles.omitted_template_count)detail.append(n('p',`추가 ${profiles.omitted_template_count}개 주동은 이번 미리보기 범위 밖입니다.`));section.append(detail);
      }
      section.append(n('p','층 구성: 기준층 2.85m · 1~2층 및 옥탑 3/4m 시나리오. 최고높이·산정 기준 확인 전에는 허용 층수를 제시하지 않습니다.'),n('p','향 조건: 세대별 주채광창의 정동~남~정서 허용, 북향 성분 제외. ㄴ자·Y자도 모든 주거세대를 검사합니다.'));
      cards.append(section);if(!candidates.length)resultNote.textContent='법규 조건 확인 단계 · 배치 생성 전';
    }
    const fmt=v=>v==null?'미정':new Intl.NumberFormat('ko-KR',{maximumFractionDigits:1}).format(v);
    if(trialResult){
      resultNote.textContent=`시험 배치 ${trialCandidates.length}개 · 현재 선택한 필지와 준비된 59형·84형·혼합 주동 중 계획조건에 맞는 주동을 사용합니다.`;
      if(trialCandidates.some(row=>row.plan_view?.version!=='architectural-plan-1'))resultNote.textContent+=' 상세 배치도는 서버를 정상 종료하고 시작.cmd로 다시 시작한 뒤 표시됩니다.';
      const info=n('details',null,'workspace-capability-note workspace-trial-explanation');info.id='workspace-trial-note';info.append(n('summary','시험 주동·법규 미검증 · 검토 범위와 출처'),n('p',trialResult.notice),n('p','새로고침하거나 대지·조건을 바꾸면 시험 결과는 지워집니다. 최종 검토는 실제 주동으로 다시 계산합니다.'));
      if(trialCandidates.some(row=>row.plan_view?.version!=='architectural-plan-1'))info.append(n('p','실행 중인 서버에는 상세 배치도 연결이 아직 적용되지 않았습니다. 서버를 정상 종료하고 시작.cmd로 다시 시작하면 세대·코어 평면을 크게 볼 수 있습니다. 현재는 기존 외곽 미리보기를 표시합니다.'));
      const spacing=trialResult.separation_policy;
      if(spacing){
        info.append(n('p',spacing.daylight_height_ratio==null?spacing.unresolved_reason:`${spacing.jurisdiction} 일반 아파트 기준 · 채광벽 직각방향 ${spacing.daylight_height_ratio}H · 양쪽 동의 해당 부분 높이 비교 · 조문 검토 기준 ${spacing.reference_date} · 지구계획/예외 적용 미확정`));
        if(spacing.latest_law_recheck_needed)info.append(n('p','표시된 검토일의 조문으로 시험합니다. 현행 개정 여부는 재확인이 필요합니다.'));
        for(const source of spacing.sources||[]){const link=n('a',source.title);link.href=source.reference;link.target='_blank';link.rel='noopener noreferrer';info.append(link,n('span',' · '));}
      }
      if(trialResult.spacing_generation_work?.budget_pauses)info.append(n('p','이번 계산 범위에서 확인한 배치입니다. 더 찾기를 눌러 다른 위치를 비교할 수 있으며 최대 세대수가 확정된 것은 아닙니다.'));
      if(!trialCandidates.length)info.append(n('p',trialResult.reason));
      const more=button('다른 시험 배치 더 찾기',moreTrial);more.id='workspace-trial-more';more.disabled=editorLocked();cards.append(more,info);
      for(const row of trialCandidates){const card=n('article',null,'workspace-plan-card');card.dataset.trial='true';card.append(n('span','시험 주동 · 법규 미검증','workspace-badge'),n('h3',`${fmt(row.total_units)}세대 · ${row.building_count}동`),preview(row.preview_geometry,row.plan_view));planButton(card,row,true);card.append(n('p','주차 요구·공급 미정'));
        const separation=row.separation_model;
        card.append(n('p',separation?`인동거리 일반기준: ${separation.model_status==='PASS'?'모델 범위 충족':separation.model_status==='NOT_APPLICABLE'?'동간 비교쌍 없음':'추가 확인 필요'} · 실제 법규 적합 미확정`:'인동거리 검사 자료 없음','hint'));
        if(separation){const details=n('details');details.append(n('summary','인동거리 측정값·근거 보기'));
          const names={DAYLIGHT_PERPENDICULAR_HEIGHT:'채광벽 직각',SIDE_TO_SIDE:'측벽 ↔ 측벽',NO_DAYLIGHT_TO_SIDE:'무채광벽 ↔ 측벽'};
          for(const check of separation.checks||[])if(check.measured_distance_m!=null)details.append(n('p',`${check.source_building_id} → ${check.target_building_id} · ${names[check.rule]||'벽면 검사'} · 측정 ${fmt(check.measured_distance_m)}m / 기준 ${fmt(check.required_distance_m)}m`));
          if(separation.omitted_check_count)details.append(n('p',`외 ${separation.omitted_check_count}건 검사. 화면에는 일부만 표시합니다.`));
          card.append(details);}
        cards.append(card);}
    }
    const countRows=current&&search.run.state.count_leaders?
      Object.values(search.run.state.count_leaders).flatMap(bucket=>Object.values(bucket)):candidates;
    if(new Set(countRows.map(r=>r.building_count)).size>1){
      const section=n('section',null,'workspace-empty');
      section.append(n('h3','동 수별 발견 배치'),n('p','동 수와 검토 상태별로 세대수가 가장 많은 발견안을 표시합니다.'));
      const table=n('table'),head=table.createTHead().insertRow();
      for(const label of ['동 수','검토 상태','세대수','주차 요구','평면'])head.append(n('th',label));
      const best=new Map();
      for(const candidate of countRows){
        const key=candidate.building_count+'-'+candidate.status,prior=best.get(key);
        if(!prior||candidate.total_units>prior.total_units)best.set(key,candidate);
      }
      const body=table.createTBody();
      for(const r of [...best.values()].sort((a,b)=>a.building_count-b.building_count)){
        const row=body.insertRow();
        for(const value of [r.building_count+'동',r.status==='PASS'?'검사 범위 통과':'조건부',fmt(r.total_units)+'세대',
          r.parking_required==null?'미정':fmt(r.parking_required)+'대'])row.insertCell().textContent=value;
        const cell=row.insertCell();
        if(candidates.some(c=>c.key===r.key&&c.plan_view?.version==='architectural-plan-1'))cell.append(button('배치도 보기',()=>openPlan(r,false)));
        else cell.append(button('상세 비교',async()=>{if(await window.siteSearch?.compareByKey(r.key))openDetails('search-compare');}));
      }
      section.append(table);cards.append(section);
    }
    for(const row of candidates){const card=n('article',null,'workspace-plan-card');card.dataset.key=row.key;card.append(n('span',row.status==='PASS'?'검사 범위 통과':'조건부 검토안','workspace-badge'),n('h3',`${fmt(row.total_units)}세대 · ${row.building_count}동`),preview(row.preview_geometry,row.plan_view));planButton(card,row,false);if(row.floor_composition_review)card.append(n('p','등록 평면에서 생성한 새 층 구성 · 구조·피난·법규 검수 전'));card.append(n('p',`주차 요구 ${row.parking_required==null?'미정':fmt(row.parking_required)+'대'} · 실제 공급 미정`));
      card.append(n('p',row.status==='PASS'?'표시된 모델 범위의 검사 결과입니다. 실제 법규·상세 안전 검토는 별도입니다.':`미정 조건 ${row.unknown_rule_ids?.length||0}개 · 근거·조건에서 확인할 수 있습니다.`,'hint'));
      const choose=button('이 조건부 배치로 주차 검토',async()=>{if(await window.siteSearch?.selectByKey(row.key)){openDetails('parking-panel');if(window.siteParking?.handoffSnapshot()?.can_prepare)await window.siteParking.prepareAlternative();else if(!status?.parking_handoff_version&&window.siteParking?.automaticReady())await window.siteParking.generateAutomatic();}});choose.disabled=editorLocked();card.append(choose);
      const detail=button('이 안 자세히 보기',async()=>{if(await window.siteSearch?.compareByKey(row.key))openDetails('search-compare');});detail.disabled=editorLocked();card.append(detail);cards.append(card);}
    if(selected.size&&project?.data_class==='REAL'){const gap=n('div',null,'workspace-capability-note');gap.append(n('strong','실제 대지 계산 연결 상태'),n('p',status?.real_connection_version ? (project.real_rules?'검토한 계산조건을 배치 검사에 적용합니다. 고정 지상·지하 조건이 준비되면 주차열을 자동 생성할 수 있습니다.':'공식자료를 추적한 뒤 검토한 계산조건을 연결하세요. 주차열 자동 생성은 고정 지상과 도로·지하 입력이 필요합니다.')+' 법규 자동 확정과 지하 전체 자동 설계는 보완 중입니다.':'실행 중인 서버에 계산 연결 기능이 아직 적용되지 않았습니다. 다음 정상 재시작 후 사용할 수 있습니다.'));cards.append(gap);}
    if(parkingHandoff&&project?.selected_layout){
      const summary=n('article',null,'workspace-plan-card');summary.id='workspace-parking-handoff';const t=parkingHandoff.transferred;
      summary.append(n('h3','선택 배치의 주차 준비'));
      if(t)summary.append(n('p',`${fmt(t.total_units)}세대 · 코어 ${t.core_count}개 · 검토 조건 주차 요구 ${fmt(t.parking_demand?.total_required)}대`));
      summary.append(n('p',parkingHandoff.reason));
      if(parkingHandoff.required_inputs.length)summary.append(n('p','필요 입력: '+parkingHandoff.required_inputs.join(' · ')));
      const prepare=button(parkingHandoff.can_prepare?'주차안 준비':'필요 입력 확인',async()=>{openDetails('parking-panel');if(window.siteParking?.handoffSnapshot()?.can_prepare)await window.siteParking.prepareAlternative();});prepare.id='workspace-parking-prepare';prepare.disabled=editorLocked();summary.append(prepare);cards.append(summary);
    }
    if(!status?.parking_handoff_version&&window.siteParking?.automaticReady()){const auto=button('고정 배치의 주차 대안 만들기',async()=>{openDetails('parking-panel');await window.siteParking.generateAutomatic();});auto.disabled=editorLocked();cards.append(auto);}
    if(parked?.current){const card=n('article',null,'workspace-plan-card');card.append(n('span','저장된 주차 검토','workspace-badge'),n('h3',`모델 유효 ${fmt(parked.model_verified_count)}면`),n('p',`연결 지상 ${parked.selectionName||'선택안'} · 실제 법정 공급 미정`),button('주차 평면·대안 보기',()=>openDetails('parking-panel')),button('저장 주차안의 지상 연결 검토',()=>openDetails('integration-transfer')));cards.append(card);}
  }
  window.siteWorkspace={get busy(){return busy;},schedule,show,openDetails};
  for(const type of ['input','change'])document.addEventListener(type,schedule);
  show('site');schedule();
  const target=location.hash&&document.getElementById(location.hash.slice(1));if(target&&advanced.contains(target))show('advanced');
})();
