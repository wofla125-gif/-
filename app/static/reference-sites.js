'use strict';
(() => {
  let busy=false;
  const panel=document.createElement('section');panel.className='boundary-panel';panel.id='reference-site-panel';panel.hidden=true;
  const title=document.createElement('h2');title.textContent='공식 자료에서 찾은 대지 조건';
  const state=document.createElement('p'),note=document.createElement('p'),list=document.createElement('dl'),sources=document.createElement('ul');
  note.textContent='문서의 계획 수치와 출처를 보관합니다. 경계·적용 규칙 검수가 끝난 값부터 계산에 연결합니다.';
  panel.append(title,state,note,list,sources);document.getElementById('boundary-panel').before(panel);
  const button=document.createElement('button');button.id='load-wangsuk-a2';button.type='button';button.className='secondary';button.textContent='왕숙 A2 공식 조건 열기';
  document.getElementById('projects').after(button);
  function reset(){panel.hidden=true;list.replaceChildren();sources.replaceChildren();}
  function load(p){
    reset();const ref=p?.reference_conditions, data=ref?.case;if(!data)return;
    panel.hidden=false;state.textContent=p.input_address===data.input_address?'공개 참고 조건 · 대지 지침에 따른 주택형·구성 조건 적응':'주소 변경 · 이전 대지의 참고 조건';
    const point=data.representative_location;
    if(map&&window.L&&p.input_address===data.input_address&&point){
      map.setView([point.latitude,point.longitude],16);
      if(marker)marker.remove();marker=L.circleMarker([point.latitude,point.longitude],{radius:6,color:'#173f37',fillOpacity:1}).addTo(map);
      const label=document.createElement('span');label.textContent='LH 공고 대표 위치 · 사업경계 아님';marker.bindTooltip(label);
      enableBackgroundMap();
      $('map-empty').hidden=true;
    }
    for(const claim of data.claims){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=claim.label;
      dd.textContent=`${claim.value===null?'미확인':claim.value}${claim.unit?' '+claim.unit:''} — ${(['unit_area_limit','supply_unit_types'].includes(claim.key))?'대지 지침에 따라 계획 조건을 조정합니다. 공급 주택형은 참고 사례입니다.':claim.note}`;list.append(dt,dd);}
    for(const item of data.sources){const li=document.createElement('li'),a=document.createElement('a');
      try{const u=new URL(item.url);if(!['https:','http:'].includes(u.protocol)||u.username||u.password)continue;a.href=u.href;}catch{continue;}
      a.textContent=item.title;a.target='_blank';a.rel='noopener noreferrer';li.append(a);sources.append(li);}
  }
  function syncControls(){button.disabled=editorLocked()||hasUnsavedChanges();}
  button.onclick=async()=>{if(editorLocked()||hasUnsavedChanges())return;busy=true;lockEditor();try{
    const result=await api('/api/reference-sites/wangsuk-a2/projects',{method:'POST'});
    await refreshProjects(result.project.id);busy=false;await openProject(result.project.id);
    message('왕숙 A2의 공식 참고 조건을 열었습니다. 원래 프로젝트는 보존됩니다.');
  }catch(e){message(e.message,true);}finally{busy=false;lockEditor();}};
  window.siteReference={get busy(){return busy;},load,reset,syncControls};
  for(const type of ['input','change'])document.addEventListener(type,()=>queueMicrotask(syncControls));
})();
