'use strict';
const $ = id => document.getElementById(id);
let project = null, selected = new Set(), dirty = false, map, tiles, parcelLayer, marker;
let features = new Map(), selectedFeatures = new Map(), status, searchPage = 1, searchTerm = '', searchCategory = 'ROAD';
let parcelPoint = null, parcelPage = 1, requestEpoch = 0, parcelEpoch = 0;
let saving = false, opening = false, searching = false;
let connectionLost = true, reconnecting = false;
let addressEdited = false;
function hasUnsavedChanges() { return dirty || Boolean(window.siteRealRules?.unsaved) || Boolean(window.siteRegulations?.unsaved) || Boolean(window.siteLibrary?.unsaved) || Boolean(window.siteEvaluation?.unsaved) || Boolean(window.siteSearch?.unsaved) || Boolean(window.siteParking?.unsaved) || Boolean(window.siteIntegration?.unsaved); }
function editorLocked() { return connectionLost || saving || opening || Boolean(window.siteWorkspace?.busy) || Boolean(window.sitePlanning?.busy) || Boolean(window.siteReference?.busy) || Boolean(window.siteBoundary?.busy) || Boolean(window.siteRealRules?.busy) || Boolean(window.siteRegulations?.busy) || Boolean(window.siteLibrary?.busy) || Boolean(window.siteEvaluation?.busy) || Boolean(window.siteSearch?.busy) || Boolean(window.siteParking?.busy) || Boolean(window.siteIntegration?.busy) || Boolean(window.siteExport?.busy); }
function lockEditor() {
  const locked = editorLocked();
  document.querySelectorAll('.controls input,.controls select,.controls textarea,.controls button,.boundary-panel input,.boundary-panel select,.boundary-panel button,.legal-panel input,.legal-panel select,.legal-panel button,.library-panel input,.library-panel select,.library-panel textarea,.library-panel button,.evaluation-panel input,.evaluation-panel select,.evaluation-panel textarea,.evaluation-panel button,.layout-search-panel input,.layout-search-panel select,.layout-search-panel textarea,.layout-search-panel button,.parking-panel input,.parking-panel select,.parking-panel textarea,.parking-panel button').forEach(e => { e.disabled = locked; });
  $('search').disabled = locked || searching;
  window.siteBoundary?.syncControls();
  window.siteRealRules?.syncControls();window.siteRegulations?.syncControls();
  window.siteParcelLaws?.syncControls();
  window.siteLibrary?.syncControls();
  window.siteEvaluation?.syncControls();
  window.siteSearch?.syncControls();
  window.siteParking?.syncControls();window.siteIntegration?.syncControls();window.siteExport?.syncControls();window.siteWorkflow?.syncControls();
  window.siteReference?.syncControls();window.sitePlanning?.syncControls();
  $('reconnect').disabled = reconnecting;
  renderMixSummary(project);
  window.siteReview?.schedule();
  window.siteWorkspace?.schedule();
}
function message(text, error = false) { $('message').textContent = text; $('message').classList.toggle('error', error); }
function renderMixSummary(p) {
  const label=$('summary-mix-label'),value=$('summary-mix'),reason=$('summary-mix-reason');
  if(!label||!value||!reason)return;
  const brief=p?.planning_brief;
  if(!brief){label.textContent='초기 구성 선호';value.textContent='59형 30% · 84형 70%';reason.textContent='대지별 계획 조건에 따라 조정';return;}
  const current=brief.is_current!==false&&brief.status==='CONDITIONAL',effective=brief.effective;
  label.textContent=current?'현재 계획 구성':'이전 입력의 계획 구성';
  value.textContent=effective.mix_policy==='UNCONSTRAINED'?'허용 주택형 조합 탐색':Object.entries(effective.mix_targets||{}).map(([k,v])=>`${k}형 ${v}%`).join(' · ')||'구성 조건 미정';
  reason.textContent=!current?'입력 변경 · 계획 재분석 필요':hasUnsavedChanges()?'편집 중 · 저장 후 계획 조건 확인':effective.mix_policy==='UNCONSTRAINED'?'조건부 기획 · 고정 비율 없음':'조건부 기획 · 세대수 기준';
}
function serverUnavailable() {
  connectionLost = true;
  $('connection').textContent = status?.desktop_accounts ? '앱 연결이 끊겼습니다. 규모검토 프로그램을 다시 실행해 주세요.' : '로컬 앱 서버 연결이 끊겼습니다. 시작.cmd 실행창을 열어 둔 뒤 아래 버튼으로 다시 연결하세요.';
  $('connection').classList.remove('ready');
  lockEditor();
}
async function api(url, options = {}) {
  let r;
  try { r = await fetch(url, { cache: 'no-store', ...options, headers: { 'Content-Type': 'application/json', ...(options.headers || {}) } }); }
  catch(e) { if(e.name==='AbortError')throw e;serverUnavailable(); throw new Error(status?.desktop_accounts ? '앱에 연결할 수 없습니다. 규모검토 프로그램을 다시 실행해 주세요. 저장 요청은 자동으로 반복하지 않습니다.' : '로컬 앱 서버에 연결할 수 없습니다. 시작.cmd 실행창을 유지하고 ‘서버 다시 연결’을 누르세요. 저장 요청은 자동으로 반복하지 않습니다.'); }
  let body;
  try { body = await r.json(); }
  catch(e) { if(e.name==='AbortError')throw e;throw new Error(r.ok ? '서버 응답 형식을 확인하지 못했습니다. 다시 조회해 주세요.' : `앱 내부 요청 오류(HTTP ${r.status})입니다. API 키 오류와 구분하여 앱을 점검해 주세요.`); }
  if (!r.ok) throw new Error(body.message || '요청을 처리하지 못했습니다. 다시 시도하세요.');
  return body;
}
let lastTileErrorCheck = 0;
async function explainTileError(event) {
  if(connectionLost || Date.now()-lastTileErrorCheck<10000)return;
  lastTileErrorCheck=Date.now();
  try {
    const url=new URL(event.tile.src,location.href);
    if(url.origin!==location.origin)return;
    const response=await fetch(url.href,{cache:'no-store'});
    if(response.ok)return;
    const body=await response.json().catch(()=>({}));
    message(body.message || `배경지도 요청 중 앱 오류(HTTP ${response.status})가 발생했습니다.`,true);
  } catch { message('배경지도 요청에 연결하지 못했습니다. 앱 연결 상태를 확인하세요.',true); }
}
function enableBackgroundMap(reload=false) {
  if (tiles && (reload || !status?.provider_configured)) { tiles.remove(); tiles=null; }
  if (!map || !status?.provider_configured || tiles) return;
  tiles = L.tileLayer('/api/map/tiles/{z}/{x}/{y}.png', { minZoom:6, maxZoom:19, attribution:'© 국토교통부 · VWorld' }).addTo(map);
  tiles.on('tileload', () => { $('map-empty').hidden = true; });
  tiles.on('tileerror', explainTileError);
}
async function connectServer() {
  if (reconnecting) return;
  reconnecting = true; lockEditor();
  try {
    status = await api('/api/status'); connectionLost = false;
    await window.siteDesktopAccounts?.configure(status);
    $('connection').textContent = status.provider_configured ? '앱 서버 연결됨 · 인증키 설정됨. 배경지도를 불러옵니다.' : status.desktop_accounts ? '브이월드 키 미설정 · 계정 선택 → 지도·법규 API 설정에서 인증키를 입력하세요.' : '앱 서버 연결됨 · 브이월드 키 미설정. 시작.cmd의 키 입력창에서 키를 넣고 다시 실행하세요.';
    $('connection').classList.toggle('ready',status.provider_configured);
    await refreshProjects(project?.id); enableBackgroundMap(true);window.siteParcelMap?.schedule();window.siteParcelLaws?.reconnect();
    message(hasUnsavedChanges() ? '서버에 다시 연결했습니다. 저장하지 않은 편집 내용은 유지했습니다.' : '앱 서버에 연결했습니다. 검토 프로젝트를 열거나 주소를 검색하세요.');
  } catch(e) { message(e.message,true); }
  finally { reconnecting = false; lockEditor(); }
}
function markDirty(event) { dirty = true; renderMixSummary(project); window.sitePlanning?.invalidate(); $('save-state').textContent = '저장하지 않은 변경 내용이 있습니다.'; if(!event||event.target?.id==='address')window.siteBoundary?.clearScope();window.siteBoundary?.invalidate();window.siteRegulations?.invalidate();window.siteLibrary?.invalidate();window.siteEvaluation?.invalidate();window.siteSearch?.invalidate();window.siteParking?.invalidate();window.siteIntegration?.invalidate();window.siteExport?.invalidate();window.siteWorkflow?.invalidate(); }
function renderSelection() {
  window.siteParcelLaws?.updateSelection([...selected]);
  $('selection-count').textContent = selected.size;
  $('selected').replaceChildren();
  for (const pnu of selected) {
    const li = document.createElement('li'), text = document.createElement('span'), remove = document.createElement('button');
    text.textContent = features.get(pnu)?.properties.label || selectedFeatures.get(pnu)?.properties.label || pnu;
    remove.textContent = '×'; remove.ariaLabel = `필지 ${pnu} 제외`; remove.disabled = editorLocked();
    remove.onclick = () => { if(editorLocked())return; selected.delete(pnu); selectedFeatures.delete(pnu); markDirty(); renderSelection(); renderParcels(); };
    li.append(text, remove); $('selected').append(li);
  }
}
function toggleParcel(pnu) { if (editorLocked()) return; if (selected.has(pnu)) {selected.delete(pnu);selectedFeatures.delete(pnu);} else { if (selected.size >= 100) { message('한 프로젝트에서 최대 100개 필지를 선택할 수 있습니다.', true); return; } selected.add(pnu); if(features.has(pnu))selectedFeatures.set(pnu,structuredClone(features.get(pnu))); } markDirty(); renderSelection(); renderParcels(); }
function renderParcels() {
  if (!parcelLayer) return;
  parcelLayer.clearLayers();
  const visible=new Map([...selectedFeatures,...features]);
  parcelLayer.addData({type:'FeatureCollection', features:[...visible.values()]});
  window.siteParcelMap?.labels();
}
function resetTransient() {
  searchTerm=''; searchPage=1;
  window.siteParcelLaws?.reset();
  window.siteReference?.reset();window.sitePlanning?.reset();
  window.siteParcelMap?.reset();
  requestEpoch++; parcelEpoch++; features.clear(); selectedFeatures.clear(); parcelPoint = null;
  window.siteBoundary?.reset();
  window.siteRealRules?.reset();window.siteRegulations?.reset();
  window.siteLibrary?.reset();
  window.siteEvaluation?.reset();
  window.siteSearch?.reset();window.siteParking?.reset();window.siteIntegration?.reset();window.siteExport?.reset();window.siteWorkflow?.reset();
  $('search-results').replaceChildren(); $('search-pages').replaceChildren(); $('parcel-pages').replaceChildren();
  $('map-empty').hidden = false;
  if (marker) { marker.remove(); marker = null; }
  if (tiles) { tiles.remove(); tiles = null; }
  if (map) map.setView([36.5, 127.8], 7);
  enableBackgroundMap();
  renderParcels();
}
function pager(container, page, pages, load) {
  container.replaceChildren(); if (pages <= 1) return;
  const prev = document.createElement('button'), next = document.createElement('button'), label = document.createElement('span');
  prev.textContent = '이전'; prev.disabled = page <= 1; prev.onclick = () => load(page-1);
  next.textContent = '다음'; next.disabled = page >= pages; next.onclick = () => load(page+1);
  label.textContent = `${page} / ${pages}`; container.append(prev, label, next);
}
async function loadSearch(page = 1) {
  const epoch = ++requestEpoch;
  searching = true; lockEditor(); $('search-results').replaceChildren(); $('search-pages').replaceChildren();
  message('주소 후보를 조회하고 있습니다.');
  try {
    const data = await api(`/api/search?q=${encodeURIComponent(searchTerm)}&category=${searchCategory}&page=${page}`);
    if (epoch !== requestEpoch) return;
    searchPage = page;
    if (data.status === 'NOT_FOUND') { message('주소 조회 결과가 없습니다. 주소와 검색 종류를 확인한 후 다시 검색하세요.'); return; }
    message(`${data.total}개의 주소 후보가 있습니다. 일치하는 주소를 선택해 위치를 확인하세요.`);
    for (const c of data.candidates) {
      const button = document.createElement('button'), small = document.createElement('small');
      button.className = 'candidate'; button.textContent = c.road || c.parcel; small.textContent = c.parcel;
      button.append(small); button.onclick = () => locate(c.point); $('search-results').append(button);
    }
    pager($('search-pages'), page, data.pages, loadSearch);
  } catch (e) { if (epoch === requestEpoch) message(e.message, true); }
  finally { searching = false; lockEditor(); }
}
function locate(point) {
  if (!map) { message('지도 라이브러리를 불러오지 못했습니다. 설치 상태를 확인하세요.', true); return; }
  $('map-empty').hidden = true;
  enableBackgroundMap();
  map.setView([point[1],point[0]],18);
  if (marker) marker.remove();
  marker = L.circleMarker([point[1],point[0]],{radius:5,color:'#173f37',fillOpacity:1}).addTo(map);
  if(window.siteParcelMap&&status?.parcel_viewport_version==='viewport-1')window.siteParcelMap.schedule();else loadParcels(point, 1, true);
}
async function loadParcels(point, page = 1, reset = false) {
  const epoch = ++parcelEpoch;
  if (reset) { features.clear(); $('parcel-pages').replaceChildren(); renderParcels(); renderSelection(); }
  message('주변 필지를 조회하고 있습니다.');
  try {
    const data = await api(`/api/parcels?lon=${point[0]}&lat=${point[1]}&page=${page}`);
    if (epoch !== parcelEpoch) return;
    parcelPoint = point; parcelPage = page;
    for (const f of data.collection.features) {f._acquired_on=new Date().toISOString().slice(0,10);features.set(f.properties.pnu, f);if(selected.has(f.properties.pnu))selectedFeatures.set(f.properties.pnu,structuredClone(f));}
    renderParcels(); renderSelection();
    message(data.status === 'NOT_FOUND' ? '이 위치에 조회된 필지가 없습니다. 지도에서 다른 위치를 선택하거나 다시 시도하세요.' : `주변 필지 ${data.total}건 중 ${features.size}건을 표시합니다. 사업에 포함할 필지를 클릭하세요.`);
    pager($('parcel-pages'), page, data.pages, p => loadParcels(point, p));
  } catch(e) { if (epoch === parcelEpoch) message(e.message, true); }
}
async function refreshProjects(id) {
  const rows = await api('/api/projects'); $('projects').replaceChildren(new Option('새 프로젝트',''));
  for (const p of rows) $('projects').append(new Option(p.name, p.id));
  $('projects').value = id || '';
}
async function openProject(id) {
  if (editorLocked()) { $('projects').value = project?.id || ''; return; }
  opening = true; lockEditor();
  try {
    const loaded = id ? await api(`/api/projects/${id}`) : null;
    project = loaded; resetTransient(); selected = new Set(project?.site.selected_parcel_ids || []);
    $('name').value = project?.name || '새 대지 규모검토';
    $('address').value = selected.size ? '' : (project?.input_address || '');
    addressEdited = false;
    window.siteReference?.load(project);await window.sitePlanning?.load(project);
    if(project?.reference_conditions)$('category').value='PARCEL';
    dirty = false; renderSelection();
    await window.siteBoundary?.load(project);
    await window.siteRealRules?.load(project);await window.siteRegulations?.load(project); await window.siteLibrary?.load(project); await window.siteEvaluation?.load(project); await window.siteSearch?.load(project); await window.siteParking?.load(project);await window.siteIntegration?.load(project);await window.siteExport?.load(project);
    $('save-state').textContent = project ? `저장본 v${project.revision} · 선택 필지 초안` : '아직 저장하지 않았습니다.';
    if(!project||project.data_class==='REAL')window.siteWorkspace?.show(selected.size?'results':'site');
    message(project ? '저장한 필지 ID를 열었습니다. 도형·주소 위치는 다시 조회하세요.' : '새 프로젝트를 작성하고 저장하세요.');
  } catch(e) { $('projects').value = project?.id || ''; message(e.message,true); }
  finally { opening = false; lockEditor(); }
}
async function saveProject() {
  if (editorLocked()) return;
  saving = true; lockEditor();
  try {
    const previous=project?.site.selected_parcel_ids || [];
    const sameSelection=previous.length===selected.size && previous.every(pnu=>selected.has(pnu));
    const query=$('address').value.trim();
    const address=query || (!addressEdited && selected.size && sameSelection ? project?.input_address || '' : '');
    const values = {name:$('name').value.trim(), input_address:address, selected_parcel_ids:[...selected], planned_use:$('legal-use').value||null};
    if (!values.name) throw new Error('프로젝트 이름을 입력하세요.');
    if (!values.input_address && !selected.size) throw new Error('주소를 입력하거나 지도에서 필지를 선택하세요.');
    // Creation and initial selection are separate revisions; a failed selection save stays visibly dirty.
    if (!project) {
      const createInput = {...values};
      if (!status.supports_parcel_only_project) {
        if (!values.input_address) throw new Error('필지만 선택해 저장하려면 업데이트된 앱을 다시 실행하세요.');
        delete createInput.selected_parcel_ids;
      }
      project = await api('/api/projects',{method:'POST',body:JSON.stringify(createInput)});
    }
    project = await api(`/api/projects/${project.id}`,{method:'PUT',body:JSON.stringify({...values,expected_revision:project.revision,selected_parcel_ids:[...selected],project_scope_confirmed:$('scope-confirmed').checked})});
    window.siteReference?.load(project);await window.sitePlanning?.load(project);
    dirty = false; addressEdited = false; $('save-state').textContent = `저장 완료 · v${project.revision} · 사업경계 미확정`;
    await refreshProjects(project.id); await window.siteBoundary?.load(project); await window.siteRealRules?.load(project);await window.siteRegulations?.load(project); await window.siteLibrary?.load(project); await window.siteEvaluation?.load(project); await window.siteSearch?.load(project); await window.siteParking?.load(project);await window.siteIntegration?.load(project);await window.siteExport?.load(project); message('프로젝트와 선택 필지 초안을 저장했습니다. 아래에서 좌표·면적을 검토할 수 있습니다.');
  } catch(e) { dirty = true; $('save-state').textContent = '변경 내용을 저장하지 못했습니다.'; message(e.message,true); }
  finally { saving = false; lockEditor(); }
}
async function init() {
  $('address').value = '';
  if (window.L) {
    map = L.map('map',{minZoom:6,maxZoom:19}).setView([36.5,127.8],7);
    parcelLayer = L.geoJSON([], {style:f => ({color:selected.has(f.properties.pnu)?'#1b7352':'#819b8c',weight:2,fillColor:selected.has(f.properties.pnu)?'#338767':'#c3d3c6',fillOpacity:selected.has(f.properties.pnu)?.5:.2}),onEachFeature:(f,layer)=>{layer.bindTooltip(document.createTextNode(f.properties.label));layer.on('click',e=>{L.DomEvent.stopPropagation(e);toggleParcel(f.properties.pnu);});}}).addTo(map);
    map.on('click', e => { if(window.siteParcelMap&&status?.parcel_viewport_version==='viewport-1'){window.siteParcelMap.schedule();return;} if (status?.provider_configured) { $('map-empty').hidden = true; loadParcels([e.latlng.lng,e.latlng.lat],1,true); } else message('지도·필지 조회에 필요한 브이월드 인증키를 설정하세요.',true); });
  }
  await connectServer();
}
$('reconnect').onclick=connectServer;
$('address').addEventListener('input',()=>{addressEdited=true;});
$('search-form').onsubmit=e=>{e.preventDefault();searchTerm=$('address').value.trim();searchCategory=$('category').value;loadSearch();};
$('save').onclick=saveProject;
$('projects').onchange=()=>{if((dirty||window.siteRealRules?.unsaved||window.siteRegulations?.unsaved||window.siteLibrary?.unsaved || window.siteEvaluation?.unsaved || window.siteSearch?.unsaved || window.siteParking?.unsaved || window.siteIntegration?.unsaved)&&!window.confirm('저장하지 않은 변경 내용을 버리고 프로젝트를 열까요?')){$('projects').value=project?.id||'';return;}openProject($('projects').value);};
for(const id of ['name','address','legal-use']) $(id).addEventListener('input',markDirty);
$('add-pnu').onclick=()=>{const pnu=$('pnu').value.trim();if(!/^[0-9]{19}$/.test(pnu)){message('PNU는 숫자 19자리로 입력하세요.',true);return;}if(!selected.has(pnu))toggleParcel(pnu);$('pnu').value='';};
window.addEventListener('beforeunload',e=>{if(dirty||window.siteRealRules?.unsaved||window.siteRegulations?.unsaved||window.siteLibrary?.unsaved || window.siteEvaluation?.unsaved || window.siteSearch?.unsaved || window.siteParking?.unsaved || window.siteIntegration?.unsaved){e.preventDefault();e.returnValue='';}});
init();
