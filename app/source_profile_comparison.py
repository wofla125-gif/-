"""Transient per-building floor-ledger summaries for a dated source scenario."""
from pydantic import ValidationError
from collections import Counter
from shapely.geometry import shape
from shapely.ops import unary_union
from .design_orientation import evaluate as evaluate_orientation
from .geometry import GeometryError, canonical_hash
from .height_profiles import dated_preview
from .trial_layout import builtin_trial_versions


def _body_comparisons(source, candidates):
    """Quantities before placement, using only the plans present in each body's ledger."""
    raw=source['input']
    outlines={p['id']:shape(p['outline']) for p in raw['plans']}
    plan_sets={}
    result=[]
    for candidate in candidates:
        floors=candidate['floor_ledger'][:-1]  # exclude the reserved roof for every template
        counts=Counter(f['plan_id'] for f in floors)
        key=tuple(sorted(counts))
        if key not in plan_sets:
            projection=unary_union([outlines[pid] for pid in key]).area
            model={**raw,'floors':floors}
            rotations={'PASS':[], 'FAIL':[], 'UNKNOWN':[]}
            for angle in raw['allowed_rotations_deg']:
                evaluation=evaluate_orientation(model,angle,north=raw['north_direction'])
                rotations[evaluation['status']].append(angle)
            plan_sets[key]=(projection,rotations)
        projection,rotations=plan_sets[key]
        floor_area=sum(outlines[pid].area*times for pid,times in counts.items())
        repeats=[{'building_count':n, 'units':candidate['body_unit_count']*n,
                  'units_by_type':{kind:value*n for kind,value in candidate['body_unit_counts'].items()},
                  'body_projection_sum_m2':round(projection*n,2), 'body_floor_outline_sum_m2':round(floor_area*n,2)}
                 for n in (3,4)]
        result.append({'rotations_from_drawing_north':rotations,'repeated_buildings':repeats})
    return result


def _summaries(project,versions,case):
    values=case['values']
    source_rows={(tuple(r['lower_storey_heights_m']),r['typical_storey_count'],r['roof_structure_height_m']):index
                 for index,r in enumerate(case['calculation']['rows'],1)}
    try:
        preview=dated_preview(project,versions,values['height_limit_m'],values['storeys_limit'])
    except (GeometryError,ValidationError,KeyError,TypeError,ValueError):
        return {'templates':[],'omitted_template_count':len(versions),'status':'TEMPLATE_RECHECK_REQUIRED'}
    items=[]
    sources={v['id']:v for v in versions}
    for template in preview['templates']:
        rows=template['candidates']
        variants=[]
        comparisons=_body_comparisons(sources[template['template_version_id']],rows) if rows else []
        for candidate,comparison in zip(rows,comparisons):
            lower=candidate['lower_storey_heights_m'];schedule=candidate['floor_ledger']
            key=(tuple(lower),candidate['typical_storey_count'],candidate['roof_structure_height_m'])
            middle=schedule[len(lower):-1]
            typical_id=middle[0]['plan_id']
            upper=[r['plan_id'] for r in middle if r['plan_id']!=typical_id or r['kind']!='RESIDENTIAL']
            variants.append({'source_row_number':source_rows.get(key),'lower_heights_m':lower,
                             'typical_count':len(middle)-len(upper),'upper_plan_ids':upper,'roof_height_m':candidate['roof_structure_height_m'],
                             'body_storeys':candidate['body_storeys'],'physical_top_m':candidate['physical_top_height_m'],
                             'lower_plan_ids':[r['plan_id'] for r in schedule[:len(lower)]],
                             'typical_plan_id':typical_id,'roof_plan_id':schedule[-1]['plan_id'],
                             'body_units':candidate['body_unit_count'],'units_by_type':candidate['body_unit_counts'],
                             'ledger_sha256':candidate['sha256'],**comparison})
        items.append({'template_id':template['template_version_id'],'name':template['name'],
                      'template_sha256':template['template_sha256'],'status':template['status'],
                      'missing':template['missing'],'models':len(rows),'variants':variants,
                      'model_floor_limit_reached':template['model_floor_limit_reached'],
                      'body_storeys':sorted({r['body_storeys'] for r in rows}),
                      'body_unit_counts':sorted({r['body_unit_count'] for r in rows}),
                      'roof_plan_available':bool(rows) and all(r['roof_geometry_available'] for r in rows)})
    return {'templates':items,'omitted_template_count':preview['omitted_template_count']}


def attach_comparisons(project,bundle,store):
    if not bundle['scenarios'] or project.get('data_class')!='REAL':return
    selected=set(project['library']['selected_version_ids'])
    registered=[v for v in store.template_versions(project['id']) if v['id'] in selected
                and v.get('project_id')==project['id'] and v.get('data_class')=='REAL'
                and (v.get('input') or {}).get('data_class')=='REAL'] if selected else []
    trial_versions=[]
    if not selected:
        trial_versions=builtin_trial_versions(project)
    trial={**project,'data_class':'SYNTHETIC_TEST','library':{'selected_version_ids':[v['id'] for v in trial_versions]}}
    cache={}
    for case in bundle['scenarios']:
        values=case['values'];key=(values['height_limit_m'],values['storeys_limit'])
        if key not in cache:
            cache[key]={'registered':_summaries(project,registered,case),
                        'selected_count':len(selected),'missing_selected_count':len(selected)-len(registered),
                        'test_examples':_summaries(trial,trial_versions,case) if trial_versions else None,
                        'example_class':'SYNTHETIC_TEST','persistable':False,'layout_calculation_enabled':False}
        case['floor_profile_comparison']=cache[key]
        case['id']=canonical_hash({k:v for k,v in case.items() if k!='id'})
    bundle['sha256']=canonical_hash({k:v for k,v in bundle.items() if k!='sha256'})
