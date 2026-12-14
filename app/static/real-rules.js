'use strict';
(() => {
  const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
  const panel=node('details'),summary=node('summary','검토한 계산조건 연결');panel.id='real-rules-panel';panel.append(summary);
  panel.append(node('p','지구단위계획·지침, 관할 조례와 상위 법령을 대조한 기록을 연결합니다. 검색 후보를 자동 승인하지 않으며, 연결 후에도 법규 적합성은 미확정입니다.'));
  const state=node('p');state.id='real-rules-state';state.setAttribute('role','status');panel.append(state);
  const form=node('div'),fields={};panel.append(form);
  const field=(key,label,type='text')=>{const l=node('label',label),i=node('input');i.id='real-rule-'+key;i.type=type;l.htmlFor=i.id;form.append(l,i);fields[key]=i;return i;};
  field('title','검토 기록 제목');field('reference','근거 문서 URL 또는 소유 자료 참조');
  field('sourceDate','자료 기준일','date');field('effective','적용 시작일','date');field('until','적용 종료일 (없으면 비워 둠)','date');
  field('reviewer','검토자');field('clause','해당 조항');field('hierarchy','지침·조례·상위법 대조 내용');field('scope','현재 필지 전체의 적용범위 검토');field('exceptions','예외·특례 검토');
  for(const [key,label] of [['HEIGHT','높이 상한 (m)'],['STOREYS','층수 상한'],['BOUNDARY_SETBACK','대지경계 이격 (m)']]){const input=field(key,label,'number');input.min='0';input.step=key==='STOREYS'?'1':'any';}
  panel.append(node('p','비워 둔 값은 미정으로 남습니다. 높이 산정 기준면·계획 기준고·전체 부분 포함, 면적·주차 산식과 채광·정북 일조·인동거리의 경계·기준고·배율 정책은 검토 조건 파일로 연결할 수 있습니다. 고저차·특례를 자동 판정하지 않습니다.'));
  const attested=field('attested','보관 권한이 있는 검토 기록이며, 현재 필지·기준일·예외를 대조했습니다.','checkbox');
  const file=node('input');file.type='file';file.accept='.json,application/json';file.id='real-rules-file';const fileLabel=node('label','검토 조건 파일 불러오기');fileLabel.htmlFor=file.id;panel.append(fileLabel,file);
  const inspect=node('button','계산 연결 미리보기'),save=node('button','검토 조건 버전 저장'),table=node('div');inspect.type=save.type='button';inspect.id='real-rules-preview';save.id='real-rules-save';panel.append(inspect,save,table);$('legal-panel').append(panel);
  let staged=null,review=null,key=null,epoch=0;
  const apiUrl=()=>`/api/projects/${project.id}/real-rules`;
  const identity=()=>JSON.stringify([project?.id,project?.revision,project?.site?.boundary_version_id]);
  function show(r){table.replaceChildren();for(const d of r?.decisions||[])table.append(node('p',`${{HEIGHT:'높이',STOREYS:'층수',BOUNDARY_SETBACK:'경계 이격',COVERAGE:'건폐율',FAR:'용적률',AREA_POLICY:'면적 산식',PARKING_DEMAND:'주차 요구',DAYLIGHT_BOUNDARY:'채광창 대지경계 이격',NORTH_SUNLIGHT:'정북 일조 이격',BUILDING_SEPARATION:'인동거리'}[d.kind]||d.kind}: ${d.calculation_enabled?'조건부 계산 연결':'계산 미적용 · '+d.unresolved_reasons.join(', ')}${d.value!=null?' · '+d.value+' '+d.unit:''}`));}
  function syncControls(){const unavailable=editorLocked()||dirty||!project||project.data_class!=='REAL'||!project.site.boundary_is_current||!status?.real_connection_version;inspect.disabled=unavailable;save.disabled=unavailable||!review||key!==identity();file.disabled=unavailable;for(const i of Object.values(fields))i.disabled=unavailable;}
  function reset(){epoch++;staged=null;review=null;key=null;table.replaceChildren();for(const i of Object.values(fields)){i.value='';i.checked=false;}window.siteRealRules.unsaved=false;state.textContent='현재 실제 대지의 검토 조건을 연결하세요.';syncControls();}
  async function load(p){const token=++epoch;if(window.siteRealRules.unsaved)return;if(!p||!status?.real_connection_version){state.textContent='계산조건 연결은 다음 서버 재시작 후 사용할 수 있습니다.';syncControls();return;}const r=await api(`/api/projects/${p.id}/real-rules`);if(token!==epoch||p.id!==project?.id)return;review=null;key=null;show(r.rules);state.textContent=r.is_current?'현재 대지에 연결된 조건부 계산 버전이 있습니다. 법규 적합 확정은 아닙니다.':r.binding?'이전 대지 조건입니다. 현재 자료로 다시 검토하세요.':'연결된 계산조건이 없습니다.';syncControls();}
  function input(){
    if(staged)return {...staged,expected_revision:project.revision};
    if(!attested.checked)throw Error('적용범위와 보관 권한 검토를 확인하세요.');
    const value=k=>fields[k].value.trim();const date=project.regulations?.context?.reference_date;
    if(!date)throw Error('공식자료 검토에서 기준일을 먼저 저장하세요.');
    for(const k of ['title','reference','sourceDate','effective','reviewer','clause','hierarchy','scope','exceptions'])if(!value(k))throw Error('검토 기록의 날짜·출처·범위·예외를 입력하세요.');
    const decisions=['HEIGHT','STOREYS','BOUNDARY_SETBACK'].filter(k=>value(k)!=='').map(kind=>({kind,unit:kind==='STOREYS'?'storeys':'m',value:Number(value(kind)),source:{id:'owner-review',title:value('title'),provider:'소유자 검토 기록',reference:value('reference'),as_of:value('sourceDate'),acquired_on:new Date().toISOString().slice(0,10),retention:'USER_OWNED',rights_basis:'사용자가 보관 권한을 확인한 직접 작성 검토 기록',data_class:'REAL'},effective_from:value('effective'),effective_to:value('until')||null,jurisdiction_code:project.site.selected_parcel_ids[0].slice(0,5),parcel_ids:[...project.site.selected_parcel_ids],disposition:'OWNER_REVIEWED',reviewer:value('reviewer'),hierarchy_review:value('hierarchy'),applicability_review:value('scope'),exception_review:value('exceptions'),clause:value('clause')}));
    if(!decisions.length)throw Error('적용할 수치 또는 검토 조건 파일을 입력하세요.');
    return {expected_revision:project.revision,reference_date:date,boundary_version_id:project.site.boundary_version_id,area_basis_review:'이 입력은 높이·층수·경계 이격만 연결. 법정 면적 산식 미정.',decisions};
  }
  async function action(fn){if(editorLocked())return;window.siteRealRules.busy=true;lockEditor();try{await fn();}catch(e){state.textContent=e.message;}finally{window.siteRealRules.busy=false;lockEditor();}}
  form.addEventListener('input',()=>{staged=null;review=null;window.siteRealRules.unsaved=true;syncControls();});
  file.onchange=async()=>{const token=++epoch;try{const f=file.files[0];if(!f)return;if(f.size>2000000)throw Error('검토 조건 파일은 2MB 이하로 준비하세요.');const parsed=JSON.parse(await f.text());if(token!==epoch)return;staged=parsed;review=null;window.siteRealRules.unsaved=true;state.textContent='파일을 읽었습니다. 현재 대지와의 연결을 미리보기에서 검사하세요.';syncControls();}catch(e){state.textContent=e.message;}};
  inspect.onclick=()=>action(async()=>{const payload=input();review=await api(apiUrl()+'/preview',{method:'POST',body:JSON.stringify(payload)});staged=payload;key=identity();show(review);state.textContent='계산에 연결되는 항목과 미적용 항목을 확인하세요. 아직 저장하지 않았습니다.';});
  save.onclick=()=>action(async()=>{if(!review||key!==identity())throw Error('현재 입력으로 다시 미리보기 하세요.');const r=await api(apiUrl(),{method:'POST',body:JSON.stringify(input())});project=r.project;window.siteRealRules.unsaved=false;review=null;staged=null;show(r.rules);for(const name of ['siteEvaluation','siteSearch','siteParking','siteIntegration','siteExport','sitePlanning'])window[name]?.invalidate();$('save-state').textContent=`계산조건 저장 · v${project.revision}`;state.textContent='검토 조건을 저장했습니다. 새 배치 검사부터 적용하며 이전 결과는 다시 검사해야 합니다.';window.siteWorkspace?.schedule();});
  window.siteRealRules={busy:false,unsaved:false,reset,load,syncControls};syncControls();
})();
