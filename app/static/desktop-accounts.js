'use strict';
(() => {
  const node=(tag,text)=>{const value=document.createElement(tag);if(text!=null)value.textContent=text;return value;};
  let enabled=false,state=null,loading=false,mutating=false,timer=null,epoch=0,generation=0,providerSaving=false;
  let host,menu,summary,accountSelect,accountState,nickname,add,relogin,refresh,cancel,loginLink,message,modelSelect,effortSelect,fast;
  const pending=()=>state?.pending?.status==='LOGIN_PENDING';
  const settings=()=>state?.settings||{};
  const signature=()=>enabled&&state?JSON.stringify([state.selected_id,settings().model||'',settings().reasoning_effort||'',!!settings().fast,generation]):'';
  function invalidate(){window.siteLegalResolution?.executionChanged();}
  function selectedAccount(){return state?.accounts?.find(a=>a.id===state.selected_id);}
  function labelStatus(value){return {READY:'로그인됨',LOGIN_REQUIRED:'로그인 필요',CHECK_FAILED:'상태 확인 필요'}[value]||'상태 확인 중';}
  function render(){
    if(!host)return;host.hidden=!enabled;document.body.classList.toggle('desktop-accounts-enabled',enabled);
    const account=selectedAccount(),busy=mutating||pending();
    summary.textContent='계정 선택 · '+(account?.nickname||'불러오는 중')+' ▾';
    accountSelect.replaceChildren();
    for(const row of state?.accounts||[])accountSelect.append(new Option(row.nickname+' · '+labelStatus(row.status),row.id));
    accountSelect.value=state?.selected_id||'';accountSelect.disabled=loading||busy||!state;
    accountState.textContent=state?.cli_available===false?'Codex CLI를 찾지 못했습니다. 설치 후 새로고침하세요.':account?account.nickname+' · '+labelStatus(account.status):'계정을 확인하고 있습니다.';
    nickname.disabled=loading||busy||state?.cli_available===false;add.disabled=nickname.disabled;
    relogin.disabled=loading||busy||!account||account.implicit||state?.cli_available===false;
    relogin.hidden=!!account?.implicit;refresh.disabled=loading||mutating;cancel.hidden=!pending();cancel.disabled=mutating;
    const config=settings(),models=config.models||[];modelSelect.replaceChildren();
    for(const model of models){const id=typeof model==='string'?model:model.id;modelSelect.append(new Option(typeof model==='string'?model:model.label||id,id));}
    if(config.model&&!models.some(m=>(typeof m==='string'?m:m.id)===config.model)){const old=new Option(config.unavailable_model?config.model+" · 현재 계정에서 사용 불가":config.model+" · 목록 확인 필요",config.model);old.disabled=true;modelSelect.append(old);}
    if(!config.model)modelSelect.append(new Option(config.catalog_status==='LOGIN_REQUIRED'?'로그인 후 모델 확인':'모델 확인 필요',''));
    modelSelect.value=config.model||'';modelSelect.disabled=loading||busy||!models.length;
    const efforts=config.supported_reasoning_efforts||[];
    effortSelect.replaceChildren(...efforts.map(e=>new Option(e[0].toUpperCase()+e.slice(1),e)));
    if(!efforts.length)effortSelect.append(new Option('등급 확인 필요',''));
    effortSelect.value=config.reasoning_effort||'';
    effortSelect.disabled=loading||busy||!efforts.length;
    const currentModel=models.find(m=>m.id===config.model),fastAvailable=currentModel?.fast_supported===true;
    fast.textContent='Fast '+(config.fast?'켜짐':'꺼짐');fast.setAttribute('aria-pressed',String(!!config.fast));fast.disabled=loading||busy||!config.model||!fastAvailable;fast.title=fastAvailable?'Fast는 응답 속도를 높이며 구독 사용량이 더 소모될 수 있습니다.':'현재 모델은 Fast 모드를 지원하지 않습니다.';
    let loginUrl=null;try{const url=new URL(state?.pending?.authorization_url);if(url.protocol==='https:'&&url.hostname==='auth.openai.com'&&url.pathname==='/oauth/authorize'&&!url.username&&!url.password&&!url.port)loginUrl=url.href;}catch{}
    loginLink.hidden=!pending()||!loginUrl;if(loginUrl&&pending())loginLink.href=loginUrl;else loginLink.removeAttribute('href');
    if(pending())message.textContent='기본 브라우저에서 ChatGPT 로그인을 완료하세요. 비밀번호는 이 앱에서 입력하지 않습니다.';
    window.siteLegalResolution?.sync(false);window.siteLegalResolution?.executionStateChanged();
  }
  function accept(next){
    const before=signature();
    state=next;
    if(before&&before!==signature())invalidate();
    render();
    clearTimeout(timer);timer=null;
    if(pending())timer=setTimeout(()=>load(),1800);
  }
  async function request(path,options={}){
    const response=await fetch('/api/desktop/'+path,{cache:'no-store',...options,headers:{'Content-Type':'application/json'}});
    const body=await response.json();
    if(!response.ok)throw new Error(body.message||(typeof body.detail==='string'?body.detail:'설정을 처리하지 못했습니다. 다시 확인하세요.'));
    return body;
  }
  async function load(force=false){
    if(!enabled||loading||mutating)return;
    const requested=++epoch;loading=true;render();
    try{const next=await request(force===true?'accounts?refresh=true':'accounts');if(requested!==epoch)return;accept(next);
      if(next.pending?.status==='FAILED')message.textContent=next.pending.error||'로그인을 완료하지 못했습니다. 다시 로그인하세요.';
    }catch(e){if(requested===epoch){message.textContent=e.message;clearTimeout(timer);timer=null;}}
    finally{if(requested===epoch){loading=false;render();}}
  }
  async function change(path,body={},method='POST'){
    if(mutating||pending()&&path!=='accounts/login/cancel')return;
    ++epoch;loading=false;mutating=true;clearTimeout(timer);timer=null;message.textContent='설정 적용 중';invalidate();render();
    try{const next=await request(path,{method,body:JSON.stringify(body)});
      if(path.endsWith('/login')||path==='accounts')generation++;
      accept(next);message.textContent=pending()?'기본 브라우저에서 ChatGPT 로그인을 완료하세요.':'설정을 적용했습니다. 기존 조회는 법규 다시 조회로 갱신하세요.';
      if(path==='accounts')nickname.value='';
    }catch(e){message.textContent=e.message;}
    finally{mutating=false;render();if(pending()&&!timer)timer=setTimeout(()=>load(),1800);}
  }
  function mountProviderSettings(panel){
    const open=node('button','지도·법규 API 설정');open.type='button';open.className='secondary';open.id='desktop-provider-open';panel.append(open);
    const dialog=node('dialog');dialog.id='desktop-provider-dialog';dialog.className='desktop-provider-dialog';dialog.setAttribute('aria-labelledby','desktop-provider-title');
    const form=node('form');form.method='dialog';const title=node('h2','지도·법규 API 설정');title.id='desktop-provider-title';
    const info=node('p','새 값을 입력하지 않으면 기존 설정을 유지합니다. 인증값은 이 Windows 사용자에게 암호화해 저장하며 다시 표시하지 않습니다.');info.className='hint';
    const fields={};
    function keyField(id,text){const label=node('label',text),input=node('input');label.htmlFor=id;input.id=id;input.type='password';input.autocomplete='new-password';input.maxLength=4096;input.placeholder='변경할 때만 입력';const line=node('label'),check=node('input');check.type='checkbox';check.id=id+'-delete';line.className='desktop-provider-delete';line.append(check,node('span','저장한 값 삭제'));const note=node('p');note.className='hint';input.oninput=()=>{if(input.value)check.checked=false;};check.onchange=()=>{input.disabled=check.checked;if(check.checked)input.value='';};form.append(label,input,note,line);return {input,check,note};}
    form.append(title,info);fields.map=keyField('desktop-map-key','브이월드 인증키');fields.law=keyField('desktop-law-key','법령 MCP API 키');
    const domainLabel=node('label','브이월드 등록 도메인'),domain=node('input');domain.id='desktop-map-domain';domain.type='url';domain.maxLength=2048;domainLabel.htmlFor=domain.id;domain.value='http://127.0.0.1:8765';
    const domainHelp=node('p','키 발급 시 브이월드에 등록한 실제 주소와 같아야 합니다. 기본값은 http://127.0.0.1:8765입니다.');domainHelp.className='hint';
    const note=node('p');note.id='desktop-provider-message';note.setAttribute('role','status');note.setAttribute('aria-live','polite');note.className='hint';
    const actions=node('div');actions.className='desktop-account-row';const close=node('button','닫기'),save=node('button','저장');close.type='button';close.className='secondary';save.type='submit';save.id='desktop-provider-save';actions.append(close,save);form.append(domainLabel,domain,domainHelp,note,actions);dialog.append(form);document.body.append(dialog);
    const clear=()=>{for(const field of Object.values(fields)){field.input.value='';field.check.checked=false;field.input.disabled=false;}};
    close.onclick=()=>dialog.close();dialog.onclose=clear;dialog.addEventListener('cancel',event=>{if(providerSaving)event.preventDefault();});
    open.onclick=async()=>{if(!enabled||providerSaving)return;menu.open=false;clear();note.textContent='저장 상태 확인 중';save.disabled=true;dialog.showModal();try{const current=await request('provider-settings');fields.map.note.textContent=current.map_configured?'설정된 값 있음':'미설정';fields.law.note.textContent=current.law_configured?'설정된 값 있음':'미설정';domain.value=current.domain||'http://127.0.0.1:8765';note.textContent='';save.disabled=false;}catch(e){note.textContent=e.message;}};
    form.onsubmit=async event=>{event.preventDefault();if(providerSaving)return;providerSaving=true;save.disabled=true;close.disabled=true;invalidate();render();note.textContent='설정 저장 중';
      const payload={map_key:fields.map.input.value.trim()||null,law_key:fields.law.input.value.trim()||null,delete_map_key:fields.map.check.checked,delete_law_key:fields.law.check.checked,domain:domain.value.trim()||null};
      try{const current=await request('provider-settings',{method:'PATCH',body:JSON.stringify(payload)});generation++;fields.map.note.textContent=current.map_configured?'설정된 값 있음':'미설정';fields.law.note.textContent=current.law_configured?'설정된 값 있음':'미설정';
        if(typeof status!=='undefined'){status=await requestStatus();const connection=document.getElementById('connection');if(connection){connection.textContent=status.provider_configured?'앱 서버 연결됨 · 지도 인증키 설정됨.':'앱 서버 연결됨 · 지도 인증키 미설정.';connection.classList.toggle('ready',!!status.provider_configured);}if(typeof enableBackgroundMap==='function')enableBackgroundMap(true);window.siteParcelMap?.schedule();}
        note.textContent='저장했습니다. 기존 법규는 법규 다시 조회를 눌러 갱신하세요.';
      }catch(e){note.textContent=e.message;}finally{payload.map_key=null;payload.law_key=null;clear();providerSaving=false;save.disabled=false;close.disabled=false;render();}
    };
    async function requestStatus(){const response=await fetch('/api/status',{cache:'no-store'});if(!response.ok)throw new Error('설정은 저장됐지만 연결 상태를 다시 확인하지 못했습니다.');return response.json();}
  }
  function mount(){
    const header=document.querySelector('.header-meta');if(!header)return;
    host=node('div');host.className='desktop-accounts';host.id='desktop-accounts';host.hidden=true;
    menu=node('details');menu.className='desktop-account-menu';summary=node('summary','계정 선택');menu.append(summary);
    const panel=node('div');panel.className='desktop-account-panel';
    const accountLabel=node('label','ChatGPT 계정');accountSelect=node('select');accountSelect.id='desktop-account-select';accountLabel.htmlFor=accountSelect.id;
    accountSelect.onchange=()=>{const row=state?.accounts?.find(a=>a.id===accountSelect.value);change('accounts/'+encodeURIComponent(accountSelect.value)+(row&&!row.implicit&&row.status!=='READY'?'/login':'/select'));};
    accountState=node('p');accountState.className='hint';accountState.id='desktop-account-status';accountState.setAttribute('role','status');
    const actions=node('div');actions.className='desktop-account-row';relogin=node('button','다시 로그인');relogin.type='button';relogin.className='secondary';relogin.onclick=()=>change('accounts/'+encodeURIComponent(state.selected_id)+'/login');
    refresh=node('button','새로고침');refresh.id='desktop-account-refresh';refresh.type='button';refresh.className='secondary';refresh.onclick=()=>load(true);actions.append(relogin,refresh);
    const addLabel=node('label','새 계정 이름');nickname=node('input');nickname.id='desktop-account-nickname';nickname.maxLength=60;nickname.autocomplete='off';nickname.placeholder='예: 업무용';addLabel.htmlFor=nickname.id;
    add=node('button','계정 추가 · 로그인');add.id='desktop-account-add';add.type='button';add.onclick=()=>{const value=nickname.value.trim();if(!value){message.textContent='계정 이름을 입력하세요.';nickname.focus();return;}change('accounts',{nickname:value});};
    cancel=node('button','로그인 취소');cancel.id='desktop-account-cancel';cancel.type='button';cancel.className='secondary';cancel.onclick=()=>change('accounts/login/cancel');cancel.hidden=true;
    loginLink=node('a','로그인 페이지 열기');loginLink.id='desktop-account-login-link';loginLink.target='_blank';loginLink.rel='noopener noreferrer';loginLink.hidden=true;
    message=node('p');message.id='desktop-account-message';message.className='hint';message.setAttribute('role','status');message.setAttribute('aria-live','polite');
    panel.append(accountLabel,accountSelect,accountState,actions,addLabel,nickname,add,cancel,loginLink,message);mountProviderSettings(panel);menu.append(panel);
    const modelLabel=node('label','모델');modelSelect=node('select');modelSelect.id='desktop-model-select';modelLabel.htmlFor=modelSelect.id;modelSelect.setAttribute('aria-label','검색 모델');modelSelect.onchange=()=>{const target=settings().models?.find(model=>model.id===modelSelect.value);change('settings',{model:modelSelect.value,fast:target?.fast_supported===true&&!!settings().fast},'PATCH');};
    const effortLabel=node('label','사고 등급');
    effortSelect=node('select');effortSelect.id='desktop-effort-select';effortLabel.htmlFor=effortSelect.id;
    effortSelect.onchange=()=>change('settings',{reasoning_effort:effortSelect.value},'PATCH');
    fast=node('button','Fast 꺼짐');fast.id='desktop-fast';fast.type='button';fast.className='secondary';fast.setAttribute('aria-label','Fast 모드');fast.onclick=()=>change('settings',{fast:!settings().fast},'PATCH');
    host.append(menu,modelLabel,modelSelect,effortLabel,effortSelect,fast);header.prepend(host);
    document.addEventListener('click',event=>{if(!menu.contains(event.target))menu.open=false;});
    document.addEventListener('keydown',event=>{if(event.key==='Escape'&&menu.open){menu.open=false;summary.focus();}});
  }
  mount();
  window.siteDesktopAccounts={
    async configure(serverStatus){enabled=serverStatus?.desktop_accounts===true;render();if(enabled)await load();else{clearTimeout(timer);timer=null;}},
    identity:signature,
    get busy(){return enabled&&(mutating||pending()||providerSaving);}
  };
})();
