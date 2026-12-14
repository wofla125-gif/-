'use strict';
(() => {
  const NS='http://www.w3.org/2000/svg';
  const number=new Intl.NumberFormat('ko-KR',{maximumFractionDigits:1});
  const fmt=value=>typeof value==='number'&&Number.isFinite(value)?number.format(value):'미정';
  const metres=value=>value==null?'미정':fmt(value)+'m';
  const text=(tag,value,cls)=>{const node=document.createElement(tag);if(value!=null)node.textContent=value;if(cls)node.className=cls;return node;};
  const svgNode=(tag,attrs={},value)=>{const node=document.createElementNS(NS,tag);for(const [key,v] of Object.entries(attrs))node.setAttribute(key,String(v));if(value!=null)node.textContent=value;return node;};
  const button=(label,action,cls='secondary')=>{const node=text('button',label,cls);node.type='button';node.addEventListener('click',action);return node;};
  const geometry=value=>value?.type==='Feature'?value.geometry:value;
  function coordinates(value){
    const g=geometry(value);if(!g)return [];
    if(g.type==='GeometryCollection')return (g.geometries||[]).flatMap(coordinates);
    const out=[];const walk=items=>{if(!Array.isArray(items))return;if(items.length>=2&&Number.isFinite(items[0])&&Number.isFinite(items[1]))out.push(items);else items.forEach(walk);};walk(g.coordinates);return out;
  }
  function bounds(values){
    const points=values.flatMap(coordinates);if(!points.length)return null;
    const result={xmin:Infinity,ymin:Infinity,xmax:-Infinity,ymax:-Infinity};
    for(const [x,y] of points){result.xmin=Math.min(result.xmin,x);result.ymin=Math.min(result.ymin,y);result.xmax=Math.max(result.xmax,x);result.ymax=Math.max(result.ymax,y);}return result;
  }
  function projection(plan){
    const box=bounds([plan.site,...(plan.buildings||[]).map(b=>b.geometry)])||{xmin:0,ymin:0,xmax:100,ymax:100};
    const origin=[(box.xmin+box.xmax)/2,(box.ymin+box.ymax)/2];
    const project=point=>[point[0]-origin[0],origin[1]-point[1]];
    return {box,origin,project};
  }
  function pathData(value,project){
    const g=geometry(value);if(!g)return '';
    const ring=(points,close=true)=>points?.length?'M'+points.map(point=>project(point).join(',')).join('L')+(close?'Z':''):'';
    if(g.type==='Polygon')return g.coordinates.map(points=>ring(points)).join('');
    if(g.type==='MultiPolygon')return g.coordinates.flatMap(poly=>poly.map(points=>ring(points))).join('');
    if(g.type==='LineString')return ring(g.coordinates,false);
    if(g.type==='MultiLineString')return g.coordinates.map(points=>ring(points,false)).join('');
    if(g.type==='GeometryCollection')return g.geometries.map(item=>pathData(item,project)).join('');return '';
  }
  function drawGeometry(parent,value,project,cls){
    const d=pathData(value,project);if(!d)return null;
    const node=svgNode('path',{d,'class':cls,'fill-rule':'evenodd','vector-effect':'non-scaling-stroke'});parent.append(node);return node;
  }
  function planFor(building,floor){
    const plans=building.plans||[];
    return floor===''?plans.find(p=>p.id===building.representative_plan_id)||plans[0]:plans.find(p=>(p.floor_nos||[]).includes(Number(floor)));
  }
  function componentClass(component){
    if(component.kind==='UNIT')return 'pv-unit'+(String(component.type_label)==='84'?' pv-unit-84':'');
    if(component.kind==='CORE')return 'pv-core';
    return 'pv-component pv-component-'+String(component.kind||'COMMON').toLowerCase().replace(/[^a-z]/g,'');
  }
  function thumbnail(plan){
    const svg=svgNode('svg',{role:'img','aria-label':'세대·코어와 동 번호가 표시된 시험 배치 평면','class':'plan-thumbnail'});
    const {box,project}=projection(plan),width=Math.max(box.xmax-box.xmin,1),height=Math.max(box.ymax-box.ymin,1),pad=Math.max(width,height)*.08;
    svg.setAttribute('viewBox',`${-width/2-pad} ${-height/2-pad} ${width+pad*2} ${height+pad*2}`);
    drawGeometry(svg,plan.site,project,'pv-site');if(plan.buildable)drawGeometry(svg,plan.buildable,project,'pv-buildable');
    for(const zone of plan.separation_zones||[])drawGeometry(svg,zone.geometry,project,'pv-spacing');
    for(const building of plan.buildings||[]){
      drawGeometry(svg,building.geometry,project,'pv-building-outline');
      for(const part of planFor(building,'')?.components||[])drawGeometry(svg,part.geometry,project,componentClass(part));
      const point=building.label_point;if(point){const [x,y]=project(point);svg.append(svgNode('text',{x,y,'font-size':Math.max(width,height)*.037,'text-anchor':'middle','class':'pv-thumbnail-label'},building.label||building.id));}
    }
    return svg;
  }
  function create(host){
    const root=text('section',null,'plan-view');root.hidden=true;root.setAttribute('aria-label','배치도 크게 보기');host.append(root);
    const heading=text('div',null,'pv-heading'),headingText=text('div'),eyebrow=text('p','ARCHITECTURAL PLAN','pv-eyebrow'),title=text('h3','배치도');headingText.append(eyebrow,title);
    const badge=text('span','시험 주동 · 임시 열람','pv-status'),expand=button('화면 가득 보기',()=>{root.classList.toggle('is-expanded');expand.textContent=root.classList.contains('is-expanded')?'일반 크기로':'화면 가득 보기';requestAnimationFrame(fit);});
    heading.append(headingText,badge,expand);
    const tabs=text('div',null,'pv-candidates');tabs.setAttribute('aria-label','배치도 대안 전환');
    const metrics=text('div',null,'pv-metrics'),toolbar=text('div',null,'pv-toolbar'),layers=text('div',null,'pv-layers');
    const floorLabel=text('label','표시층'),floorSelect=text('select');floorSelect.setAttribute('aria-label','배치도 표시층');floorLabel.append(floorSelect);
    const controls=text('div',null,'pv-zoom-controls');
    const zoomOut=button('−',()=>zoom(1.25)),zoomIn=button('+',()=>zoom(.8)),reset=button('전체 맞춤',fit);zoomOut.setAttribute('aria-label','배치도 축소');zoomIn.setAttribute('aria-label','배치도 확대');controls.append(zoomOut,zoomIn,reset);
    toolbar.append(layers,floorLabel,controls);
    const stage=text('div',null,'pv-stage'),svg=svgNode('svg',{role:'img','aria-label':'대지 경계, 주동, 세대, 코어와 인동거리 측정 배치도',tabindex:0});
    const north=text('div',null,'pv-north');north.setAttribute('aria-label','북쪽은 위쪽');north.append(text('span','N'),text('b','↑'));
    const help=text('p','드래그로 이동 · 휠로 확대 · 동을 클릭해 상세 확인','pv-navigation-hint');
    const detail=text('aside',null,'pv-building-detail');detail.hidden=true;detail.setAttribute('aria-live','polite');
    const scale=text('div',null,'pv-scale'),scaleLine=text('span',null,'pv-scale-line'),scaleText=text('span');scale.append(scaleLine,scaleText);
    const gridLabel=text('small',null,'pv-grid-label');stage.append(svg,north,help,detail,scale,gridLabel);
    const legend=text('div',null,'pv-legend');for(const [cls,label] of [['site','대지 경계'],['unit','단위세대'],['core','코어'],['spacing','자기높이 이격 참고영역'],['measure','동간 측정선']]){const item=text('span');item.append(text('i',null,'pv-swatch pv-swatch-'+cls),document.createTextNode(label));legend.append(item);}
    const notice=text('p','파란 영역은 각 동의 자체 높이에 따른 참고 영역입니다. 상대 동 높이에 따른 조건은 측정선에서 별도로 확인하며, 일조·그림자나 법정 공지 판정이 아닙니다.','pv-scope-note');
    const notes=text('details',null,'pv-notes'),summary=text('summary','형상지표·미정 조건·출처'),notesBody=text('div');notes.append(summary,notesBody);
    const layerScope=text('p','표시층은 평면 열람에만 적용됩니다. 거리·영역은 전체 등록 층 기준입니다.','pv-layer-scope');
    root.append(heading,tabs,metrics,toolbar,layerScope,stage,legend,notice,notes);
    let candidates=[],activeKey=null,plan=null,proj=null,view=null,home=null,selectedBuilding=null,frame=0,drag=null;
    const visible={components:true,spacing:true,measurements:true,labels:true};
    for(const [key,label] of [['components','세대·코어'],['spacing','이격 참고영역'],['measurements','거리 측정'],['labels','동·층 표시']]){
      const labelNode=text('label'),input=text('input');input.type='checkbox';input.checked=visible[key];input.addEventListener('change',()=>{visible[key]=input.checked;draw();});labelNode.append(input,document.createTextNode(label));layers.append(labelNode);
    }
    function size(){return {width:svg.clientWidth||300,height:svg.clientHeight||320};}
    function fit(){
      if(!plan||!proj)return;const {box}=proj,{width,height}=size(),ratio=width/height;
      let w=Math.max(box.xmax-box.xmin,1)*1.25,h=Math.max(box.ymax-box.ymin,1)*1.25;
      if(w/h<ratio)w=h*ratio;else h=w/ratio;
      home={x:-w/2,y:-h/2,w,h};view={...home};draw();
    }
    function zoom(factor,anchor){
      if(!view||!home)return;const next=Math.max(home.w*.025,Math.min(home.w*4,view.w*factor)),actual=next/view.w;
      const a=anchor||[view.x+view.w/2,view.y+view.h/2];view={x:a[0]-(a[0]-view.x)*actual,y:a[1]-(a[1]-view.y)*actual,w:next,h:view.h*actual};draw();
    }
    function scheduleDraw(){if(frame)return;frame=requestAnimationFrame(()=>{frame=0;draw();});}
    function pixelPoint(event){const rect=svg.getBoundingClientRect();return [view.x+(event.clientX-rect.left)/rect.width*view.w,view.y+(event.clientY-rect.top)/rect.height*view.h];}
    svg.addEventListener('wheel',event=>{if(!view)return;event.preventDefault();zoom(event.deltaY>0?1.15:1/1.15,pixelPoint(event));},{passive:false});
    svg.addEventListener('pointerdown',event=>{if(!view||event.button!==0)return;drag={id:event.pointerId,x:event.clientX,y:event.clientY,start:{...view},moved:false,building:event.target.closest('[data-building-id]')?.dataset.buildingId};svg.setPointerCapture(event.pointerId);});
    svg.addEventListener('pointermove',event=>{if(!drag||event.pointerId!==drag.id)return;const dx=event.clientX-drag.x,dy=event.clientY-drag.y;if(Math.abs(dx)+Math.abs(dy)>4)drag.moved=true;if(!drag.moved)return;const {width,height}=size();view={...drag.start,x:drag.start.x-dx/width*drag.start.w,y:drag.start.y-dy/height*drag.start.h};scheduleDraw();});
    svg.addEventListener('pointerup',event=>{if(!drag||event.pointerId!==drag.id)return;const previous=drag;drag=null;if(svg.hasPointerCapture(event.pointerId))svg.releasePointerCapture(event.pointerId);if(!previous.moved){selectedBuilding=previous.building||null;draw();}});
    svg.addEventListener('pointercancel',()=>{drag=null;});
    svg.addEventListener('keydown',event=>{
      const building=event.target.closest('[data-building-id]');if(building&&['Enter',' '].includes(event.key)){event.preventDefault();selectedBuilding=building.dataset.buildingId;draw();return;}
      if(event.key==='Escape'){selectedBuilding=null;root.classList.remove('is-expanded');expand.textContent='화면 가득 보기';fit();}
      if(event.key==='+'||event.key==='='){event.preventDefault();zoom(.8);}if(event.key==='-'){event.preventDefault();zoom(1.25);}
      if(event.key==='0'){event.preventDefault();fit();}
      const shift={ArrowLeft:[-.1,0],ArrowRight:[.1,0],ArrowUp:[0,-.1],ArrowDown:[0,.1]}[event.key];if(shift&&view){event.preventDefault();view.x+=view.w*shift[0];view.y+=view.h*shift[1];draw();}
    });
    floorSelect.addEventListener('change',draw);
    root.addEventListener('keydown',event=>{if(event.key==='Escape'&&root.classList.contains('is-expanded')){root.classList.remove('is-expanded');expand.textContent='화면 가득 보기';fit();}});
    let labelBoxes=[];
    function label(parent,x,y,value,cls,px=12){const u=view.w/size().width,w=(Array.from(String(value)).reduce((sum,c)=>sum+(c.charCodeAt(0)>255?1:.65),0)*px+6)*u,h=px*1.3*u,box={x:x-w/2,y:y-h,w,h};if(x<view.x||x>view.x+view.w||y<view.y||y>view.y+view.h||labelBoxes.some(b=>box.x<b.x+b.w&&box.x+box.w>b.x&&box.y<b.y+b.h&&box.y+box.h>b.y))return null;labelBoxes.push(box);const node=svgNode('text',{x,y,'font-size':px*view.w/size().width,'text-anchor':'middle','class':cls},value);parent.append(node);return node;}
    function draw(){
      if(!plan||!view)return;svg.setAttribute('viewBox',`${view.x} ${view.y} ${view.w} ${view.h}`);
      labelBoxes=[];const content=document.createDocumentFragment(),{width}=size(),unit=view.w/width;
      // The grid is in metres; all model metrics remain server supplied.
      const gridPower=10**Math.floor(Math.log10(Math.max(unit*60,.01))),grid=gridPower*([1,2,5,10].find(step=>step*gridPower>=unit*60)||10);
      const gridGroup=svgNode('g',{'class':'pv-grid','aria-hidden':'true'});
      const gridOrigin=proj.project([0,0]);
      const x0=gridOrigin[0]+Math.floor((view.x-gridOrigin[0])/grid)*grid,y0=gridOrigin[1]+Math.floor((view.y-gridOrigin[1])/grid)*grid;
      for(let x=x0;x<view.x+view.w;x+=grid)gridGroup.append(svgNode('line',{x1:x,y1:view.y,x2:x,y2:view.y+view.h,'vector-effect':'non-scaling-stroke'}));
      for(let y=y0;y<view.y+view.h;y+=grid)gridGroup.append(svgNode('line',{x1:view.x,y1:y,x2:view.x+view.w,y2:y,'vector-effect':'non-scaling-stroke'}));content.append(gridGroup);
      drawGeometry(content,plan.site,proj.project,'pv-site');if(plan.buildable)drawGeometry(content,plan.buildable,proj.project,'pv-buildable');
      if(visible.spacing)for(const zone of plan.separation_zones||[]){const shape=drawGeometry(content,zone.geometry,proj.project,'pv-spacing'+(selectedBuilding===zone.building_id?' is-active':''));if(shape)shape.append(svgNode('title',{},`${zone.building_id} 자기높이 참고영역 · 참고거리 ${fmt(zone.required_distance_m)}m · 법규 미확정`));}
      for(const building of plan.buildings||[]){
        const floorPlan=planFor(building,floorSelect.value),group=svgNode('g',{'class':'pv-building'+(selectedBuilding===building.id?' is-selected':'')+(!floorPlan?' is-floor-absent':''),'data-building-id':building.id,role:'button',tabindex:0,'aria-label':`${building.label||building.id}, ${fmt(building.storeys)}층, ${fmt(building.total_units)}세대`});
        drawGeometry(group,floorPlan?.outline||building.geometry,proj.project,'pv-building-outline');
        if(visible.components&&floorPlan){
          for(const component of floorPlan.components||[]){const shape=drawGeometry(group,component.geometry,proj.project,componentClass(component));if(shape)shape.append(svgNode('title',{},component.kind==='UNIT'?`${component.type_label||'유형 미정'}형 단위세대`:component.kind==='CORE'?'코어':component.kind||'공용'));}
          // Labels sit above all registered shapes, including stairs/elevators.
          for(const component of floorPlan.components||[])if(component.label_point&&['UNIT','CORE'].includes(component.kind)){
            const cb=bounds([component.geometry]);if(!cb||(cb.xmax-cb.xmin)/unit<35||(cb.ymax-cb.ymin)/unit<15)continue;
            const [x,y]=proj.project(component.label_point);label(group,x,y,component.kind==='CORE'?'코어':component.type_label==null?'세대':`${component.type_label}형`,'pv-component-label'+(component.kind==='CORE'?' pv-core-label':String(component.type_label)==='84'?' pv-type-84':''),10);
          }
        }
        group.append(svgNode('title',{},`${building.label||building.id} · ${fmt(building.storeys)}층 · ${fmt(building.total_units)}세대`));content.append(group);
        if(visible.labels){
          const b=bounds([floorPlan?.outline||building.geometry]);if(!b)continue;
          const p=building.label_point||[(b.xmin+b.xmax)/2,(b.ymin+b.ymax)/2],[x]=proj.project(p),y=proj.project([p[0],b.ymax])[1]-unit*20;
          if((b.xmax-b.xmin)/unit<36&&selectedBuilding!==building.id)continue;
          label(content,x,y,building.label||building.id,'pv-building-label',15);
          if((b.xmax-b.xmin)/unit>=85||selectedBuilding===building.id)label(content,x,y+unit*15,`${fmt(building.storeys)}층 · ${fmt(building.total_units)}세대${floorSelect.value&&!floorPlan?' · 해당 층 없음':''}`,'pv-building-subtitle',10);
        }
      }
      if(visible.measurements&&(selectedBuilding||home.w/view.w>=2.5))for(const check of plan.measurements||[]){
        if(selectedBuilding&&check.source_building_id!==selectedBuilding&&check.target_building_id!==selectedBuilding)continue;
        const witness=geometry(check.geometry_witness);if(witness?.type!=='LineString'||witness.coordinates?.length<2)continue;
        const path=drawGeometry(content,witness,proj.project,'pv-measure'+(check.model_status==='FAIL'?' is-fail':''));
        if(path)path.append(svgNode('title',{},`${check.source_building_id} → ${check.target_building_id} · ${check.rule||''} · 측정 ${fmt(check.measured_distance_m)}m / 기준 ${fmt(check.required_distance_m)}m`));
        const a=proj.project(witness.coordinates[0]),b=proj.project(witness.coordinates[witness.coordinates.length-1]);for(const point of [a,b])content.append(svgNode('circle',{cx:point[0],cy:point[1],r:unit*2.5,'class':'pv-measure-end'}));
        label(content,(a[0]+b[0])/2,(a[1]+b[1])/2-unit*7,`${metres(check.measured_distance_m)} / 기준 ${metres(check.required_distance_m)}`,'pv-measure-label',10);
      }
      svg.replaceChildren(content);gridLabel.textContent=`격자 ${fmt(grid)}m · 북쪽 ↑`;
      const scaleBase=10**Math.floor(Math.log10(unit*110)),scaleM=scaleBase*([5,2,1].find(v=>v*scaleBase<=unit*130)||1);scaleLine.style.width=`${scaleM/unit}px`;scaleText.textContent=`${fmt(scaleM)} m`;
      renderBuildingDetail();
    }
    function renderBuildingDetail(){
      const building=(plan?.buildings||[]).find(b=>b.id===selectedBuilding);detail.hidden=!building;detail.replaceChildren();if(!building)return;
      const head=text('div',null,'pv-detail-heading');head.append(text('strong',building.label||building.id),button('×',()=>{selectedBuilding=null;draw();}));head.lastChild.setAttribute('aria-label','동 상세 닫기');detail.append(head);
      const dl=text('dl');for(const [name,value] of [['층수',`${fmt(building.storeys)}층`],['높이',`${fmt(building.height_m)} m`],['세대수',`${fmt(building.total_units)}세대`]]){dl.append(text('dt',name),text('dd',value));}detail.append(dl);
      const floorPlan=planFor(building,floorSelect.value);detail.append(text('p',floorPlan?`표시 평면: ${floorSelect.value?floorSelect.value+'층':'대표 기준층'} · ${floorPlan.floor_nos?.length?floorPlan.floor_nos.join(', ')+'층에 사용':'사용층 미정'}`:'이 동에는 선택한 층의 평면이 없습니다.'));
      if(visible.measurements)detail.append(text('small','선택한 동과 관련된 측정선만 표시합니다.'));
    }
    function renderMetrics(){
      const m=plan.metrics||{};metrics.replaceChildren();
      const floorRange=m.min_storeys==null&&m.max_storeys==null?'미정':m.min_storeys===m.max_storeys?`${fmt(m.max_storeys)}층`:`${fmt(m.min_storeys)}–${fmt(m.max_storeys)}층`;
      for(const [name,value] of [['총 세대수',`${fmt(m.total_units)} 세대`],['주동',`${fmt(m.building_count)} 동`],['층수',floorRange],['모델 대지면적',m.model_site_area_m2==null?'미정':`${fmt(m.model_site_area_m2)} ㎡`],['외곽 건폐 지표',m.model_footprint_coverage_pct==null?'미정':`${fmt(m.model_footprint_coverage_pct)} %`],['층 외곽 면적비',m.model_floor_outline_ratio_pct==null?'미정':`${fmt(m.model_floor_outline_ratio_pct)} %`]]){const item=text('div');item.append(text('span',name),text('strong',value));metrics.append(item);}
      notesBody.replaceChildren(text('p','외곽 건폐 지표·층 외곽 면적비는 서버 형상 원장의 비교 지표이며 법정 건폐율·용적률이 아닙니다.'));
      const list=text('dl',null,'pv-regulatory-metrics');for(const [name,value] of [['법정 건폐율',m.regulatory_coverage_pct==null?'미정':fmt(m.regulatory_coverage_pct)+' %'],['법정 용적률',m.regulatory_far_pct==null?'미정':fmt(m.regulatory_far_pct)+' %'],['주차 요구',m.parking_required==null?'미정':fmt(m.parking_required)+' 대'],['실제 주차 공급',m.parking_supply==null?'미정':fmt(m.parking_supply)+' 대']])list.append(text('dt',name),text('dd',value));notesBody.append(list);
      if(plan.measurement_omitted_count)notesBody.append(text('p',`거리 검사 중 ${fmt(plan.measurement_omitted_count)}건은 측정선 표시에서 생략되었습니다. 표시된 측정선만으로 전체 인동거리 충족을 확정하지 않습니다.`));
      for(const note of plan.notes||[])notesBody.append(text('p',String(note)));
      for(const source of plan.sources||[]){const title=typeof source==='string'?source:source.title||source.id||'출처';const href=source?.reference||source?.url;let parsed;try{parsed=new URL(href);}catch{}if(parsed&&['https:','http:'].includes(parsed.protocol)){const a=text('a',title);a.href=parsed.href;a.target='_blank';a.rel='noopener noreferrer';notesBody.append(a);}else notesBody.append(text('p',title));}
      if(plan.guidance){
        const guidance=plan.guidance,section=text('details',null,'pv-guidance');section.append(text('summary','LH 지침·표준상세도 연결'),text('p',guidance.notice||'지침 적용성·현행성은 미검수이며 법규 적합성은 미확정입니다.'));
        const statuses={DRAWING_PRESENT:'표시 형상 연결',PARTIAL:'일부 연결',NOT_APPLIED:'미적용',REFERENCE_ONLY:'참고자료'};
        for(const item of guidance.items||[]){const row=text('div',null,'pv-guidance-item');row.append(text('strong',`${item.title||item.id} · ${statuses[item.status]||'미검수'}`),text('p',item.detail||''));
          const references=(item.locators||[]).map(locator=>[locator.clause,locator.drawing_number,locator.pdf_page_1based!=null?`PDF ${locator.pdf_page_1based}쪽`:null].filter(Boolean).join(' · ')).filter(Boolean);if(references.length)row.append(text('small',references.join(' / ')));section.append(row);}
        for(const source of guidance.sources||[])section.append(text('p',[source.verified_title,source.edition,source.effective_date_in_source,source.filename_version].filter(Boolean).join(' · ')));
        notesBody.append(section);
      }
      const old=legend.querySelector('[data-buildable-legend]');old?.remove();if(plan.buildable){const item=text('span');item.dataset.buildableLegend='true';item.append(text('i',null,'pv-swatch pv-swatch-buildable'),document.createTextNode('서버 제공 가용경계'));legend.append(item);}
    }
    function select(key){
      const row=candidates.find(c=>c.key===key);if(!row)return false;
      const changed=activeKey!==key||plan!==row.plan_view;activeKey=key;plan=row.plan_view;proj=projection(plan);title.textContent=row.label||'배치도';badge.textContent=row.trial?'시험 주동 · 임시 열람':'배치 후보 · 검토용';
      tabs.replaceChildren();for(const [i,candidate] of candidates.entries()){const tab=button(`대안 ${String(i+1).padStart(2,'0')} · ${fmt(candidate.plan_view.metrics?.total_units)}세대`,()=>select(candidate.key));tab.dataset.planKey=candidate.key;tab.setAttribute('aria-pressed',String(candidate.key===key));tabs.append(tab);}
      if(changed){selectedBuilding=null;const floors=[...new Set((plan.buildings||[]).flatMap(b=>(b.plans||[]).flatMap(p=>p.floor_nos||[])))].filter(Number.isFinite).sort((a,b)=>a-b);floorSelect.replaceChildren();const typical=text('option','대표 기준층');typical.value='';floorSelect.append(typical);for(const floor of floors){const option=text('option',`${floor}층`);option.value=String(floor);floorSelect.append(option);}renderMetrics();fit();}else draw();root.dispatchEvent(new CustomEvent('planselect',{bubbles:true,detail:{key}}));return true;
    }
    function clear(){candidates=[];activeKey=null;plan=null;proj=null;view=null;home=null;selectedBuilding=null;root.hidden=true;root.classList.remove('is-expanded');expand.textContent='화면 가득 보기';tabs.replaceChildren();svg.replaceChildren();detail.replaceChildren();detail.hidden=true;}
    const observer=typeof ResizeObserver==='function'?new ResizeObserver(()=>{if(plan)fit();}):null;observer?.observe(svg);
    return {setCandidates(rows,preferredKey){candidates=(rows||[]).filter(row=>row.plan_view?.version==='architectural-plan-1');if(!candidates.length){clear();return;}root.hidden=false;select(candidates.some(row=>row.key===preferredKey)?preferredKey:candidates.some(row=>row.key===activeKey)?activeKey:candidates[0].key);},select,clear,destroy(){observer?.disconnect();if(frame)cancelAnimationFrame(frame);root.remove();},get selectedKey(){return activeKey;}};
  }
  window.sitePlanView={create,thumbnail};
})();
