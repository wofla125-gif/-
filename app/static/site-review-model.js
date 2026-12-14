'use strict';
// Bibliographic triage only. No text extraction, numeric limits or applicability decisions.
((root) => {
  const compact = value => String(value || '').normalize('NFKC').replace(/\s+/g, '');
  const plan = /지구\s*단위\s*계획|지구계획|상세계획/;
  function identities(sheet) {
    const names = [];
    for (const d of sheet?.designations || []) {
      if (!/지구단위계획|공공주택지구|택지개발지구|도시개발구역/.test(compact(d.name))) continue;
      if (/해제|예정|수립중|미수립|검토중|입안|구상/.test(compact(d.name))) continue;
      for (const m of String(d.name).matchAll(/[（(]([^()（）]+)[）)]/g)) {
        const name = compact(m[1]).replace(/(?:공공주택지구|택지개발지구|도시개발구역|지구)$/, '');
        if (/^[가-힣0-9·-]{2,30}$/.test(name) && !/제한|보호|예정|해제|저촉|접함|일부|전부|수립|입안/.test(name)) names.push(name);
      }
    }
    return [...new Set(names)];
  }
  function jurisdictions(sheet){return [...String(sheet?.location||'').matchAll(/(?:^|\s)([가-힣]{2,10})(?:시|군|구)(?=\s|$)/g)].map(m=>m[1]);}
  function classify(source, names, municipalities=[]) {
    const title = compact(source.title);
    if (!plan.test(title)) return 'OTHER_EVIDENCE';
    if (!names.length) return 'UNRESOLVED';
    // Compare named plan tokens rather than substring matches (교산 != 교산2).
    const tokens = [...title.matchAll(/([가-힣0-9·-]{2,40}?)(?:공공주택지구|택지개발지구|도시개발구역|지구)/g)].map(m => m[1]);
    if (tokens.some(t => names.some(n => t === n || municipalities.some(city=>t===city+n)))) return 'SAME_NAME';
    if (tokens.some(t => names.some(n => t.endsWith(n)))) return 'UNRESOLVED';
    if (tokens.some(t => !/계획|관리|변경|결정|단위|승인/.test(t))) return 'OTHER_NAME';
    return 'UNRESOLVED';
  }
  function summarize(rows, date) {
    const sources = new Map(), parcels = [];
    for (const row of rows) {
      const names = identities(row.sheet);
      parcels.push({pnu:row.pnu, location:row.sheet?.location || row.pnu, state:row.state,
        sheetStatus:row.sheet?.status, reference:row.sheet?.reference, names,
        designations:(row.sheet?.designations || []).filter(d => d.group === 'NATIONAL_PLANNING_ACT').map(d => d.name)});
      for (const s of row.sources || []) {
        if (s.provider !== 'EUM') continue;
        const key = `${s.provider}:${s.record_id}`, relation = classify(s, names, jurisdictions(row.sheet));
        const old = sources.get(key) || {key, title:s.title, reference:s.reference, issued_on:s.issued_on,
          effective_on:s.effective_on, collection_status:s.collection_status, relations:[], plan_seen:false};
        old.plan_seen ||= plan.test(compact(s.title));
        if (['title','reference','issued_on','effective_on'].some(k=>(old[k]||null)!==(s[k]||null))) old.metadata_conflict=true;
        old.relations.push({pnu:row.pnu, relation});sources.set(key,old);
      }
    }
    const grouped = {SAME_NAME:[],OTHER_NAME:[],UNRESOLVED:[]};
    for (const s of sources.values()) {
      if(!s.plan_seen)continue;
      const relations = [...new Set(s.relations.map(r => r.relation))];
      // Mixed parcel identities stay explicit; no source is silently discarded.
      const bucket = s.metadata_conflict ? 'UNRESOLVED' : relations.includes('SAME_NAME') ? 'SAME_NAME' : relations.every(r => r === 'OTHER_NAME') ? 'OTHER_NAME' : 'UNRESOLVED';
      s.future = Boolean(date && ((s.issued_on && s.issued_on > date) || (s.effective_on && s.effective_on > date)));
      grouped[bucket].push(s);
    }
    return {parcels, grouped, numeric_limits_applied:false};
  }
  const api = {identities,jurisdictions,classify,summarize};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.siteReviewModel = api;
})(typeof window !== 'undefined' ? window : globalThis);
