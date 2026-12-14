import json
import httpx
import pytest
from app.korean_law_mcp import KoreanLawMCP, TOOL_FIELDS, verify_tool_contract
from app.vworld import ProviderError


def remote_catalog(name='search_law'):
    return {'tools':[{'name':name,'inputSchema':{'type':'object','properties':{k:{'type':v} for k,v in TOOL_FIELDS[name].items()},'required':['query'] if name=='search_law' else []},'annotations':{'readOnlyHint':True,'destructiveHint':False}}]}


def test_patch_update_must_pass_readonly_contract_and_reports_observed_version():
    seen=[]
    def handle(req):
        body=json.loads(req.content);seen.append(body['method'])
        if body['method']=='initialize':result={'serverInfo':{'name':'korean-law','version':'4.15.22'},'protocolVersion':'2024-11-05'}
        elif body['method']=='notifications/initialized':return httpx.Response(202)
        elif body['method']=='tools/list':result=remote_catalog()
        else:result={'content':[{'type':'text','text':'검색 결과 (총 0건)'}]}
        return httpx.Response(200,json={'jsonrpc':'2.0','id':body['id'],'result':result})
    result=KoreanLawMCP(httpx.MockTransport(handle)).search('LAW','건축법')
    assert seen==['initialize','notifications/initialized','tools/list','tools/call']
    assert result['upstream_version']=='4.15.22'


@pytest.mark.parametrize('mutation',['missing','duplicate','write','required','type'])
def test_schema_change_is_not_silently_accepted(mutation):
    catalog=remote_catalog();row=catalog['tools'][0]
    if mutation=='missing':catalog['tools']=[]
    elif mutation=='duplicate':catalog['tools'].append(row)
    elif mutation=='write':row['annotations']['readOnlyHint']=False
    elif mutation=='required':row['inputSchema']['required'].append('new_required')
    else:row['inputSchema']['properties']['query']['type']='number'
    with pytest.raises(ProviderError) as exc:verify_tool_contract(catalog,'search_law',{'query':'건축법','display':50})
    assert exc.value.code=='LAW_MCP_CONTRACT'


def test_ordinance_search_uses_the_supported_window_and_reports_omitted_results():
    from test_korean_law_mcp import remote
    m,seen=remote()
    out=m.search('ORDIN','합성시 건축 조례')
    assert seen[-1][0]['params']['arguments']['params']=={'query':'합성시 건축 조례','display':100}
    assert not out['has_more'] and out['omitted_count']==0
    with pytest.raises(ProviderError) as exc:m.search('ORDIN','합성시 건축 조례',2)
    assert exc.value.code=='LAW_MCP_PAGE'
