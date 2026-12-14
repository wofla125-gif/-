"""All renderers consume the same sealed summary. They never calculate dwelling/parking ledgers."""
import base64,csv,hashlib,html,io,json,zipfile
import ezdxf
from shapely import constrained_delaunay_triangles
from shapely.geometry import shape,mapping
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from .geometry import canonical_hash,GeometryError

def js(v):return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def text(v):return '미정' if v is None else str(v)
def polygons(g):return [g['coordinates']] if g['type']=='Polygon' else g['coordinates']

def unit_types(ledger):
    if not ledger:return []
    keys=set((ledger.get('unit_counts') or {}).keys())
    for floor in ledger.get('floors',[]):keys.update((floor.get('unit_counts') or {}).keys())
    return sorted(keys,key=lambda key:str(key))

def unit_label(key):return str(key)+'형' if str(key).replace('.','',1).isdigit() else str(key)

def floor_unit_count(floor,key):
    counts=floor.get('unit_counts')
    return counts.get(key,0) if counts is not None else None

def svg(summary,level=None):
    rows=[r for r in summary['geometry_objects'] if (r['level_id']==level if level else r['kind'] in ['SITE','GROUND_FLOOR','GROUND_CORE'])]
    colors={'SITE':'#f6f8f4','GROUND_FLOOR':'#c3d8c5','GROUND_CORE':'#d3ac6d','BASEMENT':'#f6f8f4','AISLE':'#e0e7e8','WALKWAY':'#c2dce7','SLAB':'none','OPENING':'white','RESERVATION':'#7e8b84','CHARGER':'#9cae5c','ACCESS':'#d5e4f0'}
    priority={'SITE':0,'BASEMENT':0,'SLAB':1,'AISLE':2,'WALKWAY':3,'OPENING':4,'STALL':5,'RESERVATION':6}
    rows=sorted(rows,key=lambda r:priority.get(r['kind'],5));parts=[];points=[]
    for r in rows:
        ps=polygons(r['geometry']);d=' '.join(' '.join('M'+' L'.join(f'{x},{-y}' for x,y in ring)+' Z' for ring in p) for p in ps)
        points.extend(p for poly in ps for ring in poly for p in ring)
        fill=({'PASS':'#add0b6','FAIL':'#e3aaa4','UNKNOWN':'#e5d391'}.get(r['status'],'#ddd') if r['kind']=='STALL' else colors.get(r['kind'],'#b5c6b8'))
        parts.append(f'<path data-id="{html.escape(r["id"],quote=True)}" d="{d}" fill="{fill}" stroke="#63756a" stroke-width=".35" fill-rule="evenodd"><title>{html.escape(r["id"])}</title></path>')
    if points:
        xs,ys=zip(*points);x,y,X,Y=min(xs),min(ys),max(xs),max(ys);pad=max(X-x,Y-y)*.025 or 1;view=f'{x-pad} {-Y-pad} {X-x+2*pad} {Y-y+2*pad}'
    else:view='0 0 100 30'
    label=f'{summary["project"]["data_class"]} / {summary["status"]} / 모델 {summary.get("model_review",{}).get("status","미정")} / {level or "지상"} / m, xy / {summary["sha256"]}'
    return f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{html.escape(label,quote=True)}" viewBox="{view}"><title>{html.escape(label)}</title><metadata>{html.escape(js({k:summary[k] for k in ["project","scope","coordinate_reference","sha256"]}))}</metadata>{"".join(parts)}</svg>'

def meshes(summary):
    result=[];total=0
    def prism(oid,geometry,z0,z1,kind):
        nonlocal total
        g=shape(geometry);faces=[]
        for p in ([g] if g.geom_type=='Polygon' else list(g.geoms)):
            p=orient(p,sign=1)
            for t in constrained_delaunay_triangles(p).geoms:
                q=list(orient(t,sign=1).exterior.coords)[:3]
                faces.extend([[[x,y,z1] for x,y in q],[[x,y,z0] for x,y in reversed(q)]])
            for ring in [p.exterior,*p.interiors]:
                for a,b in zip(ring.coords,list(ring.coords)[1:]):
                    A=[*a,z0];B=[*b,z0];C=[*b,z1];D=[*a,z1];faces.extend([[A,B,C],[A,C,D]])
        total+=len(faces)
        if total>150000:raise GeometryError('EXPORT_LIMIT','3D 출력 면 수 한도를 초과했습니다.')
        result.append({'id':oid,'kind':kind,'triangles':faces})
    for f in summary['scene']['floors']:prism(f"{f['building_id']}/floor/{f['floor_no']}",f['geometry'],f['z_bottom_m'],f['z_top_m'],'GROUND_MASS')
    parking=summary['parking_details']
    if parking:
        for s in parking['slabs']:
            solid=shape(s['geometry']).difference(unary_union([shape(o['geometry']) for o in s['openings']]))
            if not solid.is_empty:prism(s['id'],mapping(solid),s['z_bottom_m'],s['z_top_m'],'SLAB_MODEL')
        for ramp in parking['input']['ramps']:
            faces=[];half=ramp['width_m']/2
            for a,b in zip(ramp['centerline'],ramp['centerline'][1:]):
                A=[a[0],a[1]-half,a[2]];B=[b[0],b[1]-half,b[2]];C=[b[0],b[1]+half,b[2]];D=[a[0],a[1]+half,a[2]];faces.extend([[A,B,C],[A,C,D]])
            result.append({'id':ramp['id'],'kind':'RAMP_SURFACE_MODEL','triangles':faces})
    return result

def dxf(summary,mass):
    doc=ezdxf.new('R2010');doc.units=6;doc.header['$INSBASE']=(0.,0.,0.);doc.appids.add('SITEAPP');msp=doc.modelspace()
    def layer(name):
        if name not in doc.layers:doc.layers.add(name)
        return name
    def identify(e,meta):
        value=base64.b64encode(js(meta).encode()).decode();tags=[(1000,value[i:i+240]) for i in range(0,len(value),240)]
        # AutoCAD allows 16KiB XDATA per entity. Reserve at most half, using a
        # conservative two-byte string representation plus app/tag overhead.
        if 64+sum(8+2*len(chunk) for _,chunk in tags)>8192:
            raise GeometryError('DXF_METADATA_LIMIT','DXF 객체 식별 정보가 보수적 용량 한도를 초과했습니다. 상세 정보는 공통 요약 파일을 사용하세요.')
        e.set_xdata('SITEAPP',tags)
    reference={k:summary[k] for k in ['project','status','scope','coordinate_reference','selection','integration','sha256']}
    review=summary.get('model_review')
    if review:reference['model_review']={k:review[k] for k in ['status','basis','actual_approval']}|{'details_file':'common-summary.json'}
    point=msp.add_point((0,0,0),dxfattribs={'layer':layer('REFERENCE')});identify(point,reference)
    for r in summary['geometry_objects']:
        for part,poly in enumerate(polygons(r['geometry'])):
            for ring_index,ring in enumerate(poly):
                e=msp.add_polyline3d([(x,y,r['z_m']) for x,y in ring[:-1]],close=True,dxfattribs={'layer':layer(r['kind'])})
                identify(e,{k:r[k] for k in ['id','kind','level_id','status']}|{'part':part,'ring':ring_index,'hole':ring_index>0})
    if summary['parking_details']:
        for ramp in summary['parking_details']['input']['ramps']:
            e=msp.add_polyline3d(ramp['centerline'],dxfattribs={'layer':layer('RAMP_CENTERLINE')});identify(e,{'id':ramp['id'],'kind':'RAMP_CENTERLINE'})
    for m in mass:
        for index,t in enumerate(m['triangles']):
            e=msp.add_3dface(t,dxfattribs={'layer':layer('MASS_3D')});identify(e,{'id':m['id'],'kind':m['kind'],'triangle':index})
    out=io.StringIO();doc.write(out);return out.getvalue().encode('utf-8')

def table(headers,rows):
    return '<table><thead><tr>'+''.join('<th>'+html.escape(str(v))+'</th>' for v in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(text(v))+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'

CSS='body{font:15px/1.65 system-ui;color:#243d31;max-width:1080px;margin:32px auto;padding:0 24px}h1{font-size:28px}h2{margin-top:32px}table{border-collapse:collapse;width:100%;font-size:12px}td,th{border:1px solid #d4ddd5;padding:7px;text-align:left;overflow-wrap:anywhere}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 monospace;background:#f5f7f3;padding:12px}.warning{background:#fff0cd;padding:18px;border-left:5px solid #bc8435}svg{width:100%;max-height:440px;background:#f6f8f4}.identity{overflow-wrap:anywhere;font-size:12px}@media print{body{margin:0;font-size:10pt}h2{break-after:avoid}tr{break-inside:avoid}svg{max-height:260px}pre{font-size:8pt}}'
CSP="default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'none'; base-uri 'none'; form-action 'none'"

def report(summary):
    s=summary;g=s['ground_ledger'];p=s['parking_ledger'];parking=s['parking_details'];h=html.escape;types=unit_types(g)
    body=f'<h1>{h(s["project"]["name"])} · 통합 기획 기록</h1><div class="warning"><b>{h(s["project"]["data_class"])} / {h(s["status"])}</b><p>실제 인허가·구조 안전·최대 세대수/주차수 승인 결과가 아닙니다.</p></div>'
    review=s.get('model_review')
    if review:
        body+='<h2>입력 모델 판정: '+h(review['status'])+'</h2><p>알려진 위반은 미정 항목과 별도로 표시합니다. 과거 출력은 저장 당시 판정이며 실제 승인 결과가 아닙니다.</p>'
        body+=table(['범위','검사','판정','사유'],[[c['scope'],c['rule_id'],c['status'],c['reason']] for c in review['checks'] if c['status'] not in ['PASS','NOT_APPLICABLE']])
    body+=table(['항목','공통 원장 값'],[['사업 주소',s['project']['input_address']],['생성일 UTC',s['created_at']],['법규 기준일',s['rule_reference_date']],['세대수',g['total_units'] if g else None],*[[unit_label(key),(g.get('unit_counts') or {}).get(key)] for key in types],['층내 모델 통과',p['local_model_verified_count'] if p else None],['연결 모델 유효',p['connected_model_verified_count'] if p else None],['시험 요구',p['test_required'] if p else None],['시험 부족',p['test_shortage'] if p else None],['실제 유효 주차 공급',None],['구조 안전','NOT_EVALUATED'],['확정 굴착량',None]])
    body+='<h2>배치도</h2>'+svg(s)
    if g and g.get('owner_reviewed_area_basis'):
        basis=g['owner_reviewed_area_basis']
        body+='<h2>소유자 검토 조건부 면적 산정</h2><p>다음 값은 연결된 검토 조건의 계산입니다. 법정 면적·건폐율·용적률 확정값이 아닙니다.</p>'
        body+=table(['항목','공통 원장 값'],[['산정 대지면적 ㎡',basis['site_area_m2']],['건폐 산정면적 ㎡',basis['coverage_area_m2']],['용적 산정면적 ㎡',basis['far_area_m2']],['조건부 건폐율 %',g['owner_reviewed_coverage_pct']],['조건부 용적률 %',g['owner_reviewed_far_pct']],['규칙 버전',basis['ruleset_id']],['규칙 해시',basis['ruleset_sha256']]])
        body+=table(['동 ID','층','조건부 용적 산정 ㎡'],[[f['building_id'],f['floor_no'],f.get('owner_reviewed_far_basis_m2')] for f in g['floors']])
    body+='<h2>동별·층별 세대·면적 원장</h2>'+table(['동 ID','층','용도','하부 z m','상부 z m','외곽 ㎡','용적 시험 산정 ㎡',*[unit_label(key) for key in types]],[[f['building_id'],f['floor_no'],f['kind'],f['z_bottom_m'],f['z_top_m'],f['outline_area_m2'],f['far_basis_m2'],*[floor_unit_count(f,key) for key in types]] for f in g['floors']] if g else [])
    if parking:
        for f in parking['levels']:
            body+='<h2>'+h(f['id'])+' · 지하층 기획도</h2>'+svg(s,f['id'])+table(['층','하부 z m','천장 z m','층내 통과','지상 연결'],[[f['id'],f['floor_z_m'],f['ceiling_z_m'],f['local_model_verified_count'],f['connected_model_verified_count']]])
        body+='<h2>종류별 시험 요구와 연결 공급</h2>'+table(['종류','요구','연결 모델 공급','판정'],[[q['kind'],q['required'],q['provided'],q['status']] for q in p['quotas']])
    body+='<h2>미검증·가정·제외 범위</h2><ul>'+''.join('<li>'+h(v)+'</li>' for v in s['unknown_reasons'])+'</ul>'
    body+='<h2>법규 근거와 사용자 인센티브</h2><p>법정 기준과 가정은 분리하며 미정 값을 0으로 바꾸지 않습니다.</p><pre>'+h(json.dumps({'rules':s['rules'],'incentive_comparison':s['incentive_comparison']},ensure_ascii=False,indent=2))+'</pre>'
    body+='<h2>선택 버전·좌표와 재현 정보</h2><pre>'+h(json.dumps({k:s[k] for k in ['selection','integration','coordinate_reference','reinspection','versions','resume_archive_sha256','ifc_status']},ensure_ascii=False,indent=2))+'</pre>'
    body+='<p class="identity">공통 요약 SHA256: '+s['sha256']+'</p><p>3D 매스는 함께 제공한 mass.html에서 회전해 확인합니다. project-resume.json은 별도 재개 파일이며 현재 작업/선택을 자동 실행하지 않습니다.</p>'
    return '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="'+html.escape(CSP,quote=True)+'"><title>'+h(s['project']['name'])+' · 통합 기록</title><style>'+CSS+'</style></head><body data-summary-sha="'+s['sha256']+'">'+body+'</body></html>'

def mass_html(s,mass):
    data=js(mass).replace('<','\\u003c');reference=html.escape(js(s['coordinate_reference']))
    script=r'''const meshes=DATA,canvas=document.querySelector('canvas'),ctx=canvas.getContext('2d');let yaw=.55,pitch=.55,zoom=1,last=null;
const triangles=meshes.flatMap((m,i)=>m.triangles.map(t=>({t,i}))),points=triangles.flatMap(o=>o.t);window.massData=meshes;
const min=[0,1,2].map(i=>points.reduce((n,p)=>Math.min(n,p[i]),Infinity)),max=[0,1,2].map(i=>points.reduce((n,p)=>Math.max(n,p[i]),-Infinity)),center=min.map((v,i)=>(v+max[i])/2),span=Math.max(...max.map((v,i)=>v-min[i]),1);
function draw(){const dpr=devicePixelRatio||1,w=canvas.clientWidth,h=canvas.clientHeight;canvas.width=w*dpr;canvas.height=h*dpr;ctx.scale(dpr,dpr);ctx.clearRect(0,0,w,h);const scale=Math.min(w,h)*.83/span*zoom;
function project(p){let x=p[0]-center[0],y=p[1]-center[1],z=p[2]-center[2],X=x*Math.cos(yaw)-y*Math.sin(yaw),Y=x*Math.sin(yaw)+y*Math.cos(yaw);return [w/2+X*scale,h/2+(Y*Math.sin(pitch)-z*Math.cos(pitch))*scale,Y*Math.cos(pitch)+z*Math.sin(pitch)];}
const projected=triangles.map(o=>({...o,p:o.t.map(project)})).sort((a,b)=>a.p.reduce((n,p)=>n+p[2],0)-b.p.reduce((n,p)=>n+p[2],0));for(const o of projected){ctx.beginPath();o.p.forEach((p,i)=>i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));ctx.closePath();ctx.fillStyle=['#b9d1ba','#c8dac5','#d6e0c9','#9fbabd'][o.i%4];ctx.fill();ctx.strokeStyle='#486653';ctx.lineWidth=.4;ctx.stroke();}canvas.dataset.triangleCount=String(triangles.length);canvas.dataset.yaw=String(yaw);}
canvas.onpointerdown=e=>{last=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId);};canvas.onpointermove=e=>{if(!last)return;yaw+=(e.clientX-last[0])*.01;pitch=Math.max(.05,Math.min(1.5,pitch+(e.clientY-last[1])*.006));last=[e.clientX,e.clientY];draw();};canvas.onpointerup=e=>{last=null;if(canvas.hasPointerCapture(e.pointerId))canvas.releasePointerCapture(e.pointerId);};canvas.onpointercancel=()=>last=null;canvas.onlostpointercapture=()=>last=null;document.querySelector('input').oninput=e=>{zoom=Number(e.target.value);draw();};window.onresize=draw;draw();'''.replace('DATA',data)
    if not mass:script="document.querySelector('canvas').dataset.triangleCount='0';"
    return '<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src &apos;none&apos;; style-src &apos;unsafe-inline&apos;; script-src &apos;unsafe-inline&apos;; base-uri &apos;none&apos;"><title>기획 3D 매스</title><style>'+CSS+'canvas{width:100%;height:65vh;background:#f6f8f4;touch-action:none}</style><h1>기획 3D 매스 · '+html.escape(s['project']['data_class'])+'</h1><p>'+html.escape(s['status'])+' · 모델 판정 '+html.escape(s.get('model_review',{}).get('status','미정'))+' · 드래그 회전 · m/xy/z 상향 · 구조 상세/실제 적합 승인 아님</p><label>확대 <input type="range" min=".4" max="3" step=".1" value="1"></label><canvas aria-label="고정 지상과 지하 기획 매스"></canvas><pre>'+reference+'</pre><p class="identity">'+s['sha256']+'</p><script>'+script+'</script></html>'

def csv_bytes(headers,rows):
    out=io.StringIO(newline='');writer=csv.writer(out);writer.writerow(headers)
    def safe(v):
        if v is None:return 'null'
        if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r','\n')):return "'"+v
        return v
    writer.writerows([[safe(v) for v in row] for row in rows]);return out.getvalue().encode('utf-8-sig')

def files(s,a):
    mass=meshes(s);g=s['ground_ledger'];p=s['parking_details'];types=['59','84',*[key for key in unit_types(g) if key not in {'59','84'}]];content={
      'common-summary.json':json.dumps(s,ensure_ascii=False,indent=2).encode(),
      'project-resume.json':json.dumps(a,ensure_ascii=False,indent=2).encode(),
      'report.html':report(s).encode(),'site-plan.svg':svg(s).encode(),'mass.html':mass_html(s,mass).encode(),
      'mass-geometry.json':js({'unit':'m','axis_order':'xy','z_axis':'up','summary_sha256':s['sha256'],'meshes':mass}).encode(),
      'planning.dxf':dxf(s,mass),
      'floor-ledger.csv':csv_bytes(['building_id','floor_no','kind','z_bottom_m','z_top_m','outline_area_m2','far_basis_m2',*['units_'+str(key) for key in types]],[[f['building_id'],f['floor_no'],f['kind'],f['z_bottom_m'],f['z_top_m'],f['outline_area_m2'],f['far_basis_m2'],*[floor_unit_count(f,key) for key in types]] for f in g['floors']] if g else []),
      'parking-ledger.csv':csv_bytes(['level_id','floor_z_m','stall_id','local_status','connected_status','kinds'],[[f['id'],f['floor_z_m'],stall['id'],stall['status'],stall['integration_status'],'+'.join(stall['kinds'])] for f in p['levels'] for stall in f['evaluation']['stalls']] if p else [])}
    if g and g.get('owner_reviewed_area_basis'):
        content['owner-reviewed-floor-ledger.csv']=csv_bytes(['building_id','floor_no','owner_reviewed_far_basis_m2','ruleset_sha256'],[[f['building_id'],f['floor_no'],f.get('owner_reviewed_far_basis_m2'),g['owner_reviewed_area_basis']['ruleset_sha256']] for f in g['floors']])
    if p:
        for f in p['levels']:content['parking-'+f['id']+'.svg']=svg(s,f['id']).encode()
    manifest={'format':'SITE_EXPORT_PACKAGE_V1','project_id':s['project']['id'],'data_class':s['project']['data_class'],'scope':s['scope'],'status':s['status'],'model_review_status':s.get('model_review',{}).get('status'),'summary_sha256':s['sha256'],
      'files':{name:{'sha256':hashlib.sha256(b).hexdigest(),'bytes':len(b)} for name,b in content.items()},'ifc_status':s['ifc_status']}
    content['manifest.json']=json.dumps(manifest,ensure_ascii=False,indent=2).encode()
    if sum(map(len,content.values()))>128*1024*1024:raise GeometryError('EXPORT_LIMIT','출력 파일 크기 한도를 초과했습니다.')
    return content,manifest

def package(s,a):
    content,manifest=files(s,a);out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        for name,b in content.items():z.writestr(name,b)
    return out.getvalue(),manifest
