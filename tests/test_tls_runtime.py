import zipfile
import httpx
import pytest
from desktop.build_payload import package_stdlib
from app.vworld import VWorld, ProviderError
from app.law_sources import OfficialSources
from app.korean_law_mcp import KoreanLawMCP


def test_ssl_relative_trust_file_is_physical_and_precedes_zip(tmp_path):
    lib=tmp_path/'base/Lib';lib.mkdir(parents=True)
    (lib/'ssl.py').write_text("policy='codex-rejected-cas.pem'",encoding='utf-8')
    (lib/'codex-rejected-cas.pem').write_bytes(b'unchanged-trust-policy')
    (lib/'json.py').write_text('# other stdlib',encoding='utf-8')
    package_stdlib(lib.parent,tmp_path/'runtime')
    assert (tmp_path/'runtime/Lib/ssl.py').read_bytes()==(lib/'ssl.py').read_bytes()
    assert (tmp_path/'runtime/Lib/codex-rejected-cas.pem').read_bytes()==b'unchanged-trust-policy'
    assert (tmp_path/'runtime/python312._pth').read_text().splitlines()[:2]==['Lib','python312.zip']
    with zipfile.ZipFile(tmp_path/'runtime/python312.zip') as z:
        assert 'json.py' in z.namelist() and 'ssl.py' not in z.namelist()


def test_missing_required_policy_stops_packaging(tmp_path):
    lib=tmp_path/'base/Lib';lib.mkdir(parents=True)
    (lib/'ssl.py').write_text("'codex-rejected-cas.pem'",encoding='utf-8')
    with pytest.raises(RuntimeError,match='trust policy'):
        package_stdlib(lib.parent,tmp_path/'runtime')


@pytest.mark.parametrize('operation',[
    lambda:VWorld(key='PRIVATE_TEST_KEY').search('시험주소','PARCEL',1),
    lambda:VWorld(key='PRIVATE_TEST_KEY').tile(10,1,1),
    lambda:OfficialSources().parcel_sheet('1123010900103720000'),
    lambda:KoreanLawMCP(api_key='PRIVATE_TEST_KEY').search('LAW','건축법'),
])
def test_missing_tls_resource_is_not_reported_as_bad_key(monkeypatch,operation):
    def broken(*args,**kwargs):
        raise FileNotFoundError('PRIVATE_TEST_KEY/path.pem')
    monkeypatch.setattr(httpx,'Client',broken)
    with pytest.raises(ProviderError) as caught:operation()
    assert caught.value.code=='TLS_RUNTIME_ERROR' and caught.value.status==503
    assert 'PRIVATE_TEST_KEY' not in caught.value.message
