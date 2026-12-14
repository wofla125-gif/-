'use strict';
(() => {
  let imported = null, preview = null, layer = null, epoch = 0, snapshots = [];
  const labels = {GEOMETRY_REVIEWED:'기하 검토됨',CONDITIONAL_GEOMETRY:'공제 검토 필요',SCOPE_UNCONFIRMED:'사업범위 미확인',STALE:'입력 변경 · 재검토 필요',NOT_CREATED:'미확정'};
  const note = (text, error=false) => { $('boundary-message').textContent=text; $('boundary-message').classList.toggle('error',error); };
  const area = value => value == null ? '미정' : new Intl.NumberFormat('ko-KR',{maximumFractionDigits:2}).format(value)+' ㎡';
  function clearResult() { preview=null; $('area-ledger').replaceChildren(); $('boundary-warnings').replaceChildren(); if(layer){layer.remove();layer=null;} }
  function summary() {
    const site=project?.site, state=site?.boundary_status||'NOT_CREATED';
    $('summary-boundary').textContent=labels[state]||'미확정';
    $('summary-version').textContent=site?.boundary_version_id ? (site.boundary_is_current?'저장된 경계 버전':'과거 버전 보존 · 재검토 필요') : '선택 필지 검증 전';
    $('boundary-status').textContent=state==='NOT_CREATED'?'사업경계 미확정':labels[state]||'미확정';
  }
  function render(data, historical=false) {
    clearResult(); preview=historical?null:data;
    const rows=[['장부 필지 합계',data.areas.official_parcel_total_m2],['GIS 필지 합계',data.areas.gis_parcel_sum_m2],['GIS 합집합',data.areas.gis_union_m2],['중복 합산된 면적',data.areas.duplicate_counted_area_m2],['도로·제외 실제 공제',data.areas.excluded_within_parcels_m2],['기하 경계 면적',data.areas.boundary_m2],['법규 산정 대지면적',data.areas.regulatory_site_area_m2]];
    for(const [label,value] of rows){const row=document.createElement('div'),name=document.createElement('span'),number=document.createElement('strong');name.textContent=label;number.textContent=area(value);row.append(name,number);$('area-ledger').append(row);}
    for(const text of [...data.warnings,data.unknown_reasons.regulatory_site_area_m2]){const li=document.createElement('li');li.textContent=text;$('boundary-warnings').append(li);}
    $('retention-status').textContent=historical?'저장 버전':data.retention.can_persist?'보유 원자료 · 저장 가능':'일시 검토 · 도형 저장 불가';
    if(map){layer=L.geoJSON(data.display_geojson,{style:{color:'#b47825',weight:3,fillColor:'#cfac61',fillOpacity:.15}}).addTo(map);$('map-empty').hidden=true;map.fitBounds(layer.getBounds(),{padding:[25,25],maxZoom:18});}
    note(`${historical?'기록 열람 · ':''}${labels[data.status]} · ${data.calculation.crs} / m · ${data.geometry_policy.version}${data.version?' · v'+data.version:''}`);
    syncControls();
  }
  function syncControls() {
    const locked=editorLocked();
    $('preview-live').disabled=locked||!project||dirty;
    $('preview-file').disabled=locked||!project||dirty||!imported;
    $('save-boundary').disabled=locked||!preview?.retention.can_persist||dirty;
  }
  function reset(){epoch++;imported=null;snapshots=[];clearResult();$('boundary-file').value='';$('scope-confirmed').checked=false;$('boundary-history').replaceChildren(new Option('저장된 버전 없음',''));$('boundary-input-state').textContent='계산용 좌표계와 원본 단위는 자료에서 확인합니다.';$('retention-status').textContent='자료 준비 전';summary();}
  function invalidate(){epoch++;clearResult();note('입력 또는 사업범위 확인이 바뀌었습니다. 프로젝트 저장 후 경계를 다시 검토하세요.');syncControls();}
  async function load(p){
    const token=++epoch; summary();
    if(!p){syncControls();return;}
    $('scope-confirmed').checked=p.site.selection_status==='SCOPE_CONFIRMED';
    const rows=await api(`/api/projects/${p.id}/site/versions`);
    if(token!==epoch||project?.id!==p.id)return;
    snapshots=rows;$('boundary-history').replaceChildren(new Option('저장한 버전 선택',''));
    for(const row of rows)$('boundary-history').append(new Option(`v${row.version} · ${labels[row.status]} · ${row.created_at.slice(0,10)}`,row.id));
    const current=rows.find(v=>v.id===p.site.boundary_version_id);
    if(current){render(current,true);$('boundary-history').value=current.id;if(!p.site.boundary_is_current)note('이전 입력의 경계입니다. 선택 필지가 변경돼 새 검토가 필요합니다.',true);}
    syncControls();
  }
  function liveInput(){
    const ids=[...selected];if(!ids.length)throw new Error('사업에 포함할 필지를 선택하고 저장하세요.');
    if(ids.some(id=>!selectedFeatures.has(id)&&!features.has(id)))throw new Error('선택한 모든 필지의 도형을 지도에서 다시 조회하세요. 저장한 PNU만으로 도형을 만들지 않습니다.');
    const chosen=ids.map(pnu=>features.get(pnu)||selectedFeatures.get(pnu));
    if(chosen.some(f=>!f._acquired_on))throw new Error('취득일을 확인할 수 없는 필지는 다시 조회하세요.');
    return {coordinates:{format:'GEOJSON_WGS84',crs:'EPSG:4326',unit:'degree',axis_order:'xy'},sources:chosen.map(f=>({id:'vworld-'+f.properties.pnu,title:'연속지적도 일시 조회',provider:'VWorld',reference:'https://www.vworld.kr/dev/v4dv_2ddataguide2_s002.do?svcIde=cadastral',as_of:null,as_of_unknown_reason:'조회 응답에서 기준일 미확인',acquired_on:f._acquired_on,retention:'TRANSIENT_ONLY',rights_basis:'보관 조건 미확인으로 일시 기하 검토에만 사용',data_class:project.data_class||'REAL'})),parcels:ids.map((pnu,i)=>({id:pnu,pnu,source_id:'vworld-'+pnu,geometry:chosen[i].geometry})),exclusions:[],roads:[],surrounding:[],exclusions_status:'UNKNOWN',roads_status:'UNKNOWN',surrounding_status:'UNKNOWN'};
  }
  async function run(mode){
    if(editorLocked())return;
    if(!project||dirty){note('프로젝트와 필지 선택을 먼저 저장하세요.',true);return;}
    const token=++epoch, id=project.id;
    window.siteBoundary.busy=true;lockEditor();
    try{
      let input=mode==='live'?liveInput():structuredClone(imported);
      if(!input)throw new Error('보유 원자료를 먼저 불러오세요.');
      if(mode==='save'&&!preview?.retention.can_persist)throw new Error('일시 조회 자료는 경계 버전으로 저장할 수 없습니다.');
      input={...input,expected_revision:project.revision,project_scope_confirmed:$('scope-confirmed').checked,change_reason:$('boundary-reason').value.trim()};
      const result=await api(`/api/projects/${id}/site/${mode==='save'?'versions':'preview'}`,{method:'POST',body:JSON.stringify(input)});
      if(token!==epoch||project?.id!==id)return;
      if(mode==='save'){project=result.project;dirty=false;$('save-state').textContent=`저장 완료 · v${project.revision} · 경계 버전 보존`;await load(project);window.siteRegulations?.invalidate();window.siteIntegration?.invalidate();window.siteExport?.invalidate();await window.siteIntegration?.load(project);await window.siteExport?.load(project);note(`경계 v${result.boundary.version}를 저장했습니다. 법규 산정 면적과 적합성은 미확정입니다.`);}
      else{render(result);window.siteBoundary.previewKind=mode;}
    }catch(e){if(token===epoch)note(e.message,true);}
    finally{window.siteBoundary.busy=false;lockEditor();}
  }
  window.siteBoundary={busy:false,reset,invalidate,load,syncControls,liveInput,clearScope:()=>{$('scope-confirmed').checked=false;}};
  $('preview-live').onclick=()=>run('live');$('preview-file').onclick=()=>run('file');$('save-boundary').onclick=()=>run('save');
  $('scope-confirmed').onchange=event=>markDirty(event);$('boundary-reason').oninput=()=>invalidate();
  $('boundary-history').onchange=()=>{const snapshot=snapshots.find(v=>v.id===$('boundary-history').value);if(snapshot)render(snapshot,true);};
  $('boundary-file').onchange=async()=>{const token=++epoch;clearResult();imported=null;try{const file=$('boundary-file').files[0];if(!file)return;if(file.size>2_000_000)throw new Error('원자료 JSON은 2MB 이하로 준비하세요.');const input=JSON.parse(await file.text());if(token!==epoch)return;if(!input||!Array.isArray(input.parcels)||!input.coordinates)throw new Error('입력 형식 안내의 coordinates·sources·parcels 구조를 확인하세요.');imported=input;$('boundary-input-state').textContent=`${file.name} · 도형 ${input.parcels.length}개 · ${input.coordinates.crs} / ${input.coordinates.unit}`;note('자료를 불러왔습니다. 서버 검토 전에는 면적·보관 정책이 확정되지 않습니다.');}catch(e){note(e.message,true);}finally{syncControls();}};
  syncControls();
})();
