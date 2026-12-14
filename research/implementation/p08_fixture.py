"""Explicit trial selection in isolated databases only; no real preference is inferred."""
from app.parking_store import ParkingStore
from app.layout_search import SearchInput,SearchStep
from app.worker_store import SelectCandidate
from app.parking_example import example
from app.parking_models import ParkingContextInput,GenerateInput
from research.implementation.p06_fixture import small_store

def setup(path):
    _,p,v,d=small_store(path,False);s=ParkingStore(path)
    r=s.create_search(p['id'],SearchInput(expected_revision=p['revision'],**d))['run']
    r=s.step_search(p['id'],r['id'],SearchStep(expected_run_revision=r['revision'],attempts=8));p=s.get(p['id'])
    row=min(r['state']['archives']['conditional'],key=lambda r:r['total_units'])
    saved=s.select_candidate(p['id'],r['id'],row['key'],SelectCandidate(expected_revision=p['revision'],name='SYNTHETIC_TEST P08 선택',acknowledge_conditional=True))
    p=saved['project'];selection=saved['selection']['snapshot'];e=example(p,selection)
    saved=s.save_parking_context(p['id'],ParkingContextInput(expected_revision=p['revision'],**e['context']))
    p=saved['project'];ctx=saved['context'];request=GenerateInput(context_id=ctx['id'],context_sha256=ctx['sha256'],rows=e['rows'])
    return s,p,selection,ctx,request
