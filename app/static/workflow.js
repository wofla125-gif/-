'use strict';
(() => {
  let epoch=0,key=null,pending=null,scheduled=null;
  const labels={RECORDED:'기록 있음',NEEDS_INPUT:'입력 필요',NEEDS_SELECTION:'직접 선택 필요',DRAFT_ONLY:'초안 · 적용 검수 필요',STALE:'입력 변경 · 재검사',HISTORICAL:'과거 이력',REVIEW_REQUIRED:'무결성 확인 필요',FAIL:'알려진 위반'};
  function reset(){epoch++;key=null;clearTimeout(scheduled);$('workflow-list').replaceChildren();$('workflow-state').textContent='프로젝트를 선택하세요.';}
  function invalidate(){epoch++;key=null;$('workflow-state').textContent='저장하지 않은 변경 · 안내 갱신 필요';syncControls();}
  async function load(force=false){
    if(!project||dirty||editorLocked()||pending)return;
    const next=project.id+':'+project.revision;if(!force&&key===next)return;
    const token=++epoch,pid=project.id,revision=project.revision;
    pending=api(`/api/projects/${pid}/workflow`);
    try{
      const data=await pending;if(token!==epoch||project?.id!==pid||project.revision!==revision||dirty)return;
      const nodes=data.steps.map(s=>{const row=document.createElement('li'),link=document.createElement('a'),badge=document.createElement('strong'),reason=document.createElement('p');link.href=s.target;link.textContent=s.title;badge.textContent=labels[s.state]||s.state;badge.dataset.state=s.state;reason.textContent=s.reason;row.append(link,badge,reason);return row;});
      $('workflow-list').replaceChildren(...nodes);$('workflow-state').textContent=`${data.project.data_class} · 저장본 v${revision} · 실제 사업 검수 대기`;key=next;
    }catch(e){if(token===epoch){$('workflow-state').textContent=e.message;key=next;}}
    finally{pending=null;syncControls();}
  }
  function syncControls(){const locked=editorLocked()||dirty||!project||Boolean(pending);$('workflow-refresh').disabled=locked;if(!locked&&key!==project.id+':'+project.revision){clearTimeout(scheduled);scheduled=setTimeout(()=>load(),80);}}
  window.siteWorkflow={reset,invalidate,syncControls,load};
  $('workflow-refresh').onclick=()=>load(true);reset();
})();
