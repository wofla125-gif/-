const {test}=require('node:test'),assert=require('node:assert/strict');
const m=require('../app/static/site-review-model.js');
const sheet=name=>({location:'경기도 하남시 합성동',designations:[{name,group:'NATIONAL_PLANNING_ACT'}]});
test('only named current designations produce leads',()=>{
 assert.deepEqual(m.identities(sheet('지구단위계획구역(교산지구)')),['교산']);
 for(const name of ['지구단위계획구역','지구단위계획구역(교산지구)(해제)','지구단위계획구역(교산지구)(수립중)','지구단위계획구역(일부저촉)','지구단위계획구역(미수립)','지구단위계획구역(입안중)'])assert.deepEqual(m.identities(sheet(name)),[]);
});
test('교산 and other named plans are separate, numeric and generic names uncertain',()=>{
 const classify=title=>m.classify({title},['교산'],['하남']);
 assert.equal(classify('하남교산 공공주택지구 지구계획 변경(5차) 승인'),'SAME_NAME');
 assert.equal(classify('하남 도시관리계획(지구단위계획:교산지구) 결정'),'SAME_NAME');
 assert.equal(classify('하남교산2 공공주택지구 지구계획 변경'),'OTHER_NAME');
 assert.equal(classify('하남감일 공공주택지구 지구계획 변경'),'OTHER_NAME');
 assert.equal(classify('하남미사 공공주택지구 지구단위계획 변경'),'OTHER_NAME');
 for(const name of ['신교산','서교산','가교산'])assert.equal(classify(name+' 공공주택지구 지구계획'),'UNRESOLVED');
 assert.equal(m.classify({title:'하남교산 공공주택지구 지구계획'},['교산']),'UNRESOLVED');
 assert.equal(classify('도시관리계획(지구단위계획) 결정'),'UNRESOLVED');
 assert.equal(m.classify({title:'하남교산 공공주택지구 지구계획'},[]),'UNRESOLVED');
});
test('mixed parcel matches keep exact per-parcel links and never apply numbers',()=>{
 const source={provider:'EUM',record_id:'1',title:'하남교산 공공주택지구 지구계획 변경',reference:'https://www.eum.go.kr/a',issued_on:'2026-10-28',candidates:[{value:500}],body:'PRIVATE_RAW'};
 const rows=['교산','감일'].map((name,i)=>({pnu:String(i),sheet:sheet(`지구단위계획구역(${name}지구)`),sources:[source]}));
 const data=m.summarize(rows,'2026-10-27');assert.equal(data.numeric_limits_applied,false);assert.equal(data.grouped.SAME_NAME.length,1);
 assert.deepEqual(data.grouped.SAME_NAME[0].relations,[{pnu:'0',relation:'SAME_NAME'},{pnu:'1',relation:'OTHER_NAME'}]);
 assert.equal(data.grouped.SAME_NAME[0].future,true);assert(!JSON.stringify(data).includes('PRIVATE_RAW'));assert(!JSON.stringify(data).includes('500'));
});
test('missing sheet, duplicate sources and no plan do not imply absence or suitability',()=>{
 const s={provider:'EUM',record_id:'1',title:'하남교산 공공주택지구 지구계획'};
 const d=m.summarize([{pnu:'1',state:'FAILED',sources:[s,s]}],null);
 assert.equal(d.grouped.UNRESOLVED.length,1);assert.equal(d.numeric_limits_applied,false);assert.deepEqual(d.parcels[0].names,[]);
});
test('same ID with conflicting title or dates requires requery, action bundles are not plan documents',()=>{
 const s={provider:'EUM',record_id:'1',title:'하남감일 공공주택지구 지구계획',issued_on:'2026-10-01'};
 const d=m.summarize([{pnu:'1',sheet:sheet('지구단위계획구역(교산지구)'),sources:[s]}, {pnu:'2',sheet:sheet('지구단위계획구역(교산지구)'),sources:[{...s,title:'하남교산 공공주택지구 지구계획'}]}],null);
 assert.equal(d.grouped.SAME_NAME.length,0);assert.equal(d.grouped.UNRESOLVED[0].metadata_conflict,true);
 const action=m.summarize([{pnu:'1',sheet:sheet('지구단위계획구역(교산지구)'),sources:[{...s,provider:'EUM_ZONE'}]}],null);
 assert.equal(Object.values(action.grouped).flat().length,0);
 const renamed=m.summarize([{pnu:'1',sheet:sheet('지구단위계획구역(교산지구)'),sources:[{...s,title:'다른 고시'}, {...s,title:'교산지구 지구계획'}]}],null);
 assert.equal(renamed.grouped.SAME_NAME.length,0);assert.equal(renamed.grouped.UNRESOLVED[0].metadata_conflict,true);
});
