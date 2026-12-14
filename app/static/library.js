'use strict';
(() => {
  let epoch=0, versions=[], preview=null, shown=null, originalUrl=null, originalHash=null;
  const note=(text,error=false)=>{$('library-message').textContent=text;$('library-message').classList.toggle('error',error);};
  const el=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const clearPreview=()=>{preview=null;};
  const typeLabel=key=>/^[0-9.]+$/.test(key)?`${key}형`:key;
  const typeKeys=counts=>Object.keys(counts||{}).sort((a,b)=>a.localeCompare(b,'ko',{numeric:true}));
  const countSummary=counts=>counts?typeKeys(counts).map(key=>`${typeLabel(key)} ${counts[key]??'미정'}`).join(' / ')||'유형별 집계 없음':'유형별 집계 미정';
  const unitColor=kind=>{let hash=0;for(const c of kind)hash=(hash*31+c.charCodeAt(0))>>>0;return `hsl(${hash%360} 35% 76%)`;};
  function changed(){epoch++;window.siteLibrary.unsaved=true;clearPreview();note('입력이 변경됐습니다. 서버에서 다시 검토하세요.');syncControls();}
  function syncControls(){
    const locked=editorLocked(),brief=project?.planning_brief,current=brief&&brief.is_current===true;
    for(const id of ['template-preview','library-select','mix-check'])$(id).disabled=locked||!project||dirty;
    $('mix-check').disabled=locked||!project||dirty||Boolean(brief&&!current);
    $('template-save').disabled=locked||!project||dirty||!preview;
    document.querySelectorAll('.library-version input[type=checkbox]').forEach(e=>e.disabled=locked||e.dataset.ready!=='true');
    const policy=$('mix-policy'),tolerance=$('mix-tolerance'),details=policy.closest('details');
    if(details){details.querySelector('summary').textContent='대지별 주택형 구성 비교';const hint=details.querySelector('p.hint');if(hint)hint.textContent=brief?(current?'현재 대지의 계획조건으로 비교합니다. 아래 정책·허용오차는 계획조건에 고정되어 있습니다.':'계획조건이 이전 입력입니다. AI 계획 패널에서 새 조건을 만든 뒤 비교하세요.'):'계획조건이 없으므로 초기59/84 선호의 정수정책 비교입니다. 대지별 적용 계획조건 판정을 대신하지 않습니다.';}
    let active=policy.querySelector('option[data-planning]');
    if(brief){if(!active){active=new Option('','__PLANNING__');active.dataset.planning='true';policy.append(active);}const mode=brief.effective?.mix_policy;active.textContent=(current?'계획조건 적용: ':'재검토 필요: ')+(mode||'정책 미정');policy.value='__PLANNING__';tolerance.value=brief.effective?.mix_tolerance_percentage_points??'';}
    else if(active){active.remove();policy.value='';tolerance.value='';}
    policy.disabled=locked||!project||dirty||Boolean(brief);tolerance.disabled=locked||!project||dirty||Boolean(brief);
    policy.title=brief?'계획조건의 정책을 서버에서 적용합니다.':'초기 선호의 비교 정책';tolerance.title=brief?'계획조건의 허용오차를 서버에서 적용합니다.':'';
  }
  function clearOriginal(){if(originalUrl)URL.revokeObjectURL(originalUrl);originalUrl=null;originalHash=null;$('original-preview').replaceChildren();$('original-file').value='';$('original-hash').textContent='원도면은 서버에 전송·저장하지 않습니다. 파일 해시와 검토 기록만 연결합니다.';}
  function reset(){epoch++;versions=[];shown=null;preview=null;window.siteLibrary.unsaved=false;clearOriginal();$('template-editor').value='';$('template-reviewed').checked=false;$('template-reviewer').value='';$('template-review-date').value='';$('template-file').value='';for(const id of ['library-catalog','template-ledger','template-floors','template-missing','template-svg'])$(id).replaceChildren();$('template-plan').replaceChildren(new Option('평면 없음',''));$('template-history').replaceChildren(new Option('저장된 버전 없음',''));$('library-state').textContent='자료 준비 전';$('mix-policy').value='';$('mix-tolerance').value='';$('mix-result').textContent='초기 선호 구성 비교 · 대지별 적용 계획조건은 AI 계획 패널에서 확인';note('프로젝트를 열거나 저장한 뒤 보유 자료를 등록하세요.');}
  function invalidate(){epoch++;preview=null;note('프로젝트 입력을 먼저 저장한 뒤 주동을 검토하세요.');syncControls();}
  const svgNode=(tag,attrs)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,String(v));return n;};
  function draw(){
    $('template-svg').replaceChildren();const plan=shown?.plans.find(p=>p.id===$('template-plan').value);if(!plan)return;
    const polygons=g=>g.type==='Polygon'?[g.coordinates]:g.coordinates;
    const all=polygons(plan.display.outline).flat(2),xs=all.map(p=>p[0]),ys=all.map(p=>p[1]);
    const minx=Math.min(...xs),maxx=Math.max(...xs),miny=Math.min(...ys),maxy=Math.max(...ys),pad=Math.max(maxx-minx,maxy-miny)*.04||1;
    $('template-svg').setAttribute('viewBox',`${minx-pad} ${-maxy-pad} ${maxx-minx+pad*2} ${maxy-miny+pad*2}`);
    for(const f of [{geometry:plan.display.outline,kind:'OUTLINE',id:'외곽'},...plan.display.features]){
      const path=polygons(f.geometry).map(poly=>poly.map(ring=>'M'+ring.map(p=>`${p[0]},${-p[1]}`).join('L')+'Z').join('')).join('');
      const color={UNIT_59:'#85b89d',UNIT_84:'#a9c7dd',CORE:'#e6cc87',COMMON:'#eef0eb',SERVICE:'#c9b5d7',WALL:'#c2c7bf',OUTLINE:'none'}[f.kind]||(f.kind.startsWith('UNIT_')?unitColor(f.kind):'none');
      const node=svgNode('path',{d:path,fill:color,stroke:'#405d54','stroke-width':1,'vector-effect':'non-scaling-stroke','fill-rule':'evenodd'});node.append(el('title',f.id+' · '+f.kind));$('template-svg').append(node);
    }
    const raw=shown.input.plans.find(p=>p.id===plan.id);
    for(const c of raw.cores){for(const g of [c.stairs,...c.elevators].filter(Boolean)){const d=polygons(g).map(poly=>poly.map(ring=>'M'+ring.map(p=>`${p[0]},${-p[1]}`).join('L')+'Z').join('')).join('');$('template-svg').append(svgNode('path',{d,fill:'#fff8e8',stroke:'#8e702c','stroke-width':1,'vector-effect':'non-scaling-stroke'}));}}
    for(const f of raw.facades.filter(f=>f.kind!=='OPAQUE'))$('template-svg').append(svgNode('line',{x1:f.points[0][0],y1:-f.points[0][1],x2:f.points[1][0],y2:-f.points[1][1],stroke:'#176cad','stroke-width':3,'vector-effect':'non-scaling-stroke'}));
    for(const u of raw.units){if(u.access_path)$('template-svg').append(svgNode('polyline',{points:u.access_path.map(p=>`${p[0]},${-p[1]}`).join(' '),fill:'none',stroke:'#a05e67','stroke-width':1,'stroke-dasharray':'3 2','vector-effect':'non-scaling-stroke'}));if(u.entrance)$('template-svg').append(svgNode('circle',{cx:u.entrance[0],cy:-u.entrance[1],r:.12,fill:'#a0472a'}));}

  }
  function render(result,historical=false){
    shown=result;preview=historical?null:result;$('library-state').textContent=result.status==='OWNER_REVIEWED_GEOMETRY'?'기하 자료 검토됨 · 법규 미검증':'미완성 · 계산 사용 불가';
    $('template-plan').replaceChildren(...result.plans.map(p=>new Option(p.name,p.id)));$('template-plan').value=result.plans.find(p=>Object.values(p.unit_counts||{}).some(count=>Number(count)>0))?.id||result.plans[0].id;draw();
    const unitKeys=[...new Set([...typeKeys(result.totals.unit_counts),...result.floor_ledger.flatMap(f=>typeKeys(f.unit_counts))])].sort((a,b)=>a.localeCompare(b,'ko',{numeric:true}));
    $('template-ledger').replaceChildren();const values=[['전체 세대수',result.totals.unit_count],...typeKeys(result.totals.unit_counts).map(key=>[`${typeLabel(key)} 세대수`,result.totals.unit_counts[key]]),['전용 경계 기하 면적 합계',result.totals.known_exclusive_area_m2],['자료상 전용면적 합계',result.totals.declared_exclusive_area_m2],['법규상 연면적',null],['법정 용적률',null]];
    for(const [name,value]of values){const row=document.createElement('div');row.append(el('span',name),el('strong',value==null?'미정':new Intl.NumberFormat('ko-KR',{maximumFractionDigits:3}).format(value)));$('template-ledger').append(row);}
    const table=document.createElement('table'),header=document.createElement('tr');for(const s of ['층','용도','평면',...unitKeys.map(typeLabel),'기준고 / 층고 (m)'])header.append(el('th',s));table.append(header);
    for(const f of result.floor_ledger){const row=document.createElement('tr');for(const s of [f.floor_no,{RESIDENTIAL:'주거',PILOTIS:'필로티',ROOF:'옥탑',OTHER:'기타'}[f.kind],f.plan_id||'미정',...unitKeys.map(key=>f.unit_counts?(f.unit_counts[key]??0):'미정'),`${f.elevation_m??'미정'} / ${f.height_m??'미정'}`])row.append(el('td',s));table.append(row);}$('template-floors').replaceChildren(table);
    $('template-missing').replaceChildren(...result.missing.map(m=>el('li',m)));note(historical?`저장 주동 ${result.template_key} v${result.version} · ${result.data_class} · 원도면은 다시 선택해 대조하세요.`:`서버 검토 완료 · ${result.missing.length?'누락 항목이 있어 미완성입니다.':'기하 자료 검토됨. 법규·피난·구조·지하 연결은 별도 검토입니다.'}`);syncControls();
  }
  function catalog(){
    $('library-catalog').replaceChildren();const selectedIds=new Set(project?.library?.selected_version_ids||[]);
    for(const v of versions){const row=document.createElement('div');row.className='library-version';row.dataset.version=v.id;const check=document.createElement('input');check.type='checkbox';check.ariaLabel=`${v.template_key} 버전 ${v.version} 선택`;check.checked=selectedIds.has(v.id);check.disabled=!v.can_use_for_geometry_generation;check.dataset.ready=String(v.can_use_for_geometry_generation);const count=document.createElement('input');count.type='number';count.min='1';count.max='1000';count.step='1';count.value='1';count.ariaLabel=`${v.template_key} 버전 ${v.version} 동 수`;row.append(check,el('span',`${v.name} · v${v.version} · ${v.can_use_for_geometry_generation?'기하 검토됨':'미완성'} · ${v.data_class}`),count);$('library-catalog').append(row);}
    if(!versions.length)$('library-catalog').append(el('p','저장한 주동이 없습니다.'));
  }
  async function load(p){const token=++epoch;if(!p){syncControls();return;}const rows=await api(`/api/projects/${p.id}/library/versions`);if(token!==epoch||project?.id!==p.id)return;versions=rows;catalog();$('template-history').replaceChildren(new Option('저장한 주동 선택',''),...rows.map(r=>new Option(`${r.template_key} v${r.version} · ${r.name}`,r.id)));syncControls();}
  function input(){
    const data=JSON.parse($('template-editor').value);delete data.expected_revision;
    data.drawing_review=$('template-reviewed').checked?{status:'OWNER_REVIEWED',reviewer:$('template-reviewer').value.trim()||null,reviewed_on:$('template-review-date').value||null,original_sha256:originalHash,note:'사용자가 보유 원도면과 입력 형상·면적표를 직접 대조했다고 확인함'}:{status:'NOT_REVIEWED',note:'원도면 대조 검토 미완료'};
    return {...data,expected_revision:project.revision};
  }
  async function run(save){if(editorLocked()||!project||dirty)return;const token=++epoch,id=project.id;window.siteLibrary.busy=true;lockEditor();note('주동 형상·면적표·층별 원장을 검토하고 있습니다.');try{const result=await api(`/api/projects/${id}/library/${save?'versions':'preview'}`,{method:'POST',body:JSON.stringify(input())});if(token!==epoch||project?.id!==id)return;if(save){project=result.project;window.siteLibrary.unsaved=false;$('save-state').textContent=`저장 완료 · v${project.revision} · 주동 버전`;await load(project);render(result.template,true);$('template-history').value=result.template.id;}else render(result);}catch(e){if(token===epoch)note(e.message,true);}finally{window.siteLibrary.busy=false;lockEditor();}}
  async function select(){if(editorLocked()||!project||dirty)return;window.siteLibrary.busy=true;lockEditor();try{const ids=[...document.querySelectorAll('.library-version')].filter(r=>r.querySelector('input[type=checkbox]').checked).map(r=>r.dataset.version);project=await api(`/api/projects/${project.id}/library/selection`,{method:'PUT',body:JSON.stringify({expected_revision:project.revision,version_ids:ids})});note('선택한 주동 버전을 고정했습니다. 대지별 계획조건과 법규 적합성은 별도로 검사합니다.');$('save-state').textContent=`저장 완료 · v${project.revision} · 주동 선택`;await load(project);window.siteIntegration?.invalidate();window.siteExport?.invalidate();await window.siteIntegration?.load(project);await window.siteExport?.load(project);}catch(e){note(e.message,true);}finally{window.siteLibrary.busy=false;lockEditor();}}
  window.siteLibrary={busy:false,unsaved:false,reset,load,invalidate,syncControls};
  $('template-editor').oninput=changed;for(const id of ['template-reviewer','template-review-date','template-reviewed'])$(id).oninput=changed;
  $('template-file').onchange=async()=>{if(editorLocked())return;const token=++epoch;try{const file=$('template-file').files[0];if(!file)return;if(file.size>2_000_000)throw Error('주동 JSON은 2MB 이하로 준비하세요.');const value=JSON.parse(await file.text());if(token!==epoch)return;clearOriginal();$('template-reviewed').checked=false;$('template-editor').value=JSON.stringify(value,null,2);changed();note('보유 JSON을 읽었습니다. 원도면과 대조하고 서버에서 검토하세요.');}catch(e){note(e.message,true);}};
  $('original-file').onchange=async()=>{if(editorLocked())return;const file=$('original-file').files[0];epoch++;const token=epoch;clearPreview();originalHash=null;if(originalUrl)URL.revokeObjectURL(originalUrl);originalUrl=null;$('original-preview').replaceChildren();$('template-reviewed').checked=false;window.siteLibrary.unsaved=true;syncControls();try{if(!file)return;if(file.size>20_000_000)throw Error('대조용 원도면은 20MB 이하로 준비하세요.');const hash=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());if(token!==epoch)return;originalHash=[...new Uint8Array(hash)].map(v=>v.toString(16).padStart(2,'0')).join('');$('original-hash').textContent=`${file.name} · SHA-256 ${originalHash} · 파일은 일시 열람만 합니다.`;if(['image/png','image/jpeg','application/pdf'].includes(file.type)){originalUrl=URL.createObjectURL(file);const view=document.createElement(file.type==='application/pdf'?'iframe':'img');if(view.tagName==='IFRAME'){view.setAttribute('sandbox','');view.title='보유 원도면 일시 열람';}else view.alt='보유 원도면 대조';view.src=originalUrl;$('original-preview').append(view);}note('원도면 해시를 계산했습니다. 도형·면적표를 직접 대조한 후 검토 기록을 남기세요.');}catch(e){note(e.message,true);}};
  $('template-preview').onclick=()=>run(false);$('template-save').onclick=()=>run(true);$('library-select').onclick=select;$('template-plan').onchange=draw;
  $('template-history').onchange=()=>{const v=versions.find(r=>r.id===$('template-history').value);if(!v)return;if(window.siteLibrary.unsaved&&!confirm('저장하지 않은 주동 입력을 버리고 저장 버전을 열까요?'))return;epoch++;clearOriginal();$('template-reviewed').checked=false;$('template-editor').value=JSON.stringify(v.input,null,2);window.siteLibrary.unsaved=false;render(v,true);};
  $('mix-check').onclick=async()=>{if(editorLocked()||!project||dirty)return;const token=++epoch;window.siteLibrary.busy=true;lockEditor();try{const selections=[...document.querySelectorAll('.library-version')].filter(r=>r.querySelector('input[type=checkbox]').checked).map(r=>({version_id:r.dataset.version,count:Number(r.querySelector('input[type=number]').value)}));const result=await api(`/api/projects/${project.id}/library/mix-check`,{method:'POST',body:JSON.stringify({selections,policy:project.planning_brief?null:($('mix-policy').value||null),tolerance_percentage_points:project.planning_brief?null:($('mix-tolerance').value||null)})});if(token!==epoch)return;$('mix-result').textContent=`${{MATCH:'비교 조건 일치',MISMATCH:'구성 불일치',UNKNOWN:'미정'}[result.status]} · ${countSummary(result.unit_counts)} · ${(result.unknown_reasons||[]).join(' / ')} · ${result.planning_brief_id?(result.note||'현재 대지의 조건부 계획 구성 비교. 적합 판정은 독립 평가를 따릅니다.'):'초기59/84 선호의 정수정책 비교이며 대지별 적용 계획조건 판정은 아님'}`;}catch(e){$('mix-result').textContent=e.message;}finally{window.siteLibrary.busy=false;lockEditor();}};
  reset();syncControls();
})();
