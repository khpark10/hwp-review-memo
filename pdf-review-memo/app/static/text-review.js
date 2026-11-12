'use strict';
const $=id=>document.getElementById(id);
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el};
let maxChars=100000,controller=null,result=null,ready=false;
function toast(message){$('toast').textContent=message;$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,4500)}
function showLogin(){if(!$('login-dialog').open)$('login-dialog').showModal();$('username').focus()}
async function api(path,options={}){const response=await fetch(path,{credentials:'same-origin',...options});if(!response.ok){let value;try{value=await response.json()}catch{value={detail:'서버 요청을 완료하지 못했습니다.'}}if(response.status===401)showLogin();throw new Error(value.detail||'요청을 처리하지 못했습니다.')}return response.json()}
function updateCount(){const length=Array.from($('source-text').value).length;$('character-count').textContent=`${length.toLocaleString()} / ${maxChars.toLocaleString()}자`;$('character-count').style.color=length>maxChars?'var(--red)':'';$('start-review').disabled=!ready||Boolean(controller)||!$('source-text').value.trim()||length>maxChars;updateResultContext()}
function updateResultContext(){if(!result||!result.finished||controller)return;const changed=$('source-text').value!==result.source||$('instructions').value!==result.instructions;$('response-title').textContent=changed?'이전 글의 검토 결과입니다':result.title;$('response-summary').textContent=changed?'원문 또는 검토 요청이 변경되었습니다. 아래는 이전 검토의 의견입니다. 바꾼 글을 다시 검토하려면 텍스트 검토를 눌러 주세요.':result.summary}
function modelLabel(){$('model-label').textContent=$('model').value+' · 생각 '+$('think').value}
async function initialize(){
  const config=await api('/api/config');maxChars=config.text_review_max_chars||100000;updateCount();
  $('logout').hidden=!config.password_required;
  if(!config.authenticated){if(config.password_required){showLogin();return}await api('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})}
  const preferences=await api('/api/llm-settings');$('model').value=preferences.model;$('think').value=preferences.think;
  $('server-label').textContent=`현재 연결: ${preferences.server} · ${preferences.backend==='auto'?'자동 감지':preferences.backend}`;
  ready=true;modelLabel();updateCount();
}
function busy(value){$('source-text').readOnly=value;$('instructions').readOnly=value;$('model').disabled=value;$('think').disabled=value;$('clear-text').disabled=value;$('refresh-models').disabled=value;document.querySelectorAll('[data-focus]').forEach(button=>button.disabled=value);$('stop-review').hidden=!value;$('start-review').hidden=value;$('response').setAttribute('aria-busy',String(value));updateCount()}
function log(message){$('review-log').append(node('li','',message));$('review-history').hidden=false}
function warning(message){$('review-warnings').append(node('li','',message));$('review-warnings').hidden=false}
function showFinding(finding){
  result.findings.push(finding);
  const card=node('article','text-finding');card.dataset.severity=finding.severity;
  const meta=node('div','finding-meta');meta.append(node('span','finding-severity',finding.severity),node('strong','',finding.kind),node('span','',`${finding.id}번째 의견 · 원문 ${finding.line}줄`));
  const suggestion=node('p','finding-suggestion');suggestion.append(node('strong','','수정 제안'),document.createTextNode(finding.suggestion));
  card.append(meta,node('blockquote','',finding.quote),node('p','finding-problem',finding.problem),suggestion,node('p','finding-source',finding.source));$('findings').append(card);$('copy-result').hidden=false;
}
function receive(event){
  if(event.kind==='heartbeat')return;
  if(event.kind==='progress'){$('progress-message').textContent=event.message;log(event.message)}
  else if(event.kind==='start'){$('response-summary').textContent=`${event.characters.toLocaleString()}자 · ${event.chunks}개 구간을 ${event.model} 모델로 검토합니다.`}
  else if(event.kind==='finding')showFinding(event.finding);
  else if(event.kind==='warning'){warning(event.message);result.warnings.push(event.message)}
  else if(event.kind==='section')log(event.index==='cross'?'구간 사이 대조 완료':`${event.index}/${event.total} 구간 검토 완료`);
  else if(event.kind==='error'){result.finished=true;result.status='partial';result.summary=event.message;result.title='검토를 완료하지 못했습니다';$('response-title').textContent=result.title;$('response-summary').textContent=event.message;$('response').classList.add('is-partial')}
  else if(event.kind==='done'){
    result.finished=true;result.status=event.status;result.summary=event.summary;
    result.title=event.status==='partial'?'일부 검토가 남아 있습니다':event.findings?'검토 의견을 확인해 주세요':'특별한 문제를 발견하지 못했습니다';$('response-title').textContent=result.title;
    $('response-summary').textContent=event.summary;$('response').classList.add(event.status==='partial'?'is-partial':'is-complete');
    for(const message of event.warnings){if(!result.warnings.includes(message)){warning(message);result.warnings.push(message)}}
    $('response-scope').textContent=`검토 범위: ${event.scope} · ${event.completed}/${event.total}개 구간 완료. 문체 개선 제안은 필요한 경우에만 선택해 적용하세요.`;
    $('copy-result').hidden=false;log('검토 '+(event.status==='partial'?'일부 미완료':'완료'));
  }
}
$('review-form').addEventListener('submit',async event=>{
  event.preventDefault();if(controller||!ready||!$('source-text').value.trim())return;
  if(Array.from($('source-text').value).length>maxChars){toast(`한 번에 ${maxChars.toLocaleString()}자까지 검토할 수 있습니다.`);return}
  controller=new AbortController();const signal=controller.signal;
  result={findings:[],warnings:[],summary:'',finished:false,status:'running',source:$('source-text').value,instructions:$('instructions').value};
  $('response').hidden=false;$('response').classList.remove('is-complete','is-partial');$('response-title').textContent='검토 중입니다';$('response-summary').textContent='';$('findings').replaceChildren();$('review-log').replaceChildren();$('review-warnings').replaceChildren();$('review-warnings').hidden=true;$('review-history').hidden=true;$('response-scope').textContent='';$('copy-result').hidden=true;$('review-progress').hidden=false;$('progress-message').textContent='검토를 준비하는 중';busy(true);
  $('response').scrollIntoView({behavior:'smooth',block:'start'});
  try{
    const response=await fetch('/api/text-review',{method:'POST',credentials:'same-origin',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({text:$('source-text').value,instructions:$('instructions').value,model:$('model').value,think:$('think').value})});
    if(!response.ok){const value=await response.json();if(response.status===401)showLogin();throw new Error(value.detail||'검토 요청을 처리하지 못했습니다.')}
    const reader=response.body.getReader(),decoder=new TextDecoder();let pending='';
    while(true){const {done,value}=await reader.read();if(done){pending+=decoder.decode();break}pending+=decoder.decode(value,{stream:true});let boundary;while((boundary=pending.indexOf('\n'))>=0){const line=pending.slice(0,boundary);pending=pending.slice(boundary+1);if(line.trim())receive(JSON.parse(line))}}
    if(pending.trim())receive(JSON.parse(pending));
    if(!result.finished)throw new Error('서버와의 연결이 끝나 전체 검토 완료를 확인하지 못했습니다. 원문은 그대로 남아 있습니다.');
  }catch(error){
    result.finished=true;result.status='partial';result.summary=error.name==='AbortError'?'검토를 중단했습니다. 지금까지 받은 의견만 표시합니다.':error.message;
    result.title=error.name==='AbortError'?'검토를 중단했습니다':'검토를 완료하지 못했습니다';$('response-title').textContent=result.title;$('response-summary').textContent=result.summary;$('response').classList.add('is-partial');$('copy-result').hidden=false;
  }finally{controller=null;busy(false);$('review-progress').hidden=true}
});
$('source-text').addEventListener('input',updateCount);
$('instructions').addEventListener('input',updateResultContext);
$('source-text').addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key==='Enter'&&!controller){event.preventDefault();$('review-form').requestSubmit()}});
$('stop-review').addEventListener('click',()=>{if(controller)controller.abort()});
$('clear-text').addEventListener('click',()=>{$('source-text').value='';updateCount();$('source-text').focus()});
document.querySelectorAll('[data-focus]').forEach(button=>button.addEventListener('click',()=>{$('instructions').value=button.dataset.focus;updateResultContext()}));
for(const id of ['model','think'])$(id).addEventListener('input',modelLabel);
$('refresh-models').addEventListener('click',async()=>{const button=$('refresh-models');button.disabled=true;try{const value=await api('/api/models');if(value.error)throw new Error(value.error);$('model-options').replaceChildren(...value.models.map(name=>{const option=node('option');option.value=name;return option}));$('model-status').textContent=`모델 ${value.models.length}개를 확인했습니다.`}catch(error){$('model-status').textContent=error.message}finally{button.disabled=Boolean(controller)}});
$('copy-result').addEventListener('click',async()=>{
  if(!result)return;const parts=[result.finished?result.summary:'검토 중입니다. 지금까지 받은 의견이며 전체 검토는 완료되지 않았습니다.'];for(const f of result.findings)parts.push(`\n${f.id}. [${f.severity} · ${f.kind}] 원문 ${f.line}줄\n원문: ${f.quote}\n${f.problem}\n수정 제안: ${f.suggestion}`);if(result.warnings.length)parts.push('\n검토 미완료 안내\n'+result.warnings.join('\n'));const text=parts.join('\n');
  try{if(navigator.clipboard&&window.isSecureContext)await navigator.clipboard.writeText(text);else{const area=node('textarea');area.value=text;area.style.cssText='position:fixed;left:-10000px;top:0';document.body.append(area);area.select();const ok=document.execCommand('copy');area.remove();if(!ok)throw new Error('copy failed')}toast('검토 결과를 복사했습니다.')}catch{toast('자동으로 복사하지 못했습니다. 화면의 검토 결과를 선택해 복사해 주세요.')}
});
$('login-form').addEventListener('submit',async event=>{event.preventDefault();try{await api('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:$('username').value,password:$('password').value})});$('password').value='';$('login-error').textContent='';$('login-dialog').close();location.reload()}catch(error){$('login-error').textContent=error.message}});
$('login-dialog').addEventListener('cancel',event=>event.preventDefault());
$('logout').addEventListener('click',async()=>{if(controller)controller.abort();try{await api('/api/session',{method:'DELETE'});ready=false;location.reload()}catch(error){toast(error.message)}});
initialize().catch(error=>toast(error.message));
