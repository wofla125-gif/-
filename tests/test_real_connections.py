"""REAL API contracts exercised with authored QA geometry in isolated databases.

These fixtures are not evidence that a real site, legal rule or design is approved.
No fixture record is inserted into the user's database.
"""
import copy,json,sqlite3
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box
from app.models import ProjectCreate,ProjectUpdate,BoundaryInput
from app.geometry import evaluate_boundary,GeometryError,canonical_hash
from app.building_library import TemplateInput,evaluate_template,LibrarySelection
from app.evaluation import evaluate,EvaluationInput,dependencies
from app.real_rules import RuleSetInput,save,preview
from app.parking_store import ParkingStore
from app.parking_models import ParkingContextInput,CoreConnection
from app.parking import context_result,evaluate_parking
from app.parking_generate import generate
from app.parking_auto import propose
from app.main import create_app
from research.implementation.p04_fixture import packet,geo
from research.implementation.p08_fixture import setup as parking_fixture

def south_facing_packet():
    """New owned QA plan: same areas/counts, all units on the south facade.

    The former back-to-back north/south fixture must now fail user orientation;
    do not exempt REAL QA from the new independent check.
    """
    from shapely.geometry import shape,LineString
    from shapely.ops import unary_union
    raw=packet()
    for plan in raw['plans']:
        core=plan['cores'][0]
        core.update(geometry=geo(box(0,26,3,27)),stairs=geo(box(.1,26.1,1.4,26.4)),
            elevators=[geo(box(.1,26.6,1.4,26.9))],entrance=[3,26.5],basement_anchor=[2,26.5])
        x=0.;facades=[]
        for unit in plan['units']:
            end=x+unit['exclusive_area_m2']/26;middle=(x+end)/2
            unit.update(geometry=geo(box(x,0,end,26)),entrance=[middle,26],access_path=[[middle,26],[middle,26.5],[3,26.5]])
            facades.append(dict(id='win_'+unit['id'],kind='PRIMARY_DAYLIGHT',unit_id=unit['id'],points=[[x,0],[end,0]],outward_normal=[0,-1]))
            x=end
        common=shape(plan['outline']).difference(unary_union([shape(core['geometry'])]+[shape(u['geometry']) for u in plan['units']]))
        plan['parts'][0]['geometry']=geo(common)
        remaining=shape(plan['outline']).boundary.difference(unary_union([LineString(f['points']) for f in facades]))
        for i,line in enumerate(remaining.geoms if hasattr(remaining,'geoms') else [remaining]):
            for j,(a,b) in enumerate(zip(list(line.coords),list(line.coords)[1:])):
                facades.append(dict(id=f'wall_{i}_{j}',kind='OPAQUE',points=[list(a),list(b)]))
        plan['facades']=facades;plan['building_entrances']=[[29.4,26.5]]
    return raw

def source():
    return dict(id='qa',title='Owned contract QA record',provider='QA author',reference='local-contract-qa',
                as_of='2026-10-30',acquired_on='2026-10-30',retention='USER_OWNED',rights_basis='Authored QA fixture only',data_class='REAL',source_accuracy_m=0)

def real_fixture(tmp_path):
    s=ParkingStore(tmp_path/'real-contract.db');p=s.create(ProjectCreate(name='Contract QA',input_address='Owned QA coordinates'))
    p=s.update(p['id'],ProjectUpdate(expected_revision=p['revision'],name=p['name'],input_address=p['input_address'],selected_parcel_ids=['4145010100100010001'],project_scope_confirmed=True))
    b=BoundaryInput(expected_revision=p['revision'],coordinates=dict(format='PROJECTED_GEOMETRY_V1',crs='EPSG:5186',unit='m',axis_order='xy',origin=[200000.,550000.]),sources=[source()],parcels=[dict(id='parcel',pnu=p['site']['selected_parcel_ids'][0],source_id='qa',geometry=geo(box(0,0,200,200)))],exclusions_status='REVIEWED',roads_status='REVIEWED',surrounding_status='UNKNOWN',project_scope_confirmed=True,change_reason='QA boundary')
    r=s.save_boundary(p['id'],p['revision'],evaluate_boundary(b,p));p=r['project'];boundary=r['boundary']
    raw=south_facing_packet();raw.update(data_class='REAL',name='QA geometry contract',source=source())
    raw['drawing_review'].update(reviewer='QA author',note='Authored contract fixture, not actual drawings',original_sha256=canonical_hash(raw['plans']))
    v=s.save_template(p['id'],p['revision'],evaluate_template(TemplateInput(expected_revision=p['revision'],**raw),p));p=v['project'];version=v['template']
    p=s.select_templates(p['id'],LibrarySelection(expected_revision=p['revision'],version_ids=[version['id']]))
    p['regulations']['context']['reference_date']='2026-10-30'
    with s.connect() as db:db.execute('UPDATE projects SET body=? WHERE id=?',(json.dumps(p),p['id']))
    return s,p,version,boundary

def rules_input(p,**overrides):
    decision=dict(kind='HEIGHT',unit='m',value=8.,policy=dict(model='FULL_INCLUDED',ground_model='COMMON_HORIZONTAL_DATUM',reference_elevation_m=0.,proposed_base_elevation_m=0.,placement_elevation_convention='BASE_PLUS_LOCAL_FLOOR_ELEVATION',datum_review='Authored QA common horizontal datum',all_parts_included=True),source=source(),effective_from='2026-01-01',jurisdiction_code='41450',parcel_ids=p['site']['selected_parcel_ids'],disposition='OWNER_REVIEWED',reviewer='QA reviewer',hierarchy_review='QA hierarchy condition',applicability_review='QA entire fixture',exception_review='QA no exception assumed',clause='Authored QA limit, not statute')
    raw=dict(expected_revision=p['revision'],reference_date='2026-10-30',boundary_version_id=p['site']['boundary_version_id'],regulatory_site_area_m2=40000.,area_basis_review='QA square denominator',decisions=[decision])
    raw.update(overrides);return RuleSetInput(**raw)

def eval_input(p,v):
    return EvaluationInput(expected_revision=p['revision'],candidate_key='qa',name='Owned QA candidate',data_class='REAL',unit='m',axis_order='xy',placements=[dict(id='b1',template_version_id=v['id'],x_m=200010.,y_m=550010.)],change_reason='Contract QA')

def test_rule_version_binds_and_filters_independent_p05(tmp_path):
    s,p,v,b=real_fixture(tmp_path);before=dependencies(p)
    saved=save(s,p['id'],rules_input(p));p=saved['project']
    result=evaluate(eval_input(p,v),p,[v],b)
    check=next(c for c in result['checks'] if c['rule_id']=='REAL_HEIGHT')
    assert check['measured']==9 and check['status']=='FAIL' and result['status']=='FAIL'
    assert result['regulatory_status']=='UNKNOWN' and result['ledger']['regulatory_far_pct'] is None
    assert dependencies(p)!=before
    assert ParkingStore(s.path).get(p['id'])['real_rules']['sha256']==saved['rules']['sha256']
    with pytest.raises(sqlite3.IntegrityError):
        with s.connect() as db:db.execute('UPDATE real_rule_versions SET body=?',('{}',))
    p=s.update(p['id'],ProjectUpdate(expected_revision=p['revision'],name=p['name'],input_address='changed',selected_parcel_ids=p['site']['selected_parcel_ids']))
    assert 'real_rules' not in p and dependencies(p)['real_rules_current'] is False

@pytest.mark.parametrize('field,value,reason',[('parcel_ids',['4145010100100020001'],'PARCEL_SCOPE'),('jurisdiction_code','11110','JURISDICTION'),('effective_to','2026-09-01','EFFECTIVE_DATE'),('disposition','CONFLICT','CONFLICT')])
def test_unresolved_rules_never_calculate(tmp_path,field,value,reason):
    s,p,v,b=real_fixture(tmp_path);raw=rules_input(p).model_dump(mode='json');raw['decisions'][0][field]=value
    r=preview(p,RuleSetInput(**raw));assert not r['decisions'][0]['calculation_enabled'] and reason in r['decisions'][0]['unresolved_reasons']

def test_area_parking_engine_and_missing_nonres_scope(tmp_path):
    from research.implementation.p05_fixture import context
    s,p,v,b=real_fixture(tmp_path);d=rules_input(p).model_dump(mode='json');base=d['decisions'][0]
    d['decisions']=[{**base,'kind':k,'unit':'policy','value':None,'policy':context()[policy]} for k,policy in [('AREA_POLICY','area_policy'),('PARKING_DEMAND','parking_policy')]]
    p=save(s,p['id'],RuleSetInput(**d))['project'];r=evaluate(eval_input(p,v),p,[v],b)
    assert r['ledger']['owner_reviewed_coverage_pct']==pytest.approx(29.4*27/40000*100)
    assert r['ledger']['parking_demand']['total_required'] is None
    assert r['ledger']['parking_demand']['residential_required']>0
    d.update(expected_revision=p['revision'],parking_scope='RESIDENTIAL_ONLY_REVIEWED')
    p=save(s,p['id'],RuleSetInput(**d))['project'];r=evaluate(eval_input(p,v),p,[v],b)
    assert r['ledger']['parking_demand']['total_required']>0
    assert r['ledger']['parking_demand']['legal_status']=='UNKNOWN'

def real_parking(context,selection):
    c=copy.deepcopy(context['input']);sel=copy.deepcopy(selection)
    c.update(data_class='REAL',source=source(),name='QA reviewed basement');sel['data_class']='REAL'
    sel['site_reference']['selected_parcel_ids']=sel['site_reference']['selected_parcel_ids'] or ['4145010100100010001']
    sel.setdefault('dependencies',{})['legal_reference_date']='2026-10-30'
    policy=c.pop('assumptions');policy.update(basis='OWNER_REVIEWED_PLANNING',selected_layout_sha256=sel['sha256'],source=source(),reviewer='QA author',scope_review='QA fixed selection',reviewed_on='2026-10-30',effective_from='2026-01-01',parcel_ids=sel['site_reference']['selected_parcel_ids'])
    for e in [policy['evidence'],*[s['evidence'] for s in policy['spaces']]]:e.update(reference='local-contract-qa',reference_date='2026-10-30',scope='Owned QA dimension contract')
    c['real_policy']=policy
    for con in c['core_connections']:con['review']='OWNER_REVIEWED_PLANNING'
    raw=ParkingContextInput(expected_revision=1,**c)
    return raw,sel

def test_real_parking_reachable_and_wrong_selection_rejected(tmp_path):
    s,p,sel,ctx,request=parking_fixture(tmp_path/'park.db');raw,sel=real_parking(ctx,sel)
    c=context_result(raw,sel);assert c['readiness']=='READY_CONDITIONAL_MODEL'
    result=evaluate_parking(c,generate(c,request),sel)
    assert result['data_class']=='REAL' and result['ledger']['model_verified_stall_count']>0
    assert result['ledger']['actual_valid_capacity'] is None and result['statutory_status']=='UNKNOWN'
    raw.real_policy.selected_layout_sha256='0'*64
    with pytest.raises(GeometryError,match='지상 선택'):context_result(raw,sel)

def test_auto_rows_use_existing_context_and_keep_ground(tmp_path):
    s,p,sel,ctx,request=parking_fixture(tmp_path/'auto.db');before=canonical_hash(sel)
    req=propose(ctx,sel)
    result=s.generate_parking(p['id'],req)
    assert result['evaluation']['ledger']['model_verified_stall_count']>0
    assert canonical_hash(sel)==before
    client=TestClient(create_app(s.path));url=f'/api/projects/{p["id"]}/parking/auto-generate'
    response=client.post(url,json={'context_id':ctx['id'],'context_sha256':ctx['sha256']})
    assert response.status_code==200,response.text
    assert response.json()['automatic_generation']['ground_changed'] is False
    bad=client.post(url,json={'context_id':ctx['id'],'context_sha256':'0'*64});assert bad.status_code==409

def test_real_rules_api_date_and_cross_project(tmp_path):
    s,p,v,b=real_fixture(tmp_path);client=TestClient(create_app(s.path));url=f'/api/projects/{p["id"]}/real-rules'
    d=rules_input(p).model_dump(mode='json');assert client.post(url,json=d).status_code==201
    assert client.get(url).json()['is_current']
    d['expected_revision']=s.get(p['id'])['revision'];d['reference_date']='2025-01-01'
    assert client.post(url+'/preview',json=d).status_code==409
    other=s.create(ProjectCreate(name='Other QA',input_address='Other QA'))
    d['expected_revision']=other['revision'];assert client.post(f'/api/projects/{other["id"]}/real-rules',json=d).status_code==409
    p=s.get(p['id']);p['regulations']['draft_id']='revised-official-source-version'
    with s.connect() as db:db.execute('UPDATE projects SET body=? WHERE id=?',(json.dumps(p),p['id']))
    assert not s.get(p['id']).get('real_rules')

def test_spread_seed_visits_distant_site_before_south_cluster():
    from app.layout_search import spread_positions
    anchors=[(float(x),float(y)) for x in range(0,201,10) for y in range(0,201,10)]
    first=spread_positions(anchors,[])[0];assert first==(100.,100.)
    chosen=[]
    for i in range(5):
        x,y=spread_positions(anchors,chosen)[0];chosen.append({'x_m':x,'y_m':y});anchors.remove((x,y))
    assert {int(p['x_m']//100) for p in chosen}=={0,1,2}
    assert max(p['y_m'] for p in chosen)-min(p['y_m'] for p in chosen)==200

def test_real_rule_to_search_selection_parking_and_stale_gate(tmp_path):
    from shapely import affinity
    from shapely.geometry import shape,LineString
    from shapely.ops import unary_union
    from app.layout_search import SearchInput,SearchStep
    from app.worker_store import SelectCandidate
    from app.parking_auto import AutoParkingInput,generate as automatic
    from research.implementation.p05_fixture import context as ground_context
    s,p,v,b=real_fixture(tmp_path);d=rules_input(p).model_dump(mode='json');base=d['decisions'][0]
    d['decisions']=[{**base,'kind':'PARKING_DEMAND','unit':'policy','value':None,'policy':ground_context()['parking_policy']}];d['parking_scope']='RESIDENTIAL_ONLY_REVIEWED'
    p=save(s,p['id'],RuleSetInput(**d))['project']
    req=SearchInput(expected_revision=p['revision'],name='QA actual contract search',data_class='REAL',unit='m',axis_order='xy',template_version_ids=[v['id']],anchors=[[200070.,550040.]],rotations_deg=[0.],max_buildings=1,strategy='EXHAUSTIVE',seed=42,diversity_distance_m=5.,change_reason='QA single state')
    run=s.create_search(p['id'],req)['run'];run=s.step_search(p['id'],run['id'],SearchStep(expected_run_revision=run['revision'],attempts=2));p=s.get(p['id'])
    candidate=run['state']['archives']['conditional'][0]
    saved=s.select_candidate(p['id'],run['id'],candidate['key'],SelectCandidate(expected_revision=p['revision'],name='QA fixed selection',acknowledge_conditional=True));p=saved['project'];sel=saved['selection']['snapshot']
    assert sel['evaluation']['ledger']['parking_demand']['total_required']==23
    fixture_path=tmp_path/'separate-parking-fixture.db';_,_,toy_sel,toy_ctx,_=parking_fixture(fixture_path)
    raw,_=real_parking(toy_ctx,toy_sel);raw.selected_layout_id=sel['id'];raw.selected_layout_version=sel['version'];raw.selected_layout_sha256=sel['sha256'];raw.real_policy.selected_layout_sha256=sel['sha256'];raw.real_policy.parcel_ids=sel['site_reference']['selected_parcel_ids'];raw.coordinate_system='EPSG:5186';raw.expected_revision=p['revision']
    move=lambda g:geo(affinity.translate(shape(g),200000,550000))
    raw.envelope=geo(box(200000,550000,200200,550200))
    for a in raw.aisles:a.geometry=move(a.geometry)
    for ramp in raw.ramps:
        ramp.centerline=[(x+200000,y+550000,z) for x,y,z in ramp.centerline];ramp.opening_geometry=move(ramp.opening_geometry)
    raw.structure.grid=None;raw.structure.reservations=[]
    core=sel['scene']['floors'][0]['cores'][0];door=core['entrance'];bid=sel['scene']['floors'][0]['building_id']
    raw.walkway_geometry=geo(unary_union([box(200005,550037.4,200195,550038.6),LineString([(door[0],550038.),door]).buffer(.6,cap_style='square')]))
    raw.core_connections=[CoreConnection(building_id=bid,core_id=core['id'],floor_z_m=-3.,walkway_point=door,review='OWNER_REVIEWED_PLANNING')]
    raw=ParkingContextInput.model_validate(raw.model_dump(mode='json'));saved=s.save_parking_context(p['id'],raw);ctx=saved['context'];p=saved['project']
    query=AutoParkingInput(context_id=ctx['id'],context_sha256=ctx['sha256'])
    result=automatic(s,p['id'],query)['evaluation']
    assert result['ledger']['test_required']==23 and result['ledger']['model_verified_stall_count']>0
    assert result['ledger']['actual_valid_capacity'] is None and result['selected_layout']['sha256']==sel['sha256']
    before=canonical_hash(s.get_selection(p['id'],sel['id'])['snapshot'])
    d['expected_revision']=p['revision'];save(s,p['id'],RuleSetInput(**d))
    assert not s.get_selection(p['id'],sel['id'])['is_current']
    assert canonical_hash(s.get_selection(p['id'],sel['id'])['snapshot'])==before
    with pytest.raises(GeometryError,match='바뀌'):automatic(s,p['id'],query)
