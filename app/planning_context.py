"""Metadata-only legal leads and independently checked design failure summaries.

Neither source discovery nor a planning proposal certifies legal applicability.
The provider's viewing areas, bodies, excerpts and extracted values stay out.
"""
import copy
import json
from collections import Counter

from .geometry import canonical_hash, GeometryError, fingerprint
from .regulations import persistable_draft


def clean_sources(sources):
    return persistable_draft({'sources': sources})['sources']


def parcel_basis(store, project, collected=None):
    draft = collected
    origin = 'REQUEST_RECHECKED'
    if draft is None:
        origin = 'CURRENT_SAVED_DRAFT'
        rid = project['regulations'].get('draft_id')
        if not rid or not project['regulations'].get('is_current'):
            return None
        with store.connect() as db:
            row = db.execute('SELECT body FROM rule_drafts WHERE project_id=? AND id=?', (project['id'], rid)).fetchone()
        if not row:
            raise GeometryError('PLANNING_RULE_SOURCE', '연결된 규칙표 원본을 찾을 수 없습니다.', 409)
        draft = json.loads(row[0])
        if canonical_hash({k:v for k,v in draft.items() if k!='sha256'}) != draft.get('sha256'):
            raise GeometryError('PLANNING_RULE_SOURCE', '연결된 규칙표 원본의 무결성을 확인하세요.', 409)
    if draft['input_fingerprint'] != fingerprint(project):
        raise GeometryError('PLANNING_RULE_SOURCE', '현재 필지와 근거의 입력 범위가 다릅니다.', 409)
    basis = {'origin': origin, 'draft_id': draft.get('id'), 'draft_sha256': draft.get('sha256'),
             'site_input_sha256': fingerprint(project), 'parcel_ids': sorted(project['site']['selected_parcel_ids']),
             'context': copy.deepcopy(draft['context']), 'sources': clean_sources(draft['sources']),
             'legal_status': 'UNKNOWN', 'retention': 'BIBLIOGRAPHY_ONLY'}
    basis['sha256'] = canonical_hash(basis)
    return basis


def leads_for(basis, scope, site_hash):
    if basis is None:
        return [], []
    def invalid():
        raise GeometryError('PLANNING_PARCEL_BASIS', '계획의 필지별 출처 관계·보관 범위를 확인하세요.')
    if (set(basis) != {'origin','draft_id','draft_sha256','site_input_sha256','parcel_ids','context','sources','legal_status','retention','sha256'}
            or basis['legal_status'] != 'UNKNOWN' or basis['retention'] != 'BIBLIOGRAPHY_ONLY'
            or basis['origin'] not in {'REQUEST_RECHECKED','CURRENT_SAVED_DRAFT'}
            or basis['parcel_ids'] != sorted(scope) or basis['site_input_sha256'] != site_hash
            or canonical_hash({k:v for k,v in basis.items() if k!='sha256'}) != basis['sha256']
            or clean_sources(basis['sources']) != basis['sources']):
        invalid()
    from .regulations import SourceChoice, LegalContext
    from .law_sources import public_url
    from pydantic import ValidationError
    try:
        LegalContext.model_validate(basis['context'])
        for source in basis['sources']:
            SourceChoice(provider=source['provider'], record_id=source['record_id'])
            if source['reference'] != public_url(source['provider'], source['record_id']):
                invalid()
            if any(e['pnu'] not in scope or e.get('spatial_status') != 'UNVERIFIED' for e in source.get('parcel_evidence', [])):
                invalid()
    except (ValidationError, KeyError, TypeError):
        invalid()
    rows, sources = [], []
    for source in basis['sources']:
        key = 'parcel_' + source['provider'] + '_' + source['record_id'].replace(':','_')
        rows.append({'key': key, 'label': source['title'], 'value': None, 'kind': 'PARCEL_SOURCE_LEAD',
                     'source_ids': [key], 'collection_status': source['collection_status'],
                     'parcel_ids': sorted({e['pnu'] for e in source.get('parcel_evidence', [])}),
                     'legal_status': 'UNKNOWN'})
        sources.append({'id': key, 'url': source['reference'], 'locator': source['record_id'],
                        'title': source['title'], 'issued_on': source.get('issued_on'),
                        'acquired_on': source.get('acquired_on'), 'spatial_status': 'UNVERIFIED'})
    if len({r['key'] for r in rows}) != len(rows):
        invalid()
    return rows, sources


def design_feedback(store, project):
    """Only current, hash-checked records contribute numbers. Historical rows are IDs only."""
    result = {'search': None, 'parking': None, 'integration': None, 'excluded': [],
              'selected_ground': copy.deepcopy(project.get('selected_layout')), 'legal_status': 'UNKNOWN'}
    with store.connect() as db:
        ids = {name: db.execute(f'SELECT id FROM {table} WHERE project_id=? ORDER BY rowid DESC LIMIT 1', (project['id'],)).fetchone()
               for name,table in [('search','search_runs'), ('parking','parking_plan_versions'), ('integration','parking_integration_versions')]}
    for kind, row in ids.items():
        if not row:
            continue
        try:
            view = {'search': store.get_search, 'parking': store.parking_plan, 'integration': store.integration}[kind](project['id'], row[0])
            if not view.get('is_current') or view.get('corrupt'):
                result['excluded'].append({'kind': kind, 'id': row[0], 'reason': 'HISTORICAL_OR_CORRUPT'})
                continue
            if kind == 'search':
                state = view['state']
                result[kind] = {'run_id': view['id'], 'run_revision': view['revision'], 'is_current': True,
                                'failed_by_rule': state['failed_by_rule'], 'unknown_by_rule': state['unknown_by_rule'],
                                'best_unit_counts': [r['total_units'] for rows in state['archives'].values() for r in rows][:10]}
                continue
            record = view['plan' if kind=='parking' else 'integration']
            evaluation = record['evaluation']
            counts = Counter(c['rule_id'] for c in evaluation.get('checks', []) if c['status']=='FAIL')
            unknown = Counter(c['rule_id'] for c in evaluation.get('checks', []) if c['status']=='UNKNOWN')
            for stall in evaluation.get('stalls', []):
                counts.update(c['rule_id'] for c in stall['checks'] if c['status']=='FAIL')
                unknown.update(c['rule_id'] for c in stall['checks'] if c['status']=='UNKNOWN')
            for level in evaluation.get('levels', []):
                for stall in level['evaluation']['stalls']:
                    counts.update(stall.get('integration_reasons', []))
            ledger = evaluation['ledger']
            result[kind] = {'id': record['id'], 'version': record['version'], 'sha256': record['sha256'],
                            'selected_layout': record['selected_layout'], 'is_current': True,
                            'failed_by_rule': dict(counts), 'unknown_by_rule': dict(unknown),
                            'model_verified_count': ledger.get('model_verified_stall_count',ledger.get('connected_model_verified_count')),
                            'test_required': ledger['test_required'], 'test_shortage': ledger['test_shortage'],
                            'quotas': ledger['quotas'], 'requirement_status': ledger['test_requirement_status'],
                            'actual_valid_capacity': None, 'structural_safety_status': 'NOT_EVALUATED'}
        except GeometryError as exc:
            result['excluded'].append({'kind': kind, 'id': row[0], 'reason': exc.code})
    return result
