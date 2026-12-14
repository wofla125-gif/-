'use strict';
(() => {
  const MIN_ZOOM=17,LABEL_ZOOM=19,MAX_PAGES=6,DELAY=450;
  let timer=null,generation=0,lastBounds=null,failed=false,lastStarted=0,loading=false;
  if(!map)return;
  const hint=document.createElement('div');hint.className='parcel-map-status';hint.setAttribute('role','status');
  document.querySelector('.map-wrap').append(hint);
  L.control.scale({imperial:false,maxWidth:100,position:'bottomright'}).addTo(map);
  function note(text){hint.textContent=text;}
  function readyNote(){note(features.size?`지적 ${features.size}건 · ${map.getZoom()<LABEL_ZOOM?'더 확대하면 지번·지목 표시':'겹치는 지번은 필지에 마우스를 올려 확인'}`:'이 화면에서 조회된 지적이 없습니다.');}
  // Let the in-flight request settle before starting another viewport. Browser abort
  // cannot guarantee cancellation of the server's upstream request.
  function cancel(){clearTimeout(timer);timer=null;generation++;}
  function reset(){cancel();lastBounds=null;failed=false;}
  function labels(){
    if(!parcelLayer)return;
    const occupied=[];let count=0;
    const layers=parcelLayer.getLayers().sort((a,b)=>Number(selected.has(b.feature.properties.pnu))-Number(selected.has(a.feature.properties.pnu)));
    for(const layer of layers){
      const f=layer.feature,p=f.properties,content=document.createTextNode(p.map_label||p.label||p.pnu);
      let permanent=false;
      if(map.getZoom()>=LABEL_ZOOM&&count<120){
        const center=layer.getCenter(),pos=map.latLngToContainerPoint(center),size=map.getSize();
        const width=Math.min(180,content.textContent.length*8+12),box=[pos.x-width/2,pos.y-10,pos.x+width/2,pos.y+10];
        if(pos.x>=0&&pos.y>=0&&pos.x<=size.x&&pos.y<=size.y&&!occupied.some(b=>box[0]<b[2]&&box[2]>b[0]&&box[1]<b[3]&&box[3]>b[1])){permanent=true;occupied.push(box);count++;}
      }
      layer.unbindTooltip();layer.bindTooltip(content,{permanent,direction:permanent?'center':'auto',className:permanent?'parcel-map-label':'',interactive:false,opacity:1});
    }
  }
  function schedule(){
    cancel();labels();
    if(map.getZoom()<MIN_ZOOM){lastBounds=null;features.clear();renderParcels();$('parcel-pages').replaceChildren();note('더 확대하면 지적 경계가 자동 표시됩니다.');return;}
    if(!status?.provider_configured||connectionLost){note('지적 조회는 브이월드 연결 후 사용할 수 있습니다.');return;}
    if(status.parcel_viewport_version!=='viewport-1'){note('자동 지적 표시 업데이트가 준비됐습니다. 서버를 다시 시작하면 적용됩니다.');return;}
    if(document.hidden||!$('map').getClientRects().length)return;
    const bounds=map.getBounds();
    if(lastBounds?.contains(bounds)&&!failed){readyNote();return;}
    if(loading)return;
    timer=setTimeout(()=>load(bounds),Math.max(DELAY,1500-(Date.now()-lastStarted)));
  }
  async function load(bounds){
    const token=generation;lastStarted=Date.now();loading=true;
    const params=new URLSearchParams({west:bounds.getWest(),south:bounds.getSouth(),east:bounds.getEast(),north:bounds.getNorth()});
    const gathered=new Map();failed=false;note('화면 안의 지적 경계를 불러오는 중…');
    try{
      let pages=1,total=0;
      for(let page=1;page<=Math.min(pages,MAX_PAGES);page++){
        if(document.hidden||!$('map').getClientRects().length)return;
        const data=await api(`/api/parcels/viewport?${params}&page=${page}`);
        if(token!==generation)return;
        pages=Number(data.pages)||1;total=Number(data.total)||0;
        for(const f of data.collection.features){f._acquired_on=new Date().toISOString().slice(0,10);gathered.set(f.properties.pnu,f);}
      }
      if(token!==generation)return;
      features=gathered;lastBounds=pages<=MAX_PAGES?bounds:null;
      if(features.size)$('map-empty').hidden=true;
      for(const [pnu,f] of features)if(selected.has(pnu))selectedFeatures.set(pnu,structuredClone(f));
      renderParcels();renderSelection();$('parcel-pages').replaceChildren();
      if(pages>MAX_PAGES)note(`지적 ${gathered.size}/${total}건 표시 · 밀집 지역은 더 확대하세요.`);else readyNote();
    }catch(e){if(e.name!=='AbortError'&&token===generation){failed=true;lastBounds=null;features.clear();renderParcels();note(e.message+' · 이동하거나 클릭하면 다시 조회합니다.');}}
    finally{loading=false;if(token!==generation)schedule();}
  }
  window.siteParcelMap={schedule,reset,labels};
  map.on('movestart',cancel);map.on('moveend',schedule);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)cancel();else schedule();});
  schedule();
})();
