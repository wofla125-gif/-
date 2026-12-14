'use strict';
window.siteYield = (() => {
  let panel, form, stamp, submit, output, note, sourceSelect, useSource, key, serial=0, active=false, cases=[];
  const fields={};
  const usedSources=new Map();
  let capsAbsent, distanceInputs, heightSearchNote, noCapFound=false, automatic=new Map(), edited=new Set();
  const distanceFields={DAYLIGHT_BOUNDARY:'daylight_ratio',BUILDING_SEPARATION:'separation_ratio',NORTH_SUNLIGHT:'north_ratio'};
  function applyDistanceEvidence(dossier){
    for(const [kind,name] of Object.entries(distanceFields)){
      const names=kind==='NORTH_SUNLIGHT'?['north_ratio','north_threshold','north_minimum']:[name];
      if(names.some(n=>edited.has(n)))continue;
      const perParcel=[...selected].map(pnu=>{
        const field=dossier?.parcels?.find(p=>p.pnu===pnu)?.fields?.[kind];
        const values=new Map();
        for(const row of field?.candidates||[]){
          const p=row.policy;let v;
          if(kind==='DAYLIGHT_BOUNDARY'&&p?.format==='DAYLIGHT_BOUNDARY_BASE_1')v=[p.minimum_distance_per_height];
          if(kind==='BUILDING_SEPARATION'&&p?.format==='FACING_DAYLIGHT_BASE_1')v=[p.height_ratio];
          if(kind==='NORTH_SUNLIGHT'&&p?.format==='NORTH_SUNLIGHT_BASE_1'&&p.height_bands?.length===2){
            const [low,high]=p.height_bands;
            if(low.max_height_m===high.min_height_m&&high.max_height_m==null)v=[high.height_ratio,low.max_height_m,low.min_distance_m];
          }
          if(v?.every(Number.isFinite))values.set(JSON.stringify(v),v);
        }
        return values.size===1?[...values.values()][0]:null;
      });
      const v=perParcel.length&&perParcel.every(a=>a&&JSON.stringify(a)===JSON.stringify(perParcel[0]))?perParcel[0]:null;
      if(automatic.get(name)===JSON.stringify(v))continue;
      automatic.set(name,JSON.stringify(v));clear();
      names.forEach((n,i)=>{fields[n].value=v?v[i]:'';});
      if(v)usedSources.set(name,'선택 필지 공통 조회 기본식 · '+kind+' · 예외·적용성 미확정');
      else usedSources.delete(name);
    }
  }
  const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
  function clear(){serial++;active=false;output.replaceChildren();note.textContent='';}
  function number(name,label,value,min,max,step=1){
    const field=node('input'),wrap=node('label',label);
    field.type='number';field.min=min;field.max=max;field.step=step;field.required=value!==null;
    field.defaultValue=value??'';fields[name]=field;wrap.append(field);form.append(wrap);
  }
  function sync(){
    if(!panel)return;
    const date=document.getElementById('resolution-date')?.value;
    const identity=JSON.stringify([project?.id,project?.revision,date,[...selected].sort(),dirty]);
    if(identity!==key){
      key=identity;clear();form.reset();cases=[];usedSources.clear();edited.clear();automatic.clear();sourceSelect.replaceChildren();
      const set=project?.real_rules;
      if(set?.reference_date===date){
        for(const [kind,field] of [['FAR','far_pct'],['COVERAGE','footprint_pct']]){
          const rule=set.decisions.find(d=>d.kind===kind&&d.calculation_enabled);
          if(rule)fields[field].value=rule.value;
        }
      }
    }
    panel.hidden=!project||project.data_class!=='REAL'||!selected.size||dirty;
    submit.disabled=active||!stamp.value||panel.hidden;
    const dossier=window.siteLegalResolution?.snapshot();
    const capStates=[...selected].map(pnu=>dossier?.parcels?.find(p=>p.pnu===pnu)?.height_review?.direct_cap_search_status);
    const nextNoCapFound=capStates.length>0&&capStates.every(state=>state==='NO_CAP_FOUND_IN_REVIEWED_NOTICES');
    if(nextNoCapFound!==noCapFound){noCapFound=nextNoCapFound;clear();}
    heightSearchNote.textContent=noCapFound
      ?'선택 필지의 조회 고시에서 별도 상한이 확인되지 않아 채광거리·인동거리·정북일조를 검토합니다.'
      :capStates.includes('CAP_DOCUMENT_PARCEL_UNMATCHED')?'고시·지침에서 선택 필지의 적용 항목을 확인하세요. 거리 조건으로 예비 검토할 수 있습니다.'
      :capStates.includes('PARCEL_CAP_FOUND')?'고시·지침에 기재된 상한과 거리 조건을 함께 비교할 수 있습니다.'
      :'공식자료 확인과 함께 거리 조건으로 예비 검토할 수 있습니다.';
    applyDistanceEvidence(dossier);
    submit.disabled=active||!stamp.value||panel.hidden;
    const next=[];
    if(selected.size===1&&dossier){
      for(const c of dossier.source_scenarios?.scenarios||[]){
        if(c.kind==='DATED_PLAN_HEIGHT'&&selected.has(c.pnu))next.push({...c,caption:[c.plan_block,c.source?.title,c.values.height_limit_m+'m',c.values.storeys_limit?c.values.storeys_limit+'층':''].filter(Boolean).join(' · ')});
      }
      const parcel=dossier.parcels?.find(p=>selected.has(p.pnu));
      for(const [kind,field,label] of [['FAR','far_pct','용적률'],['COVERAGE','footprint_pct','건폐율']]){
        for(const c of parcel?.fields?.[kind]?.candidates||[]){
          if(c.unit!=='percent'||!Number.isFinite(c.value))continue;
          const caption=[label+' '+c.value+'%',c.source?.title,c.plan_block,c.clause].filter(Boolean).join(' · ');
          if(!next.some(item=>item.id===caption))next.push({id:caption,caption,field,value:c.value});
        }
      }
    }
    if(next.map(c=>c.id).join()!==cases.map(c=>c.id).join()){
      cases=next;sourceSelect.replaceChildren();
      for(const c of cases)sourceSelect.add(new Option(c.caption,c.id));
    }
    sourceSelect.hidden=useSource.hidden=!cases.length;
  }
  async function calculate(e){
    e.preventDefault();sync();if(submit.disabled)return;
    clear();active=true;submit.disabled=true;const token=serial,identity=key;
    note.textContent='주동의 위치와 0°·45° 회전을 비교하고 있습니다.';
    try{
      let boundary=null;
      if(!project.site.boundary_is_current||project.site.boundary_status!=='GEOMETRY_REVIEWED'){
        try{boundary={...window.siteBoundary.liveInput(),expected_revision:project.revision,change_reason:'선택 필지 세대수 기획 검토'};}catch{ /* Server retrieves saved PNUs. */ }
      }
      const values=Object.fromEntries(Object.entries(fields).map(([name,f])=>[name,f.value===''?null:Number(f.value)]));
      const {north_ratio,north_threshold,north_minimum}=values;
      delete values.north_ratio;delete values.north_threshold;delete values.north_minimum;
      if((north_threshold!==null)!==(north_minimum!==null)||north_threshold!==null&&north_ratio===null)throw Error('정북일조 저층 구간을 사용하려면 구간 높이·최소거리·상부 높이 배율을 함께 입력하세요.');
      values.north_bands=north_ratio===null?null:[...(north_threshold===null?[]:[{upper_height_m:north_threshold,minimum_distance_m:north_minimum,height_ratio:0}]),{upper_height_m:null,minimum_distance_m:0,height_ratio:north_ratio}];
      values.direct_caps_absent=capsAbsent.checked;
      values.height_search_no_cap_found=noCapFound;
      const r=await api('/api/projects/'+project.id+'/site-yield',{method:'POST',body:JSON.stringify({
        ...values,expected_revision:project.revision,reference_date:document.getElementById('resolution-date').value,stamp_id:stamp.value,boundary})});
      sync();if(token!==serial||identity!==key)return;
      const review=node('div');review.append(node('strong',r.height_review_mode||'높이 검토'));
      const labels={DAYLIGHT_BOUNDARY:'채광거리',BUILDING_SEPARATION:'인동거리',NORTH_SUNLIGHT:'정북일조'};
      for(const check of r.distance_checks||[]){
        const text=check.status==='UNKNOWN'?'입력 미확인':check.status==='FAIL'?'거리 부족':check.kind==='BUILDING_SEPARATION'&&!check.details.length?'단동 · 비교 대상 없음':'기획 거리 충족';
        review.append(node('p',labels[check.kind]+' · '+text+' · '+check.reason));
      }
      output.append(review);
      if(!r.candidate){note.textContent=r.reason;return;}
      const c=r.candidate;
      note.textContent='발견한 배치 '+c.total_units+'세대 · '+c.buildings.length+'동';
      const plan=node('div'),canvas=node('canvas');canvas.width=800;canvas.height=440;
      canvas.setAttribute('aria-label','드래그하여 회전하는 주동 3D 배치');
      output.append(node('p',r.boundary_basis+' · 계산 대지면적 '+r.site_area_m2.toLocaleString('ko-KR',{maximumFractionDigits:1})+'㎡'),
        node('p',c.buildings.map(b=>b.id+'동 '+b.label+' · '+b.total_units+'세대 · 주거 '+b.floor_ledger.filter(f=>f.kind==='RESIDENTIAL').length+'층 · '+b.rotation_deg+'°').join(' / ')),plan,canvas);
      const limits=node('details');limits.append(node('summary','이번 배치에 적용한 제한'));
      for(const caption of new Set(usedSources.values()))limits.append(node('p','선택한 조회 근거 · '+caption));
      for(const row of c.checks.filter(row=>row.measurement&&row.details?.length)){
        const label={FLOOR_COUNT:'층수',HEIGHT:'높이',SETBACK:'경계 이격',MINIMUM_GAP:'인동거리',FOOTPRINT_RATIO:'기획 건폐율',FAR:'기획 용적률'}[row.kind]||row.kind;
        const sample=row.details[0],value=sample.limit??sample.required;
        if(value!=null)limits.append(node('p',label+' '+(row.unit==='ratio'?(value*100).toFixed(1)+'%':value+(row.unit==='storey'?'층':'m'))+' · '+(row.source?.reference||'')));
      }
      output.append(limits);
      const missing=node('details');missing.append(node('summary','계산에 남은 확인 사항'));
      for(const item of r.reviewed_limits.filter(d=>!d.applied))missing.append(node('p',item.kind+' · '+item.reason));
      missing.append(node('p','창 방향·일조·인동거리와 법정 산입면적은 실제 도면 및 대지 조건 대조가 필요합니다.'));output.append(missing);
      CadSearchView.plan(plan,c);CadSearchView.mass(canvas,c);
    }catch(err){if(token===serial)note.textContent=err.message;}
    finally{if(token===serial){active=false;sync();}}
  }
  function mount(){
    panel=node('section');panel.id='site-yield';panel.hidden=true;
    form=node('form');stamp=node('select');const label=node('label','등록 주동');label.append(stamp);form.append(label);
    number('residential_floors','계획 주거층 상한',15,1,100);
    number('floor_height_m','주거 층고 (m)',2.85,0.01,30,'any');
    number('lower_m','하부 비주거층 높이 (m)',3,0,30,'any');
    number('roof_m','옥탑 높이 (m)',3,0,30,'any');
    number('max_buildings','탐색 동 수 상한',12,1,12);
    number('height_limit_m','계획 높이 상한 (m)',null,0,1000,'any');
    number('footprint_pct','계획 건폐율 상한 (%)',null,0,100,'any');
    number('far_pct','계획 용적률 상한 (%)',null,0,3000,'any');
    number('gap_m','계획 인동거리 (m)',null,0,1000,'any');
    number('setback_m','계획 경계 이격 (m)',null,0,1000,'any');
    distanceInputs=node('details');heightSearchNote=node('p');distanceInputs.append(node('summary','높이에 따른 거리 조건'),heightSearchNote);
    const absentLabel=node('label','별도 최고높이와 최고층수 제한이 모두 없음을 확인');capsAbsent=node('input');capsAbsent.type='checkbox';absentLabel.prepend(capsAbsent);distanceInputs.append(absentLabel);
    for(const [name,label,min] of [['daylight_ratio','채광거리 / 높이',0.0001],['separation_ratio','인동거리 / 높이',0.0001],['north_ratio','정북일조 거리 / 높이',0.0001],['north_threshold','정북 저층 구간 상한 (m)',0.0001],['north_minimum','정북 저층 최소거리 (m)',0]]){
      number(name,label,null,min,name==='north_threshold'||name==='north_minimum'?10000:100,'any');distanceInputs.append(fields[name].parentElement);
    }
    distanceInputs.append(node('p','공통으로 조회된 기본식은 계획 가정으로 채웁니다. 빈 조건은 미확인으로 표시합니다. 주거층 상한은 이번 탐색 범위입니다.'));form.append(distanceInputs);
    submit=node('button','세대수 계산 · 3D 배치');submit.type='submit';form.append(submit);
    sourceSelect=node('select');sourceSelect.setAttribute('aria-label','건축 제한 조회 결과');useSource=node('button','선택한 조회값을 계획 가정으로 적용');
    useSource.onclick=()=>{const c=cases.find(x=>x.id===sourceSelect.value);if(!c)return;clear();
      if(c.field){fields[c.field].value=c.value;usedSources.set(c.field,c.caption);sync();return;}
      fields.height_limit_m.value=c.values.height_limit_m;usedSources.set('height_limit_m',c.caption);
      if(c.values.storeys_limit!=null){fields.residential_floors.value=c.values.storeys_limit-Number(+fields.lower_m.value>0)-Number(+fields.roof_m.value>0);usedSources.set('residential_floors',c.caption);}
      sync();};
    note=node('p');note.setAttribute('role','status');output=node('div');
    form.oninput=e=>{
      for(const [name,field] of Object.entries(fields))if(field===e.target){usedSources.delete(name);edited.add(name);if(name.startsWith('north_'))usedSources.delete('north_ratio');}
      if(e.target===fields.lower_m||e.target===fields.roof_m)usedSources.delete('residential_floors');
      clear();sync();
    };form.onsubmit=calculate;
    panel.append(node('h3','세대수와 3D 배치'),node('p','층 구성은 변경할 수 있는 계획 가정입니다. 하부층·옥탑은 0m로 제외할 수 있습니다. 비율을 입력하면 CAD 외곽과 각 층 전체 면적으로 비교합니다.'),sourceSelect,useSource,form,note,output);
    api('/api/site-yield/stamps').then(rows=>{stamp.add(new Option('등록 주동 전체 비교 ('+rows.length+'종)','ALL'));for(const r of rows)stamp.add(new Option(r.label+' · 기준층 '+r.units+'세대',r.id));sync();}).catch(e=>{note.textContent=e.message;});
    return panel;
  }
  return {mount,sync};
})();
