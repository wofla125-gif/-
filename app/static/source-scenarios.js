'use strict';
(() => {
  const el=(tag,text)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;return node;};
  const number=value=>typeof value==='number'&&Number.isFinite(value)?String(value):'미정';
  function sourceLink(source){
    const label=[source?.issued_on,source?.notice_number||source?.title,source?.page!=null?'PDF '+source.page+'쪽':null].filter(Boolean).join(' · ')||'출처 확인 필요';
    try{
      const url=new URL(source?.reference);if(!['https:','http:'].includes(url.protocol))return el('span',label);
      if(source.page!=null&&/\.pdf$/i.test(url.pathname))url.hash='page='+source.page;
      const link=el('a',label);link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';return link;
    }catch{return el('span',label);}
  }
  function lines(parent,values){for(const text of values||[])if(typeof text==='string')parent.append(el('p',text));}
  function repeatComparison(card,group,trial){
    const items=(group?.templates||[]).filter(t=>t.variants?.some(v=>v.repeated_buildings?.length));
    if(!items.length)return;
    const details=el('details');details.className='building-count-comparison';
    details.append(el('summary',(trial?'시험 주동':'선택 주동')+' 3동·4동 규모 비교'),
      el('p','같은 평면과 층 조합을 반복한 수량입니다. 실제 동 위치와 이격거리, 주차 공급은 별도 배치 검토가 필요합니다.'));
    const template=el('select'),variant=el('select'),out=el('div');
    for(const [select,label] of [[template,'주동'],[variant,'층 조합']]){
      const field=el('label',label+' ');field.append(select);details.append(field);
    }
    for(const item of items)template.add(new Option(item.name.replace(/^SYNTHETIC_TEST\s*/,''),item.template_id));
    function selectedTemplate(){return items.find(t=>t.template_id===template.value);}
    function draw(){
      const v=selectedTemplate().variants.find(r=>r.ledger_sha256===variant.value);
      const wrap=el('div');wrap.className='source-scenario-table-wrap';
      const table=el('table'),head=table.createTHead().insertRow(),body=table.createTBody();
      for(const title of ['동 수','세대수','구성','본체 투영면적 합계','본체 층별 외곽면적 합계']){
        const th=el('th',title);th.scope='col';head.append(th);
      }
      const fmt=n=>n.toLocaleString('ko-KR',{maximumFractionDigits:2});
      for(const r of v.repeated_buildings){
        const row=body.insertRow();
        for(const cell of [r.building_count+'동',fmt(r.units)+'세대',
          Object.entries(r.units_by_type).map(([k,n])=>k+'형 '+fmt(n)).join(' · '),
          fmt(r.body_projection_sum_m2)+'㎡',fmt(r.body_floor_outline_sum_m2)+'㎡'])row.insertCell().textContent=cell;
      }
      wrap.append(table);
      const directions=v.rotations_from_drawing_north, angles=a=>a.map(n=>n+'°').join(', ')||'없음';
      out.replaceChildren(wrap,el('p','등록 도면의 북쪽을 기준으로 모든 세대 주채광창을 검사했습니다. 정동·정서 포함 허용 회전 '+angles(directions.PASS)+' · 북향 포함 '+angles(directions.FAIL)+' · 미정 '+angles(directions.UNKNOWN)),
        el('p','면적은 옥탑을 제외한 도형 집계입니다. 법정 건축면적·용적률 산정 연면적은 미정입니다.'));
    }
    function chooseTemplate(){
      variant.replaceChildren();
      for(const [i,v] of selectedTemplate().variants.entries()){
        variant.add(new Option(`${i+1} · 하부 ${v.lower_heights_m.join('+')}m · 옥탑 ${v.roof_height_m}m · 본체 ${v.body_storeys}층`,v.ledger_sha256));
      }
      draw();
    }
    template.onchange=chooseTemplate;variant.onchange=draw;
    details.append(out);chooseTemplate();card.append(details);
  }
  function floorProfiles(card,comparison){
    if(!comparison)return;
    function range(values){if(!values.length)return '미정';return values.length===1?String(values[0]):`${values[0]}~${values[values.length-1]}`;}
    function items(group){
      const box=el('div');
      for(const item of group.templates){
        const name=item.name.replace(/^SYNTHETIC_TEST\s*/,''), count=item.body_unit_counts.length;
        box.append(el('p',count?`${name} · 본체 ${range(item.body_storeys)}층 · 1동 ${range(item.body_unit_counts)}세대 · ${item.models}개 조합`:`${name} · 기준층 및 층별 원장 확인 필요`));
        if(count&&!item.roof_plan_available)box.append(el('p','옥탑 평면 확인 필요'));
        if(item.variants?.length){
          const variants=el('details');variants.append(el('summary','층 조합별 평면·세대수'));
          const wrap=el('div');wrap.className='source-scenario-table-wrap';
          const table=el('table'),head=table.createTHead().insertRow(),body=table.createTBody();
          for(const label of ['조합','하부층','반복 기준층','상부층','옥탑','본체','세대수']){
            const th=el('th',label);th.scope='col';head.append(th);
          }
          for(const v of item.variants){
            const lower=v.lower_plan_ids.map((id,i)=>`${id} ${v.lower_heights_m[i]}m`).join(' + ');
            const mix=Object.entries(v.units_by_type).map(([type,n])=>`${type}형 ${n}세대`).join(' · ');
            const row=body.insertRow();row.dataset.sourceRow=String(v.source_row_number??'');
            for(const cell of [v.source_row_number??'모델 한도',lower,`${v.typical_plan_id} × ${v.typical_count}층`,
              v.upper_plan_ids?.join(' + ')||'—',`${v.roof_plan_id||'평면 미등록'} ${v.roof_height_m}m`,
              `${v.body_storeys}층`,`${v.body_units}세대 (${mix})`])row.insertCell().textContent=String(cell);
          }wrap.append(table);variants.append(wrap);box.append(variants);
        }
      }
      if(group.status==='TEMPLATE_RECHECK_REQUIRED')box.append(el('p','등록 원장·평면의 무결성을 다시 확인하세요.'));
      else if(group.omitted_template_count)box.append(el('p',`추가 주동 ${group.omitted_template_count}개`));
      return box;
    }
    const registered=el('details');registered.append(el('summary',`선택한 실주동 ${comparison.selected_count}종 · 층 구성 대조`));
    if(!comparison.selected_count)registered.append(el('p','실주동을 등록하고 선택하면 해당 평면의 세대수와 옥탑 구성을 대조합니다.'));
    if(comparison.missing_selected_count)registered.append(el('p','선택한 일부 주동의 출처 또는 자료 구분을 확인해야 합니다.'));
    registered.append(items(comparison.registered));card.append(registered);
    if(comparison.test_examples){
      const trial=el('details');trial.append(el('summary',`시험 주동 ${comparison.test_examples.templates.length}종 · 1동 세대수 예시`),
        el('p','시험 평면을 이 고시의 층 구성에 반복한 결과입니다. 대지에 들어가는 동 수와 총세대수는 배치 검토가 필요합니다.'),items(comparison.test_examples));card.append(trial);
    }
    repeatComparison(card,comparison.test_examples||comparison.registered,!!comparison.test_examples);
  }
  function reviewPanel(card,scenario){
    const density=scenario.dated_density, review=scenario.notice_review;
    if(density){
      const fmt=n=>n.toLocaleString('ko-KR',{maximumFractionDigits:2});
      const item=el('details');item.append(el('summary',`고시 당시 획지 · 건폐율 ${density.after.coverage_percent}% · 용적률 ${density.after.far_percent}%`));
      item.append(el('p',`당시 획지면적 ${fmt(density.after.plot_area_m2)}㎡에 고시의 비율을 적용하면 건축면적 ${fmt(density.plot_footprint_budget_m2)}㎡ 이하, 용적률 산정 연면적 ${fmt(density.plot_far_budget_m2)}㎡ 이하입니다.`));
      if(density.after.listed_gross_area_m2!=null)item.append(el('p',`같은 행의 연면적 기재값은 ${fmt(density.after.listed_gross_area_m2)}㎡입니다. 평균 높이 열에는 ${density.after.average_height_m}m·${density.after.average_storeys}층 이하가 기재되어 있습니다.`));
      item.append(el('p',density.same_values?'기정·변경 행에서 획지면적, 건폐율, 용적률, 최고높이와 최고층수가 같습니다.':'기정·변경 행의 조건이 다릅니다. 위 계산은 변경 행을 사용합니다.'));
      item.append(el('p','현재 필지·사업경계의 산정 면적은 별도 확인이 필요합니다.'));
      if(density.sheet_area_comparison){const check=density.sheet_area_comparison,line=el('p');
        line.append(sourceLink({title:'토지이음 필지 열람',reference:check.reference}),el('span',` · ${check.acquired_at.slice(0,10)} 열람면적 ${fmt(check.viewed_m2)}㎡ · 당시 획지면적과의 차이 ${fmt(check.difference_m2)}㎡. 경계 일치는 지형도면 대조가 필요합니다.`));item.append(line);}
      if(density.plan_building_lines?.length){item.append(el('p','같은 쪽의 계획 건축선 · '+density.plan_building_lines.map(x=>`${x.boundary_type} ${x.distance_m}m`).join(' / ')+' · 적용 경계선은 도면 대조 필요'));}
      card.append(item);
    }
    const comparison=scenario.sheet_altitude_comparison;
    if(comparison?.equal_top_base_elevations_m?.length){
      const vals=comparison.equal_top_base_elevations_m, item=el('details');
      item.append(el('summary',`대공방어협조구역 · 갑지 표기 해발 ${comparison.marked_altitude_m}m`));
      item.append(el('p',`층 조합에 따라 배치 기준고가 해발 ${Math.min(...vals)}~${Math.max(...vals)}m일 때 옥탑 포함 물리상단이 갑지 표기값에 도달합니다.`));
      item.append(el('p','실제 배치 기준고, 높이 기준면, 추가 돌출물과 관할 협의 조건을 확인해야 합니다.'),sourceLink({title:'토지이음 지정사항 열람',reference:comparison.reference}));card.append(item);
    }
    if(!review)return;
    if(review.project_context){const context=el('p');context.append(sourceLink({title:review.project_context.label,reference:review.project_context.reference}));card.append(context);}
    const item=el('details');item.append(el('summary',`후속 고시 대상 대조 · ${review.notices.length}건`));
    const labels={OTHER_NAMED_ZONE:'제목의 변경 대상은 다른 구역',SAME_NAMED_ZONE:'같은 구역 · 해당 획지 변경 여부 확인 필요',LOT_MENTION_IN_BODY:'본문 지번 일치 · 변경 행 확인 필요',SCOPE_UNRESOLVED:'변경 대상 확인 필요'};
    for(const notice of review.notices){const row=el('p');row.append(sourceLink(notice),el('span',` · ${notice.title} · ${labels[notice.relationship]}${notice.lot_mentioned?' · 본문에 선택 지번 기재':''}`));item.append(row);}
    item.append(el('p','전체 변경 이력과 현재 지형도면의 경계 대조가 남아 있습니다.'));card.append(item);
  }
  function composition(parent,scenario,referenceDate){
    const card=el('article');card.className='source-scenario';card.dataset.scenarioId=scenario.id;
    card.append(el('h5',scenario.title||'이 고시 행을 전제로 한 층 구성 계산'));
    const values=scenario.values||{},facts=el('p');facts.className='source-scenario-values';
    facts.append(el('strong',number(values.height_limit_m)+'m'),el('span',' · '+number(values.storeys_limit)+'층 · 출처 기재 조건'+(scenario.plan_block?' · 획지 '+scenario.plan_block:'')));
    card.append(facts,sourceLink(scenario.source));
    card.append(el('p',(scenario.source?.issued_on||'발행일 미확인')+' 고시 당시 행입니다. 검토 기준일 '+referenceDate+' 현재 적용성은 미확정입니다.'));
    const rows=Array.isArray(scenario.calculation?.rows)?scenario.calculation.rows:[];
    const counts=[...new Set(rows.map(row=>row.body_storeys).filter(n=>Number.isInteger(n)&&n>=0))].sort((a,b)=>a-b);
    const range=counts.length===1?String(counts[0]):counts.length?counts[0]+'~'+counts.at(-1):null;
    const result=el('p',range?'가정별 본체 '+range+'층 + 옥탑 1구간':'이 출처 조건의 층 구성 계산 결과가 없습니다.');result.className='source-scenario-result';card.append(result);
    card.append(el('p','옥탑은 높이와 물리구간 1개를 보수적으로 예약했습니다. 법정 층수 산입 여부는 미정입니다.'));
    if(rows.length){
      const details=el('details');details.className='source-scenario-rows';details.append(el('summary','층 구성 '+rows.length+'가지와 계산 가정 보기'));
      const wrap=el('div');wrap.className='source-scenario-table-wrap';
      const table=el('table'),caption=el('caption','고시 행 조건을 전제로 한 물리 높이 계산 · 법정 높이·층수 판정 아님'),head=el('thead'),tr=el('tr');
      for(const label of ['하부층 높이','기준층','옥탑 높이','본체 층수','전체 물리구간','물리 상단 높이']){const th=el('th',label);th.scope='col';tr.append(th);}head.append(tr);table.append(caption,head);
      const body=el('tbody');
      for(const row of rows){
        const line=el('tr'),lower=Array.isArray(row.lower_storey_heights_m)?row.lower_storey_heights_m.map(h=>number(h)+'m').join(' + '):'미정';
        for(const text of [lower,number(row.typical_storey_height_m)+'m × '+number(row.typical_storey_count)+'개 층',number(row.roof_structure_height_m)+'m',number(row.body_storeys)+'층',number(row.physical_segments_count)+'구간',number(row.physical_top_height_m)+'m'])line.append(el('td',text));
        body.append(line);
      }
      table.append(body);wrap.append(table);details.append(wrap);lines(details,scenario.assumptions);card.append(details);
    }else lines(card,scenario.assumptions);
    reviewPanel(card,scenario);
    floorProfiles(card,scenario.floor_profile_comparison);
    if(scenario.remaining_checks?.length){const remaining=el('details');remaining.append(el('summary','적용 전에 남은 확인'));lines(remaining,scenario.remaining_checks);card.append(remaining);}
    parent.append(card);
  }
  window.siteSourceScenarios={
    renderPublication(parent,example){
      if(example?.scope!=='PUBLICATION_ONLY')return;
      const panel=el('section');panel.className='source-condition-scenarios';
      panel.append(el('h4','휘경동 372 · 고시 원문 별도 열람'),
        sourceLink({...example.source,page:example.page}),
        el('p','갑지의 소재지·면적을 모두 확인할 수 없어 현재 필지의 법규 판정은 보류했습니다.'));
      if(example.values){
        panel.append(el('p',`2021년 고시 6-1획지 · 최고높이 ${number(example.values.height_limit_m)}m · 최고 ${number(example.values.storeys_limit)}층. 아래는 이 조건에서 주동별로 계산한 예시입니다.`));
        const plot=example.publication_plot;
        if(plot)panel.append(el('p',`고시 기재 연면적 ${plot.listed_gross_area_m2.toLocaleString('ko-KR')}㎡ · 건폐율 ${plot.coverage_percent}% 이하 · 용적률 ${plot.far_percent}% 이하 · 평균 높이 ${plot.average_height_m}m·${plot.average_storeys}층 이하`));
        floorProfiles(panel,example.floor_profile_comparison);
      }
      parent.append(panel);
    },
    render(parent,bundle,parcel,context){
      if(bundle?.format!=='SOURCE_CONDITION_SCENARIOS_1'||bundle.project_id!==context.project_id||bundle.input_revision!==context.input_revision||bundle.reference_date!==context.reference_date||bundle.planned_use!==context.planned_use||!bundle.parcel_ids?.includes(parcel.pnu))return;
      const scenarios=(bundle.scenarios||[]).filter(s=>s.pnu===parcel.pnu&&s.kind==='DATED_PLAN_HEIGHT'),bases=(bundle.base_conditions||[]).filter(s=>s.pnu===parcel.pnu&&['COVERAGE','FAR'].includes(s.kind)&&s.scope==='ORDINANCE_BASE_NOT_SITE_APPLIED'),blocked=(bundle.blocked||[]).filter(s=>s.pnu===parcel.pnu);
      if(!scenarios.length&&!bases.length&&!blocked.length)return;
      const panel=el('section');panel.className='source-condition-scenarios';panel.dataset.pnu=parcel.pnu;
      panel.append(el('h4','출처 조건으로 먼저 살펴본 계산'),el('p','필지별 출처의 해당 행을 전제로 계산했습니다. 현재 대지의 법정 상한·배치 계산에는 연결하지 않습니다.'));
      for(const scenario of scenarios)composition(panel,scenario,bundle.reference_date);
      if(bases.length){
        const base=el('details');base.className='source-scenario-bases';base.append(el('summary','조례 기본값 '+bases.map(s=>(s.kind==='COVERAGE'?'건폐율 ':'용적률 ')+number(s.value)+'%').join(' · ')));
        base.append(el('p','관할 조례의 기본 열람값입니다. 지구계획·예외·적용성을 대조하기 전이며, 위 고시의 계획 수치를 대체하지 않습니다.'));
        for(const item of bases){const entry=el('div');entry.append(el('p',(item.kind==='COVERAGE'?'건폐율 ':'용적률 ')+number(item.value)+'%'+(item.clause?' · '+item.clause:'')),sourceLink(item.source));lines(entry,item.remaining_checks);base.append(entry);}panel.append(base);
      }
      if(blocked.length){const more=el('details');more.append(el('summary','아직 계산에 연결할 수 없는 조건'));for(const item of blocked)more.append(el('p',item.reason||'출처와 적용 범위 확인 필요'));panel.append(more);}
      parent.append(panel);
    }
  };
})();
