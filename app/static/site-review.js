'use strict';
(() => {
  const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(cls)n.className=cls;return n;};
  const host=node('section',null,'site-review-panel');host.id='site-review-panel';host.setAttribute('aria-label','이번 대지 검토 요약');
  $('workflow-panel').before(host);
  let scheduled=false;
  function link(text,href){const a=node('a',text);try{const u=new URL(href);if(!['http:','https:'].includes(u.protocol))return node('span',text);a.href=u.href;}catch{return node('span',text);}a.target='_blank';a.rel='noopener noreferrer';return a;}
  function schedule(){if(scheduled)return;scheduled=true;queueMicrotask(()=>{scheduled=false;render();});}
  function render(){
    const expanded=new Set([...host.querySelectorAll('details[open]')].map(d=>d.dataset.key));
    host.replaceChildren();host.append(node('span','SITE REVIEW','eyebrow'),node('h2','이번 대지에서 먼저 확인할 것'));
    if(!project){host.append(node('p','왼쪽에서 저장한 프로젝트를 선택하거나 검토할 필지를 선택하세요.'));return;}
    const rows=window.siteParcelLaws?.reviewSnapshot()||[],date=$('legal-date').value;
    const data=siteReviewModel.summarize(rows,date),complete=data.parcels.filter(p=>p.sheetStatus&&p.sheetStatus!=='SHEET_PARTIAL').length;
    const locations=[...selected].map(pnu=>rows.find(row=>row.pnu===pnu)?.sheet?.location || pnu);
    const siteTitle=locations.length ? locations[0]+(locations.length>1?` 외 ${locations.length-1}필지`:'') : project.input_address;
    host.append(node('p',`${siteTitle} · 선택 ${selected.size}개 필지 · 갑지 ${complete}/${selected.size}개 열람 · 기준일 ${date||'미설정'}${hasUnsavedChanges()?' · 저장 전 편집 있음':''}`,'site-review-context'));
    const table=node('table');table.append(node('caption','대지 조건과 판단 근거'));
    const head=node('thead'),hr=node('tr');for(const t of ['검토 항목','현재 확인 내용','근거·미확정 이유'])hr.append(node('th',t));head.append(hr);table.append(head);const body=node('tbody');table.append(body);
    function row(label,value,reason){const tr=node('tr');const th=node('th',label);th.scope='row';tr.append(th,node('td',value),node('td',reason));body.append(tr);}
    row('사업범위',project.site.selection_status==='SCOPE_CONFIRMED'&&!dirty?'저장 범위 확인됨':'사업범위 미확정',dirty?'선택·입력 변경을 저장한 뒤 확인해야 합니다.':'선택 필지의 사업범위 확인과 실제 경계·도로 공제 검수는 별개입니다.');
    const zones=[...new Set(data.parcels.flatMap(p=>p.designations).filter(x=>/지역(?:[（(]|$)/.test(x)))];
    row('용도지역',zones.length?zones.join(' / ')+' · 갑지 기재':'미확인','필지별 갑지 열람 기준입니다. 공동주택 입지 허용을 뜻하지 않습니다.');
    const names=[...new Set(data.parcels.flatMap(p=>p.names))];
    row('계획 추적',names.length?names.join(' / ')+' 관련 계획부터 검토':'계획 명칭·지정 여부 확인 필요','결정도·시행지침·획지 조서·전체 변경 이력에서 해당 필지를 대조해야 합니다.');
    row('계산에 적용할 법규','건폐율·용적률·높이·주차 기준 미정','계획·조례·상위법의 기준일·공간 적용성과 규칙 연결이 미완료입니다. 추출 수치는 적용값이 아닙니다.');
    row('법규 산정 대지면적','미정','갑지 열람 면적·GIS 면적을 대신 쓰지 않습니다. 도로·제외 범위와 산정 근거를 확인해야 합니다.');
    host.append(table);
    const evidence=node('div',null,'site-review-evidence');evidence.append(node('h3','우선 검토할 공식자료'));
    const pending=rows.filter(r=>!['DONE','PARTIAL','FAILED','UPDATE_REQUIRED'].includes(r.state)).length;
    const incomplete=rows.filter(r=>r.incomplete||['PARTIAL','FAILED','UPDATE_REQUIRED'].includes(r.state)).length;
    if(pending)evidence.append(node('p',`${pending}개 필지 자료 조회 중 · 목록은 순차 갱신됩니다.`,'hint'));
    if(incomplete)evidence.append(node('p',`${incomplete}개 필지에서 추가 페이지·조회 실패·수집 한도 등 보완이 필요합니다. 표시된 목록은 전체 고시·변경 이력이 아닙니다.`,'hint'));
    function list(items,parent){const ul=node('ul');for(const s of items){const li=node('li');li.append(link(s.title,s.reference));li.append(node('small',`고시일 ${s.issued_on||'미확인'} · ${s.future?'검토 기준일 이후 자료 포함 · 적용 보류':'기준일·변경 이력·필지 적용성 미검증'}`));if(s.collection_status==='FETCH_FAILED'||s.collection_status==='LISTED_NOT_FETCHED')li.append(node('small','본문 조회 미완료'));const matches=s.relations.filter(r=>r.relation==='SAME_NAME');li.append(node('small',s.metadata_conflict?'동일 고시 ID의 제목·날짜·출처가 응답 간 불일치합니다. 재조회 후 대조가 필요합니다.':`제목의 계획 명칭 일치 ${new Set(matches.map(r=>r.pnu)).size}/${selected.size}개 필지 · 적용 확정 아님`));ul.append(li);}parent.append(ul);}
    if(data.grouped.SAME_NAME.length)list(data.grouped.SAME_NAME,evidence);
    else evidence.append(node('p',selected.size?'같은 계획 명칭의 고시를 아직 확보하지 못했습니다. 조회 실패·검색 범위를 확인하고 추가 검색하세요.':'검토할 필지를 선택하세요.','hint'));
    for(const [key,label] of [['OTHER_NAME','다른 계획 명칭의 후보'],['UNRESOLVED','계획 명칭을 대조하지 못한 후보']])if(data.grouped[key].length){const d=node('details');d.dataset.key=key;d.open=expanded.has(key);d.append(node('summary',`${label} · ${data.grouped[key].length}건`));list(data.grouped[key],d);evidence.append(d);}
    const sheets=node('details');sheets.dataset.key='SHEETS';sheets.open=expanded.has('SHEETS');sheets.append(node('summary','필지별 갑지·지정사항 확인'));for(const p of data.parcels){const para=node('p');para.append(link(p.location+' · 토지이음 갑지',p.reference),node('small',p.designations.join(' / ')||'갑지 조회 대기·실패 또는 지정사항 미확인'));sheets.append(para);}evidence.append(sheets);host.append(evidence);
    const next=node('div',null,'site-review-next');next.append(node('strong',names.length?'다음 작업 · 해당 계획의 도면·지침·변경 이력 확인':'다음 작업 · 갑지 지정사항과 계획 명칭 확인'));
    next.append(node('p','후보 제목이나 검색된 숫자만으로 상한을 정하지 않습니다. 아래 공식자료를 검토하고 규칙표 초안에 근거를 연결하세요.'));
    const go=node('a','필지별 공식자료 검토로 이동 ↓');go.href='#legal-panel';next.append(go);host.append(next);
    if(status?.planning_flow_version!=='planning-improvement-1')host.append(node('p','현재 실행 중인 서버는 이전 버전입니다. 이 요약과 공식자료 열람은 사용할 수 있고, AI 계획 기능은 서버 업데이트 적용 후 사용할 수 있습니다.','site-review-version'));
  }
  window.siteReview={schedule};
  for(const id of ['legal-date','legal-use','scope-confirmed'])$(id).addEventListener('change',schedule);
  schedule();
})();
