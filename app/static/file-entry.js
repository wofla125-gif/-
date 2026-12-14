'use strict';
// This relative asset also loads when index.html is opened directly from disk.
if(location.protocol==='file:'){
  const panel=document.createElement('main'),heading=document.createElement('h1'),text=document.createElement('p'),link=document.createElement('a');
  heading.textContent='앱은 로컬 서버에서 실행하세요.';
  text.textContent='이 HTML 파일을 직접 열면 프로젝트 저장·지도·계산 API가 연결되지 않습니다. 프로젝트 폴더의 시작.cmd를 실행한 뒤 http://127.0.0.1:8765/를 여세요.';
  link.href='../../시작안내.html';link.textContent='실행·설치·시험 보고서 안내 열기';
  panel.style.cssText='display:block;max-width:850px;margin:70px auto;padding:28px;font:16px/1.8 system-ui;color:#253f33';panel.append(heading,text,link);document.body.replaceChildren(panel);
}
