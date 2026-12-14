'use strict';
(() => {
  let epoch=0,integrations=[],versions=[],shown=null,archive=null,inspection=null;
  const el=(tag,text)=>{const n=document.createElement(tag);n.textContent=text;return n;};
  const note=(s,error=false)=>{$('export-message').textContent=s;$('export-message').classList.toggle('error',error);};
  const url=()=>`/api/projects/${project.id}/exports`;
  function syncControls(){const locked=editorLocked()||dirty;
    $('export-create').disabled=locked||!project;
    $('export-download').disabled=locked||!shown||Boolean(shown.reinspection_reason)||(!shown.is_current&&shown.export.summary.scope==='CURRENT');
    $('export-resume-download').disabled=locked||!project;
    $('resume-inspect').disabled=locked||!archive||!$('resume-class').value;
    $('resume-restore').disabled=locked||!inspection;
  }
  function clear(){shown=null;for(const id of ['export-ledger','export-identity','export-unknown','export-files','export-failures'])$(id).replaceChildren();$('export-failures').hidden=true;for(const id of ['export-report','export-mass']){$(id).removeAttribute('src');$(id).hidden=true;}syncControls();}
  function invalidate(){epoch++;clear();$('export-state').textContent='입력 변경 · 새 검사 필요';}
  function reset(){epoch++;integrations=[];versions=[];archive=null;inspection=null;window.siteExport.unsaved=false;clear();$('export-integration').replaceChildren(new Option('지상/입력 상태만 출력',''));$('export-history').replaceChildren(new Option('출력 버전 없음',''));$('resume-file').value='';$('resume-class').value='';$('resume-info').replaceChildren();$('export-history-mode').checked=false;$('export-state').textContent='출력 준비';note('선택한 통합 버전을 검사해 기획 기록을 준비합니다.');}
  function histories(){const selected=$('export-integration').value;$('export-integration').replaceChildren(new Option('지상/입력 상태만 출력',''),...integrations.map(i=>new Option(`통합 v${i.integration.version} · ${i.is_current?'현재 입력':'이전 입력'}`,i.integration.id)));$('export-integration').value=selected;$('export-history').replaceChildren(new Option('출력 버전 선택',''),...versions.map(v=>new Option(`출력 v${v.export.version} · ${v.export.summary.status} · ${v.is_current?'현재 입력':'저장 당시 기록'}`,v.export.id)));if(shown)$('export-history').value=shown.export.id;}
  async function load(p){if(!p)return;const token=++epoch;const [ii,vv]=await Promise.all([api(`/api/projects/${p.id}/integration/versions`),api(`/api/projects/${p.id}/exports`)]);if(token!==epoch||project?.id!==p.id)return;integrations=ii;versions=vv;histories();if(shown){const current=vv.find(v=>v.export.id===shown.export.id);if(current)render(current);else clear();}syncControls();}
  async function act(fn,needsProject=true){if(editorLocked()||dirty||(needsProject&&!project))return;window.siteExport.busy=true;lockEditor();try{await fn();}catch(e){note(e.message,true);}finally{window.siteExport.busy=false;lockEditor();}}
  function render(v){shown=v;const s=v.export.summary,g=s.ground_ledger,p=s.parking_ledger;$('export-state').textContent=`${v.is_current?'현재 입력':'저장 당시 기록'} · ${s.status} · 모델 판정 ${s.model_review?.status||'요약 없음'}`;
    $('export-ledger').replaceChildren();for(const [label,n]of [['세대수',g?.total_units],...Object.entries(g?.unit_counts||{}).sort(([a],[b])=>a.localeCompare(b,'ko',{numeric:true})).map(([k,v])=>[k+'형',v]),['연결 모델 주차',p?.connected_model_verified_count],['시험 요구',p?.test_required],['시험 부족',p?.test_shortage],['실제 주차 공급',null],['확정 굴착량',null]]){const d=el('div','');d.append(el('span',label),el('strong',n==null?'미정':String(n)));$('export-ledger').append(d);}
    $('export-identity').textContent=JSON.stringify({project:s.project,scope:s.scope,selection:s.selection,integration:s.integration,coordinate_reference:s.coordinate_reference,summary_sha256:s.sha256,package_sha256:v.export.package_sha256},null,2);
    const failed=(s.model_review?.checks||[]).filter(c=>c.status==='FAIL');$('export-failures').hidden=!failed.length;$('export-failures').replaceChildren(...failed.map(c=>el('p',`FAIL · ${c.scope} / ${c.rule_id}: ${c.reason}${c.shortage!=null?' · 부족 '+c.shortage+'대':''}`)));
    $('export-unknown').replaceChildren(...(v.reinspection_reason?[el('p','출력 형식 규칙이 바뀌었습니다. 현재 규칙으로 새 패키지를 준비하세요.')]:[]),el('p','구조 안전 미평가 · IFC 후속 범위 · 실제 인허가/최대값 승인 아님'),...s.unknown_reasons.map(x=>el('p',x)));
    $('export-files').replaceChildren(...Object.entries(v.export.manifest.files).map(([name,info])=>el('li',`${name} · ${info.bytes} bytes`)));
    const readable=!v.reinspection_reason&&(v.is_current||s.scope==='HISTORICAL_READ_ONLY');for(const view of ['report','mass']){const frame=$('export-'+view);frame.hidden=!readable;if(readable)frame.src=url()+`/${v.export.id}/preview/${view}`;else frame.removeAttribute('src');}syncControls();
  }
  async function download(response,name){if(!response.ok){let e;try{e=await response.json();}catch{}throw Error(e?.message||'파일을 준비하지 못했습니다.');}const blob=await response.blob(),href=URL.createObjectURL(blob),a=document.createElement('a');a.href=href;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(href),1000);}
  window.siteExport={busy:false,unsaved:false,reset,load,invalidate,syncControls};
  $('export-create').onclick=()=>act(async()=>{const i=integrations.find(x=>x.integration.id===$('export-integration').value)?.integration;
    const request={expected_revision:project.revision,integration_id:i?.id||null,integration_sha256:i?.sha256||null,scope:$('export-history-mode').checked?'HISTORICAL_READ_ONLY':'CURRENT'};
    const result=await api(url(),{method:'POST',body:JSON.stringify(request)});versions.unshift(result);histories();render(result);$('export-history').value=result.export.id;note('검사한 원장·도면·재개 파일을 같은 출력 버전으로 고정했습니다.');});
  $('export-download').onclick=()=>act(async()=>{await download(await fetch(url()+`/${shown.export.id}/package`,{cache:'no-store'}),'site-planning-package.zip');note('고정한 출력 패키지를 다운로드했습니다.');});
  $('export-resume-download').onclick=()=>act(async()=>{const a=await api(`/api/projects/${project.id}/resume`);await download(new Response(JSON.stringify(a,null,2),{headers:{'Content-Type':'application/json'}}),'project-resume.json');note('입력과 버전 이력을 재개 파일로 저장했습니다. 작업은 자동 실행하지 않습니다.');});
  $('export-history').onchange=()=>{if(editorLocked())return;const r=versions.find(r=>r.export.id===$('export-history').value);if(r){render(r);note(r.is_current?'같은 출력 버전을 열었습니다.':'저장 당시 기록입니다. 현재 출력으로 쓰려면 재검사가 필요합니다.');}};
  for(const id of ['export-integration','export-history-mode'])$(id).onchange=()=>{clear();$('export-state').textContent='출력 범위 변경 · 새 준비 필요';};
  $('resume-file').onchange=async()=>{if(editorLocked())return;const token=++epoch;inspection=null;archive=null;try{const f=$('resume-file').files[0];if(!f)return;if(f.size>32*1024*1024)throw Error('재개 파일은32MB 이하로 준비하세요.');const d=JSON.parse(await f.text());if(token!==epoch)return;archive=d;$('resume-info').textContent='자료 구분을 선택하고 파일 검사를 실행하세요.';}catch(e){note(e.message,true);}syncControls();};
  $('resume-class').onchange=()=>{inspection=null;syncControls();};
  const restoreInput=()=>({archive,expected_data_class:$('resume-class').value});
  $('resume-inspect').onclick=()=>act(async()=>{inspection=await api('/api/resume/inspect',{method:'POST',body:JSON.stringify(restoreInput())});$('resume-info').textContent=JSON.stringify(inspection,null,2);note('파일 무결성과 자료 구분을 확인했습니다. 복원 후 이전 결과는 재검사 대상으로 표시합니다.');},false);
  $('resume-restore').onclick=async()=>{let openId;await act(async()=>{const r=await api('/api/resume/import',{method:'POST',body:JSON.stringify(restoreInput())});openId=r.project.id;note(r.restored?'입력·이력을 복원했습니다. 이전 결과는 재검사 대상으로 남겼습니다.':'동일한 저장본이 이미 있습니다. 기존 프로젝트를 엽니다.');},false);if(openId){await refreshProjects(openId);await openProject(openId);note('재개 파일의 프로젝트를 열었습니다. 기존 자료를 덮어쓰거나 워커를 시작하지 않았습니다.');}};
  reset();syncControls();
})();
