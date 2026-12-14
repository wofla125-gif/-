'use strict';
(() => {
  let epoch=0,contexts=[],versions=[],plans=[],result=null,current=false,lastAutoInput=null;
  const el=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const note=(text,error=false)=>{$('integration-message').textContent=text;$('integration-message').classList.toggle('error',error);};
  const fmt=v=>v==null?'미정':String(v);
  const url=()=>`/api/projects/${project.id}/integration`;
  const transfer=document.createElement('section');transfer.id='integration-transfer';
  const planSelect=document.createElement('select');planSelect.id='integration-source-plan';
  const thickness=document.createElement('input');thickness.id='integration-bottom-thickness';thickness.type='number';thickness.min='0.001';thickness.max='3';thickness.step='any';thickness.placeholder='두께 입력';
  const planLabel=el('label','저장한 주차안');planLabel.htmlFor=planSelect.id;
  const thicknessLabel=el('label','바닥 슬래브 기획 두께(m)');thicknessLabel.htmlFor=thickness.id;
  const availability=el('p','');availability.className='hint';
  const transferButton=el('button','이 주차안의 지상 연결 검토');transferButton.id='integration-from-parking';transferButton.type='button';
  transfer.append(el('h3','저장 주차안 이어서 검토'),el('p','주차 구획·램프를 유지하고 연결 입력을 자동 작성합니다. 개구·코어 예약은 기획 제안이며 두께의 구조 적합성은 별도 검토가 필요합니다.'),planLabel,planSelect,thicknessLabel,thickness,transferButton,availability);
  $('integration-message').after(transfer);
  function syncControls(){const locked=editorLocked()||!project||dirty;
    availability.textContent=!status?.automatic_integration_version?'이 기능은 서버를 정상 종료하고 다시 시작한 뒤 사용할 수 있습니다.':!plans.some(r=>r.is_current)?'주차 대안을 검사하고 저장하면 이어서 검토할 수 있습니다.':'';
    transferButton.disabled=locked||!status?.automatic_integration_version||!plans.some(r=>r.is_current&&r.plan.id===planSelect.value)||!thickness.validity.valid||!(Number(thickness.value)>0);
    $('integration-example').disabled=locked||project?.data_class!=='SYNTHETIC_TEST'||!contexts.some(c=>c.is_current&&c.context.id===$('integration-base').value);
    $('integration-preview').disabled=locked||!$('integration-editor').value;
    $('integration-save').disabled=locked||!current||!result;
  }
  function clear(){result=null;current=false;for(const id of ['integration-ledger','integration-checks','integration-feedback','integration-floor-checks','integration-svg','integration-section'])$(id).replaceChildren();$('integration-floor').replaceChildren();$('integration-stall').replaceChildren();$('integration-state').textContent='재검사 필요';syncControls();}
  function invalidate(){epoch++;clear();$('integration-state').textContent='입력 변경 · 다시 확인 필요';}
  function reset(){epoch++;lastAutoInput=null;contexts=[];versions=[];plans=[];planSelect.replaceChildren(new Option('저장한 현재 주차안 없음',''));thickness.value='';window.siteIntegration.unsaved=false;$('integration-editor').value='';$('integration-file').value='';$('integration-base').replaceChildren(new Option('저장한 지하 입력 없음',''));$('integration-history').replaceChildren(new Option('저장한 통합 버전 없음',''));clear();note('지상 선택과 단층 지하 입력을 먼저 고정하세요.');}
  function history(){const selected=$('integration-history').value;$('integration-history').replaceChildren(new Option('통합 버전 선택',''),...versions.map(v=>new Option(`v${v.integration.version} · 연결 모델 ${v.integration.evaluation.ledger.connected_model_verified_count}면 · ${v.is_current?'현재 입력':'이전 입력'}`,v.integration.id)));$('integration-history').value=selected;}
  async function load(p){if(!p)return;const token=++epoch;const [cs,vs,ps]=await Promise.all([api(`/api/projects/${p.id}/parking/contexts`),api(`/api/projects/${p.id}/integration/versions`),api(`/api/projects/${p.id}/parking/plans`)]);if(token!==epoch||project?.id!==p.id)return;contexts=cs;versions=vs;plans=ps;const planId=planSelect.value;planSelect.replaceChildren(new Option('저장한 현재 주차안 선택',''),...ps.filter(r=>r.is_current).map(r=>new Option(`주차 v${r.plan.version} · 모델 ${r.plan.evaluation.ledger.model_verified_stall_count}면`,r.plan.id)));planSelect.value=ps.some(r=>r.is_current&&r.plan.id===planId)?planId:(ps.find(r=>r.is_current)?.plan.id||'');const selected=$('integration-base').value;$('integration-base').replaceChildren(new Option('기준 지하 입력 선택',''),...cs.map(c=>new Option(`v${c.context.version} · ${c.context.name} · ${c.is_current?'현재 선택':'이전 선택'}`,c.context.id)));$('integration-base').value=selected;history();if(result&&!vs.some(v=>v.is_current&&v.integration.evaluation.selected_layout.sha256===result.selected_layout.sha256))current=false;syncControls();}
  async function act(fn){if(editorLocked()||!project||dirty)return;window.siteIntegration.busy=true;lockEditor();try{await fn();}catch(e){current=false;note(e.message,true);}finally{window.siteIntegration.busy=false;lockEditor();}}
  function table(id,headers,rows){const t=el('table',''),h=el('tr','');headers.forEach(s=>h.append(el('th',s)));t.append(h);for(const row of rows){const tr=el('tr','');row.forEach(v=>tr.append(el('td',fmt(v))));t.append(tr);}$(id).replaceChildren(t);}
  function render(r,isCurrent=true){result=r;current=isCurrent;$('integration-base').value=r.base_context.id;const l=r.ledger;$('integration-state').textContent=`${isCurrent?'현재':'이전'} 입력 · ${r.status==='FAIL'?'조건 미달':'조건부 검토'} · 연결 모델 ${l.connected_model_verified_count}면 · 실제 공급 미정`;
    $('integration-ledger').replaceChildren();for(const [label,v] of [['등록 지하층',l.registered_levels],['원시 구획',l.raw_stall_count],['층내 검사 통과',l.local_model_verified_count],['지상 연결 모델 유효',l.connected_model_verified_count],['계산 요구',l.test_required],['부족',l.test_shortage],['실제 법정 공급',l.actual_valid_capacity],['확정 굴착량 ㎥',l.excavation_volume_m3]]){const d=el('div','');d.append(el('span',label),el('strong',fmt(v)));$('integration-ledger').append(d);}
    table('integration-checks',['검사','판정','사유'],[...r.checks.map(c=>[c.rule_id+' / '+c.object_ids.join(', '),c.status,c.reason]),...r.ledger.quotas.map(q=>[q.kind,q.status,`시험 요구 ${q.required} / 연결 모델 ${q.provided}`]),...r.structural_mismatches.map(m=>[m.upper_level+' → '+m.lower_level,m.status,m.reason])]);
    $('integration-feedback').replaceChildren(...r.feedback.map(f=>el('p',f.message)),el('p',`고정 지상 v${r.selected_layout.version} · ${r.selected_layout.sha256}`),...r.unknown_reasons.map(s=>el('p',s)),el('p','구조 안전 미평가 · 실제 법규 미정 · 수직 코어는 예약 공간과 출입점만 검사합니다.'));
    $('integration-floor').replaceChildren(...r.levels.map(f=>new Option(`${f.id} · z=${f.floor_z_m}m · 연결 ${f.connected_model_verified_count}면`,f.id)));floorChanged();syncControls();
  }
  function floorChanged(){const f=result?.levels.find(f=>f.id===$('integration-floor').value);$('integration-stall').replaceChildren(new Option('전체 구획',''),...(f?.evaluation.stalls||[]).map(s=>new Option(`${s.id} · ${s.integration_status}`,s.id)));draw();}
  function draw(){const svg=$('integration-svg'),section=$('integration-section');svg.replaceChildren();section.replaceChildren();if(!result)return;const f=result.levels.find(f=>f.id===$('integration-floor').value);if(!f)return;
    const ns='http://www.w3.org/2000/svg';let bounds=[Infinity,Infinity,-Infinity,-Infinity];
    function path(g,color,id,stroke='#74847a'){if(!g)return;const n=document.createElementNS(ns,'path'),ps=g.type==='Polygon'?[g.coordinates]:g.coordinates;n.setAttribute('d',ps.map(p=>p.map(r=>'M'+r.map(([x,y])=>{bounds=[Math.min(bounds[0],x),Math.min(bounds[1],y),Math.max(bounds[2],x),Math.max(bounds[3],y)];return `${x},${-y}`;}).join('L')+'Z').join('')).join(''));for(const [k,v]of Object.entries({fill:color,stroke,'stroke-width':1,'fill-rule':'evenodd','vector-effect':'non-scaling-stroke'}))n.setAttribute(k,v);n.dataset.id=id;n.append(el('title',id));svg.append(n);return n;}
    const e=f.evaluation;path(e.display.envelope,'#f5f7f2','envelope');for(const a of e.display.aisles)path(a.geometry,'#dfe5e7',a.id);path(e.display.walkway,'#c4dce8','walkway');for(const c of e.display.cores)path(c.geometry,'#d6b475',c.id);for(const o of result.slabs.find(s=>s.level_id===f.id).openings)path(o.geometry,'#fff',o.id,'#a56b5f');for(const s of f.structure.reservations)path(s.geometry,'#788786',s.id);for(const r of result.ramps)path(r.geometry,'none',r.id,r.status==='PASS'?'#6d91ac':'#c15648');
    for(const s of e.stalls){const n=path(s.geometry,{PASS:'#a9cdb6',FAIL:'#e6b8b3',UNKNOWN:'#ead8a6'}[s.integration_status],s.id);n.onclick=()=>{$('integration-stall').value=s.id;draw();};}
    const selected=e.stalls.find(s=>s.id===$('integration-stall').value);if(selected)for(const m of selected.motion)path(m.sweep,'none',m.kind,m.kind==='ENTRY_PARK'?'#186ba2':'#a56125');
    const [x,y,X,Y]=bounds;svg.setAttribute('viewBox',`${x-5} ${-Y-5} ${X-x+10} ${Y-y+10}`);
    table('integration-floor-checks',['구획','통합 판정','제외·미정 사유'],(selected?[selected]:e.stalls).map(s=>[s.id,s.integration_status,[...s.integration_reasons,...s.checks.filter(c=>c.status!=='PASS').map(c=>c.rule_id+': '+c.reason)].join(' / ')||'표시한 모델의 검사 통과']));
    // Exact input x/z projected section; vertical display scale is explicit, not a 3D solid model.
    const rampPoints=result.ramps.flatMap(r=>r.centerline),xs=rampPoints.map(p=>p[0]),zs=rampPoints.map(p=>p[2]);
    const x0=xs.length?Math.min(...xs):x,x1=xs.length?Math.max(...xs):X,zTop=zs.length?Math.max(...zs):0;
    const span=Math.max(x1-x0,1),sectionPad=span*.025;
    section.setAttribute('viewBox',`${x0-sectionPad} ${-zTop*10-15} ${span+sectionPad*2} ${result.input.maximum_excavation_depth_m*10+35}`);
    function line(points,id,color){const n=document.createElementNS(ns,'polyline');n.setAttribute('points',points.map(([x,z])=>`${x},${-z*10}`).join(' '));n.setAttribute('fill','none');n.setAttribute('stroke',color);n.setAttribute('stroke-width','2');n.dataset.id=id;n.append(el('title',id));section.append(n);}
    for(const level of result.levels)line([[x0,level.floor_z_m],[x1,level.floor_z_m]],level.id,'#acb7ac');
    for(const slab of result.slabs)line([[x0,slab.z_bottom_m],[x1,slab.z_bottom_m]],slab.id,'#d8dcd7');
    for(const ramp of result.ramps)line(ramp.centerline.map(p=>[p[0],p[2]]),ramp.id,ramp.status==='PASS'?'#2f7c81':'#c15648');
  }
  window.siteIntegration={busy:false,unsaved:false,reset,load,invalidate,syncControls};
  planSelect.onchange=()=>{if(result)clear();syncControls();};thickness.oninput=()=>{if(result)clear();syncControls();};
  transferButton.onclick=()=>act(async()=>{const saved=plans.find(r=>r.is_current&&r.plan.id===planSelect.value);if(!saved)throw Error('현재 고정 지상의 저장 주차안을 선택하세요.');
    if(window.siteIntegration.unsaved&&$('integration-editor').value!==lastAutoInput&&!window.confirm('편집한 통합 입력을 저장 주차안으로 다시 작성할까요?'))return;
    const response=await api(url()+'/from-parking-plan',{method:'POST',body:JSON.stringify({expected_revision:project.revision,parking_plan_id:saved.plan.id,parking_plan_sha256:saved.plan.sha256,bottom_slab_thickness_m:Number(thickness.value)})});
    lastAutoInput=JSON.stringify(response.input,null,2);$('integration-editor').value=lastAutoInput;window.siteIntegration.unsaved=true;render(response.evaluation);
    note('저장 주차안의 구획·램프를 유지해 연결을 검사했습니다. 실패·부족도 표시하며, 통합 버전 저장을 눌러 기록할 수 있습니다.');});
  $('integration-example').onclick=()=>act(async()=>{const c=contexts.find(c=>c.context.id===$('integration-base').value)?.context;if(!c)throw Error('기준 지하 입력을 선택하세요.');const r=await api(url()+`/test-example?context_id=${c.id}&context_sha256=${c.sha256}`);$('integration-editor').value=JSON.stringify(r,null,2);window.siteIntegration.unsaved=true;clear();note('독자 작성 2층 시험 입력을 읽었습니다. 기존 차량·규칙은 그대로 적용합니다.');});
  $('integration-base').onchange=()=>{clear();syncControls();};
  $('integration-editor').oninput=()=>{window.siteIntegration.unsaved=true;clear();};
  $('integration-file').onchange=async()=>{if(editorLocked())return;const token=++epoch;try{const file=$('integration-file').files[0];if(!file)return;if(file.size>2_000_000)throw Error('입력은 2MB 이하로 준비하세요.');const raw=JSON.parse(await file.text());if(token!==epoch)return;$('integration-editor').value=JSON.stringify(raw,null,2);window.siteIntegration.unsaved=true;clear();note('통합 입력을 읽었습니다. 재검사해 주세요.');}catch(e){note(e.message,true);}};
  const input=()=>({...JSON.parse($('integration-editor').value),expected_revision:project.revision});
  $('integration-preview').onclick=()=>act(async()=>{render(await api(url()+'/preview',{method:'POST',body:JSON.stringify(input())}));note('층별 후보와 지상 연결을 독립 재검사했습니다.');});
  $('integration-save').onclick=()=>act(async()=>{const r=await api(url()+'/versions',{method:'POST',body:JSON.stringify(input())});project=r.project;window.siteExport?.invalidate();await window.siteExport?.load(project);versions.unshift(r);history();$('integration-history').value=r.integration.id;window.siteIntegration.unsaved=false;render(r.integration.evaluation);await window.sitePlanning?.load(project);note(`통합 v${r.integration.version}을 불변 저장했습니다. 지상 선택은 그대로입니다.`);$('save-state').textContent=`저장 완료 · v${project.revision} · 지상·지하 통합`;});
  $('integration-history').onchange=()=>{if(editorLocked())return;const v=versions.find(v=>v.integration.id===$('integration-history').value);if(!v)return;$('integration-editor').value=JSON.stringify(v.integration.evaluation.input,null,2);window.siteIntegration.unsaved=false;render(v.integration.evaluation,v.is_current);note(v.is_current?'저장한 통합 버전을 열었습니다.':'이전 입력 기록입니다. 현재 지상 선택을 기준으로 새 버전을 검사하세요.');};
  $('integration-floor').onchange=floorChanged;$('integration-stall').onchange=draw;reset();syncControls();
})();
