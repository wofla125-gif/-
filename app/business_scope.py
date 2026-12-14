"""Product development scope from the canonical baseline; not a legal permission."""
import json
from pathlib import Path


def business_scope():
    baseline = json.loads((Path(__file__).resolve().parents[1]/'config/project-baseline.json').read_text(encoding='utf-8'))
    scope = baseline['development_scope']
    return {key: scope[key] for key in ['policy_version', 'business_mode', 'decision_id', 'confirmed_on',
                                       'deferred_business_modes', 'special_business_incentives_in_initial_scope']}
