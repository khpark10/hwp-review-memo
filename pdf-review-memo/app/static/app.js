'use strict';
const $=id=>document.getElementById(id);
const terminal=new Set(['done','partial','failed','cancelled','interrupted']);
const labels={queued:'대기 중',starting:'준비 중',running:'검토 중',cancelling:'취소 중',done:'완료',partial:'일부 검토 미완료',failed:'실패',cancelled:'취소됨',interrupted:'중단됨'};
const colors={수치:'#D34955',문장:'#D99519',일관성:'#2879BE',불일치:'#2879BE',오류:'#D99519',구성:'#7658C4'};
let config,file,job,page=1,selected='',timer;
let savedConnection=null,localLlmHost='127.0.0.1',localLlmInDocker=false,connectionRevision=0;
function toast(message){$('toast').textContent=message;$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,5500)}
async function api(path,options={}){let response;try{response=await fetch(path,{credentials:'same-origin',...options})}catch{throw new Error('서버 연결과 선택한 파일을 확인해 주세요. 파일을 다시 선택한 뒤 재시도할 수 있습니다.')}if(!response.ok){let data;try{data=await response.json()}catch{data={detail:'요청 처리에 실패했습니다.'}}if(response.status===401&&!path.endsWith('/session'))showLogin();throw new Error(typeof data.detail==='string'?data.detail:'입력값을 확인하세요.')}return response.status===204?null:response.json()}
function node(tag,className,text){const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el}
function koreanDate(value,seconds=true){const date=new Date(value);if(value===null||value===undefined||value===''||isNaN(date))return '';const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',...(seconds?{second:'2-digit'}:{}),hourCycle:'h23'}).formatToParts(date);const p=Object.fromEntries(parts.map(part=>[part.type,part.value]));return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}${seconds?':'+p.second:''}`}
function eventTime(event){if(typeof event.timestamp==='number')return koreanDate(event.timestamp*1000);const at=event.at||'';if(at.includes('T'))return koreanDate(at);if(/^\d{2}:\d{2}:\d{2}$/.test(at)&&event.timezone!=='Asia/Seoul'){const [h,m,s]=at.split(':');return `${String((Number(h)+9)%24).padStart(2,'0')}:${m}:${s}`}return at}
function showLogin(){clearTimeout(timer);if(!$('login-dialog').open)$('login-dialog').showModal();$('username').focus()}
function stateClass(status){return status==='starting'||status==='cancelling'?'running':status}
async function initialize(){
  config=await api('/api/config');
  const jobLimit=config.job_timeout?`전체 작업 제한 ${config.job_timeout}초`:'전체 작업 시간 제한 없음';
  const llmLimit=config.llm_timeout?`LLM 응답 대기 ${config.llm_timeout}초`:'LLM 응답 대기 제한 없음';
  $('full-mode-description').textContent=`${jobLimit} · ${llmLimit} · 수치 문맥까지 LLM이 판정`;
  $('fast-mode-description').textContent=`${config.fast_review_minutes}분간 검토 후 PDF 작성 · 오탈자·앞뒤 모순 우선 · 수치는 프로그램 계산만`;
  $('upload-limit').textContent=`한 번에 문서 1개 · 최대 ${config.max_upload_mb}MB`;
  $('logout').hidden=!config.password_required;
  $('change-password').hidden=!(config.password_required&&config.authenticated);
  $('password-notice').hidden=!config.password_default;
  $('account-label').textContent=config.user?config.user.username:'';
  $('admin-link').hidden=!(config.user&&config.user.is_admin);
  const hours=config.retention_hours;
  const duration=hours%24===0?`${hours/24}일`:`${hours}시간`;
  $('retention-note').textContent=hours===0
    ? '원본·중간 파일·검토 결과는 내부 서버에 무제한 보관되며, 직접 삭제하기 전에는 자동 삭제되지 않습니다.'
    : `종료된 작업의 원본·결과는 마지막 변경 후 ${duration}이 지나면 자동 삭제됩니다.`;
  if(!config.authenticated){if(config.password_required)return showLogin();await api('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})}
  const preferences=await api('/api/llm-settings');
  localLlmHost=preferences.local_host;
  localLlmInDocker=Boolean(preferences.in_docker);
  applyPreferences(preferences);
  $('server-help').textContent=localLlmInDocker
    ? `Docker에서 이 PC의 서버는 ${localLlmHost}로 연결합니다. 포트는 실제 서버에 맞춰 입력하세요.`
    : '이 PC의 서버는 127.0.0.1로, 다른 PC는 IP 주소와 포트로 연결합니다.';
  await refreshJobs();const deep=/^#job=([a-f0-9]{32})$/.exec(location.hash);if(deep)await openJob(deep[1]);
}
function applyPreferences(value){
  savedConnection=value;$('llm-server').value=value.server;$('model').value=value.model;
  $('backend').value=value.backend;$('think').value=value.think;
  $('keep-medium').checked=value.keep_medium;$('chunk-lines').value=value.chunk_lines;
  for(const radio of document.querySelectorAll('input[name=review-mode]'))radio.checked=radio.value===(value.mode||'fast');
  $('llm-api-key').value='';$('clear-api-key').checked=false;
  $('settings-state').textContent=value.saved?'저장됨':'기본값 적용';updateKeyStatus();
}
function connectionValues(){
  if(!$('llm-server').reportValidity())throw new Error('LLM 서버 주소를 확인하세요.');
  const address=new URL($('llm-server').value.trim());
  const host=address.hostname.toLowerCase();
  if(localLlmInDocker&&(host==='localhost'||host.endsWith('.localhost')||host==='[::1]'||/^127\.\d+\.\d+\.\d+$/.test(host)||host==='host.docker.internal')){
    if(host!==localLlmHost){
      address.hostname=localLlmHost;
      $('llm-server').value=address.toString().replace(/\/+$/,'');settingsChanged(true);
      toast(`Docker에서 호스트 PC에 연결하도록 주소를 ${$('llm-server').value}로 바꿨습니다.`);
    }
  }
  return {server:$('llm-server').value.trim().replace(/\/+$/,''),backend:$('backend').value,
    api_key:$('llm-api-key').value||null,clear_api_key:$('clear-api-key').checked};
}
function reviewValues(){
  if(!$('model').reportValidity()||!$('chunk-lines').reportValidity())throw new Error('검토 모델과 묶음 크기를 확인하세요.');
  return {...connectionValues(),model:$('model').value.trim(),think:$('think').value,
    keep_medium:$('keep-medium').checked,chunk_lines:Number($('chunk-lines').value),mode:reviewMode()};
}
function reviewMode(){const checked=document.querySelector('input[name=review-mode]:checked');return checked?checked.value:'fast'}
const MODE_LABEL={fast:'빠른 검토',full:'정밀 검토'};
function updateKeyStatus(){
  const server=$('llm-server').value.trim().replace(/\/+$/,'');
  const hasKey=Boolean(savedConnection&&server===savedConnection.server&&savedConnection.has_api_key);
  $('llm-api-key').placeholder=hasKey?'저장된 키 사용 · 변경할 때만 입력':'인증이 없으면 비워 두세요';
  $('api-key-status').textContent=hasKey?'이 주소의 API 키가 서버에 저장되어 있습니다. 키 값은 화면에 표시하지 않습니다.':'새 주소에는 이전 서버의 저장된 키를 보내지 않습니다.';
}
function settingsChanged(connection=false){
  $('settings-state').textContent='변경됨 · 저장 전';updateKeyStatus();
  if(connection){connectionRevision++;$('model-options').replaceChildren();$('model-status').textContent='설정이 변경되었습니다. 연결을 다시 확인하세요.';$('model-status').classList.remove('error-text')}
}
for(const id of ['llm-server','backend','llm-api-key','clear-api-key'])$(id).addEventListener('input',()=>settingsChanged(true));
for(const id of ['model','think','keep-medium','chunk-lines'])$(id).addEventListener('input',()=>settingsChanged());
for(const radio of document.querySelectorAll('input[name=review-mode]'))radio.addEventListener('change',()=>settingsChanged());
for(const kind of ['default','strata','vllm','ollama'])$('preset-'+kind).addEventListener('click',()=>{
  $('llm-server').value=kind==='default'?config.llm_server:`http://${localLlmHost}:${kind==='ollama'?11434:kind==='strata'?8080:8000}`;
  $('backend').value=kind==='default'?config.llm_backend:kind==='ollama'?'ollama':'openai';
  $('model').value=kind==='default'?config.llm_model:'';$('llm-api-key').value='';$('clear-api-key').checked=false;
  settingsChanged(true);$('llm-server').focus();
});
async function persistSettings(value){
  const saved=await api('/api/llm-settings',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
  savedConnection=saved;$('llm-api-key').value='';$('clear-api-key').checked=false;
  $('settings-state').textContent='저장됨';updateKeyStatus();
}
$('save-settings').addEventListener('click',async()=>{
  const button=$('save-settings');button.disabled=true;
  try{await persistSettings(reviewValues());toast('서버와 검토 설정을 저장했습니다. 다음 검토부터 적용됩니다.')}
  catch(error){toast(error.message)}finally{button.disabled=false}
});
$('login-form').addEventListener('submit',async event=>{event.preventDefault();try{await api('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username:$('username').value,password:$('password').value})});$('password').value='';$('login-error').textContent='';$('login-dialog').close();location.reload()}catch(error){$('login-error').textContent=error.message}});
$('login-dialog').addEventListener('cancel',event=>event.preventDefault());
$('logout').addEventListener('click',async()=>{await api('/api/session',{method:'DELETE'});location.reload()});
function openPasswordDialog(){$('password-form').reset();$('password-error').textContent='';$('password-dialog').showModal();$('current-password').focus()}
$('change-password').addEventListener('click',openPasswordDialog);
$('password-notice-button').addEventListener('click',openPasswordDialog);
$('password-cancel').addEventListener('click',()=>$('password-dialog').close());
$('password-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const current=$('current-password').value,next=$('new-password').value;
  if(next!==$('confirm-password').value){$('password-error').textContent='새 비밀번호와 확인 값이 다릅니다.';return}
  const button=$('password-submit');button.disabled=true;
  try{
    await api('/api/password',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({current_password:current,new_password:next})});
    $('password-form').reset();$('password-dialog').close();$('password-notice').hidden=true;
    toast('내 비밀번호를 변경했습니다. 문서와 결과는 그대로 유지됩니다.')
  }catch(error){$('password-error').textContent=error.message}finally{button.disabled=false}
});
function chooseFile(value){if(!value)return;if(!/\.(hwp|hwpx)$/i.test(value.name))return toast('HWP 또는 HWPX 파일을 선택하세요.');if(value.size>config.max_upload_mb*1024**2)return toast('파일 크기 제한을 초과했습니다.');file=value;$('file-title').textContent=value.name;$('file-description').textContent=(value.size/1024**2).toFixed(2)+' MB · 다른 파일을 선택하려면 클릭';$('dropzone').classList.add('selected');$('start').disabled=false}
$('file').addEventListener('change',event=>chooseFile(event.target.files[0]));
$('file').addEventListener('click',event=>{event.target.value=''});
for(const name of ['dragenter','dragover'])$('dropzone').addEventListener(name,event=>{event.preventDefault();$('dropzone').classList.add('dragging')});
for(const name of ['dragleave','drop'])$('dropzone').addEventListener(name,event=>{event.preventDefault();$('dropzone').classList.remove('dragging');if(name==='drop')chooseFile(event.dataTransfer.files[0])});
document.addEventListener('dragover',event=>event.preventDefault());document.addEventListener('drop',event=>event.preventDefault());
$('start').addEventListener('click',async()=>{if(!file)return;$('start').disabled=true;try{const options=reviewValues();await persistSettings(options);const form=new FormData();form.append('file',file);form.append('options',JSON.stringify(options));const value=await api('/api/jobs',{method:'POST',body:form});await openJob(value.id)}catch(error){toast(error.message)}finally{$('start').disabled=!file}});
$('refresh-models').addEventListener('click',async()=>{
  const button=$('refresh-models');let revision=connectionRevision;button.disabled=true;
  $('model-status').textContent='서버 연결 확인 중…';$('model-status').classList.remove('error-text');
  try{
    const connection=connectionValues();revision=connectionRevision;
    $('model-status').textContent='서버 연결 확인 중…';
    const value=await api('/api/models',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(connection)});
    if(revision!==connectionRevision)return;
    $('model-options').replaceChildren(...value.models.map(name=>{const option=node('option');option.value=name;return option}));
    if(!value.error&&value.models.length&&!value.models.includes($('model').value))$('model').value=value.models[0];
    $('model-status').textContent=value.error||`${value.backend==='openai'?'vLLM / OpenAI 호환':value.backend} · 사용 가능한 모델 ${value.models.length}개`;
    $('model-status').classList.toggle('error-text',Boolean(value.error));
  }catch(error){if(revision===connectionRevision){$('model-status').textContent=error.message;$('model-status').classList.add('error-text')}}
  finally{button.disabled=false}
});
async function refreshJobs(){const values=await api('/api/jobs');if(!values.length){$('job-list').replaceChildren(node('div','empty-state','아직 맡긴 문서가 없습니다. 첫 문서를 올려 검토를 시작해 보세요.'));return}$('job-list').replaceChildren(...values.map(value=>{const row=node('button','job-row');row.style.width='100%';row.style.textAlign='left';row.append(node('span','doc-icon',value.kind.toUpperCase()));const main=node('span','job-row-main');main.append(node('strong','',value.filename),node('small','',koreanDate(value.created*1000)+' KST'+' · '+(MODE_LABEL[value.options.mode]||'정밀 검토')+' · '+value.options.model));row.append(main,node('span','status '+stateClass(value.status),labels[value.status]||value.status),node('span','muted','→'));row.addEventListener('click',()=>openJob(value.id));return row}))}
$('refresh-jobs').addEventListener('click',()=>refreshJobs().catch(error=>toast(error.message)));
async function openJob(id){clearTimeout(timer);page=1;selected='';if(location.hash!=='#job='+id)history.replaceState(null,'','#job='+id);$('home-view').hidden=true;$('job-view').hidden=false;$('detail-card').hidden=false;resetDetail();try{job=await api('/api/jobs/'+id);renderJob();pollDetail();if(!terminal.has(job.status))timer=setTimeout(poll,1200)}catch(error){toast(error.message)}}
async function poll(){try{const latest=await api('/api/jobs/'+job.id);job=latest;renderJob();if(!terminal.has(job.status))timer=setTimeout(poll,1500);else pollDetail()}catch(error){toast(error.message)}}
$('back').addEventListener('click',()=>{clearTimeout(timer);clearTimeout(detailTimer);history.replaceState(null,'',location.pathname);$('home-view').hidden=false;$('job-view').hidden=true;refreshJobs().catch(error=>toast(error.message))});
function renderJob(){$('download-source').href=`/api/jobs/${job.id}/files/source`;$('download-source').setAttribute('download','');$('download-source').hidden=false;$('job-name').textContent=job.filename;$('job-model').textContent=(MODE_LABEL[job.options.mode]||'정밀 검토')+' · '+job.options.model+' · 생각 '+job.options.think;$('job-status').textContent=labels[job.status]||job.status;$('job-status').className='status '+stateClass(job.status);const finished=terminal.has(job.status);$('cancel').hidden=finished;$('retry').hidden=!finished||job.status==='done';$('delete').hidden=!finished;$('progress-card').hidden=finished&&Boolean(job.result);$('progress-message').textContent=job.message;$('progress-number').textContent=job.progress+'%';$('progress-fill').style.width=job.progress+'%';const stage=job.stage==='llm'||job.stage==='locating'?'reviewing':job.stage;document.querySelectorAll('[data-stage]').forEach(el=>el.classList.toggle('active',el.dataset.stage===stage));$('job-error').hidden=job.status!=='failed';$('job-error').textContent=job.error||job.message;const result=job.result;$('results').hidden=!result;$('download-pdf').hidden=!result;$('warnings').hidden=!result;if(!result)return;const notes=[...result.warnings,...result.scope_notes];$('warning-title').textContent=(result.warnings.length?'확인이 필요한 항목 '+result.warnings.length+'건 · ':'')+'검토 범위 안내';$('warning-list').replaceChildren(...notes.map(note=>node('li','',note)));$('memo-count').textContent='검토 의견 '+result.findings.length+'건';for(const [id,type]of[['download-pdf','pdf'],['download-json','json'],['download-original','original']]){$(id).href=`/api/jobs/${job.id}/files/${type}`;$(id).setAttribute('download','')}renderNumericHistory();renderPage();renderMemos()}
function renderPage(){if(!job.result)return;const total=job.result.pages.length;page=Math.max(1,Math.min(page,total));$('page-label').textContent=`${page} / ${total}`;$('prev-page').disabled=page===1;$('next-page').disabled=page===total;const image=`/api/jobs/${job.id}/pages/${page}.png`;if($('page-image').getAttribute('src')!==image)$('page-image').src=image;const [width,height]=job.result.pages[page-1];const svg=$('location-overlay');svg.setAttribute('viewBox',`0 0 ${width} ${height}`);svg.replaceChildren();const found=job.result.findings.find(f=>f.id===selected&&f.page===page);if(found)for(const box of found.rects){const rect=document.createElementNS('http://www.w3.org/2000/svg','rect');rect.setAttribute('x',box[0]-2);rect.setAttribute('y',box[1]-2);rect.setAttribute('width',box[2]-box[0]+4);rect.setAttribute('height',box[3]-box[1]+4);rect.setAttribute('fill','none');rect.setAttribute('stroke',colors[found.kind]||'#775bb6');rect.setAttribute('stroke-width','2');svg.append(rect)}}
function renderMemos(){if(!job.result)return;const search=$('memo-search').value.trim().toLowerCase();const values=job.result.findings.filter(f=>(!$('filter-kind').value||f.kind===$('filter-kind').value)&&(!$('current-page-only').checked||f.page===page)&&(!search||(f.quote+' '+f.comment).toLowerCase().includes(search)));$('memo-list').replaceChildren(...values.map(f=>{const card=node('button','memo-card'+(selected===f.id?' selected':''));card.style.setProperty('--memo-color',colors[f.kind]||'#775bb6');const header=node('div','memo-card-header');header.append(node('span','memo-id',f.id),node('strong','',f.kind),node('small','',f.page?f.page+'쪽':'위치 확인 필요'));card.append(header,node('div','memo-quote',f.quote||'관련 항목의 원문을 확인하세요.'),node('p','memo-body',f.comment));if(f.context_judgment)card.append(node('p','memo-judgment','문맥 판단 · '+f.context_judgment));card.append(node('p','memo-source',f.source));card.addEventListener('click',()=>{selected=f.id;if(f.page)page=f.page;renderPage();renderMemos();if(!f.page)toast('정확한 위치를 확정하지 못한 의견입니다. 다운로드 PDF의 별도 의견 페이지에서 확인할 수 있습니다.')});return card}));if(!values.length)$('memo-list').append(node('div','empty-state','표시할 검토 의견이 없습니다.'))}
for(const id of ['filter-kind','current-page-only'])$(id).addEventListener('change',renderMemos);$('memo-search').addEventListener('input',renderMemos);
$('prev-page').addEventListener('click',()=>{page--;renderPage();renderMemos()});$('next-page').addEventListener('click',()=>{page++;renderPage();renderMemos()});$('fit-page').addEventListener('click',()=>{selected='';renderPage();renderMemos()});
$('cancel').addEventListener('click',async()=>{try{job=await api(`/api/jobs/${job.id}/cancel`,{method:'POST'});renderJob()}catch(error){toast(error.message)}});
$('retry').addEventListener('click',async()=>{try{await api(`/api/jobs/${job.id}/retry`,{method:'POST'});await openJob(job.id)}catch(error){toast(error.message)}});
$('delete').addEventListener('click',async()=>{if(!confirm('업로드한 문서와 검토 결과를 삭제할까요?'))return;try{await api(`/api/jobs/${job.id}`,{method:'DELETE'});$('back').click()}catch(error){toast(error.message)}});
initialize().catch(error=>toast(error.message));
showVersion();

// 화면 맨 아래: 어떤 코드(커밋)로, 언제 만든 이미지로 돌고 있는지
async function showVersion(){
  let v;
  try{const response=await fetch('/api/version',{credentials:'same-origin'});if(!response.ok)return;v=await response.json()}catch{return}
  const when=value=>koreanDate(value,false);
  const parts=[`v${v.version}`];
  if(v.revision)parts.push(v.revision+(v.dirty?' +수정':''));
  if(when(v.commit_date))parts.push(`커밋 ${when(v.commit_date)}`);
  if(when(v.build_time))parts.push(`빌드 ${when(v.build_time)}`);
  if(!v.revision)parts.push('개발본(커밋 정보 없음)');
  $('app-version').textContent=parts.join(' · ')+' · KST';
  $('app-version').title=[`버전 ${v.version}`,v.revision&&`커밋 ${v.revision}${v.dirty?' (커밋하지 않은 수정 포함)':''}`,
    v.commit_date&&`커밋 시각 ${v.commit_date}`,v.build_time&&`이미지 빌드 ${v.build_time}`,
    `정보 출처: ${{image:'Docker 이미지',git:'저장소(git)',unknown:'없음'}[v.source]||v.source}`].filter(Boolean).join('\n');
}

function renderNumericHistory(){const coverage=job.result.coverage;const audit=coverage.table_audit||{};const logs=job.result.numeric_context||[];$('numeric-summary').textContent=`수치 검산 · 표 ${audit.tables||0}개, 표 합계 관계 ${audit.relations||0}건 · LLM 문맥 판정 ${logs.length}건`;$('numeric-context-list').replaceChildren();const summary=node('p','muted',`일치 ${audit.pass||0}건 · 차이 ${audit.mismatch||0}건 · 미확정 ${audit.unsupported||0}건 · 문맥으로 설명된 차이 ${audit.context_explained||0}건. 셀별 계산 근거와 전체 이력은 JSON에 포함됩니다.`);$('numeric-context-list').append(summary);const actions={confirm_existing:'기존 검산 관계 확인',use_relation:'계산 관계 해석',rounding_explained:'반올림 근거 확인',not_comparable:'비교 대상 아님',needs_author:'추가 확인 필요'};for(const log of logs){const item=node('div','numeric-decision');const d=log.decision;item.append(node('strong','',d?actions[d.decision]:'문맥 판정 미완료'),node('p','',d?d.explanation:log.error));if(d&&d.evidence_quote)item.append(node('blockquote','',d.evidence_quote));$('numeric-context-list').append(item)}}


// ── 진행 상세 ──────────────────────────────────────────────────────────
const STAGE_ORDER = ['queued','converting','extracting','reviewing','locating','rendering'];
const STAGE_LABEL = {queued:'접수',converting:'PDF 변환',extracting:'문서 분석',reviewing:'LLM 검토',locating:'위치 확인',rendering:'PDF 작성',done:'완료'};
let detailSeq = 0, detailEvents = [], detailTimer, detailStartAt = 0, detailClock;

// 경과 시간은 마지막 이벤트 시각에 화면에서 흐른 시간을 더해 보여 준다.
// 서버가 보낸 elapsed(마지막 이벤트까지의 경과)에 그 이벤트를 받은 뒤 흐른 시간을 더한다.
function liveElapsed() {
  if (!detailEvents.length) return 0;
  const last = detailEvents[detailEvents.length - 1];
  if (terminal.has(job ? job.status : '')) return last.elapsed;
  return last.elapsed + (Date.now() - detailStartAt) / 1000;
}

// 빠른 검토는 시작 이벤트의 time_limit_seconds까지 남은 시간을 보여 준다.
function timeLimitLeft() {
  const start = detailEvents.find(e => e.kind === 'run');
  if (!start || !start.time_limit_seconds) return null;
  return Math.max(0, start.time_limit_seconds - liveElapsed());
}

function showTimeLimit() {
  const left = timeLimitLeft();
  $('detail-limit-box').hidden = left == null;
  if (left != null) $('detail-limit').textContent = terminal.has(job ? job.status : '') ? '—' : elapsedText(left);
  return left;
}

function startClock() {
  clearInterval(detailClock);
  if (!job) return;
  detailClock = setInterval(() => {
    if (!job || terminal.has(job.status)) { clearInterval(detailClock); detailClock = null; return; }
    $('detail-elapsed').textContent = elapsedText(liveElapsed());
    const limitLeft = showTimeLimit();
    let remaining = estimateRemaining(detailEvents);
    if (remaining != null && limitLeft != null) remaining = Math.min(remaining, limitLeft);
    if (remaining != null) $('detail-eta').textContent = elapsedText(remaining);
    const starts = detailEvents.filter(e => e.kind === 'llm' && e.phase === 'start');
    const lastStart = starts[starts.length - 1];
    const lastEvent = detailEvents[detailEvents.length - 1];
    if (lastStart && lastEvent && lastEvent.seq === lastStart.seq && !$('detail-wait').hidden) {
      const spent = Math.max(0, liveElapsed() - lastStart.elapsed);
      $('detail-wait-text').textContent = (lastStart.message || lastStart.task + ' 응답을 기다리는 중') + ' · ' + spent.toFixed(1) + '초 경과';
    }
  }, 1000);
}

// 단계 진행 메시지의 "3/12" 같은 숫자와 실제 경과 시간으로 남은 시간을 어림한다.
function estimateRemaining(events) {
  // 문장 검토처럼 '3/12'로 진척을 알리는 단계는 그 속도로 남은 시간을 계산한다.
  const stages = events.filter(e => e.kind === 'stage');
  const lastStage = stages.length ? stages[stages.length - 1] : null;
  const match = lastStage ? /(\d+)\s*\/\s*(\d+)/.exec(lastStage.message || '') : null;
  if (!match) return estimateFromLlm(events);
  const done = Number(match[1]), total = Number(match[2]);
  if (!total || done <= 0 || done > total) return estimateFromLlm(events);
  const last = lastStage;
  // 같은 이름의 앞 단계가 시작된 시각을 찾아 그 구간 속도로 남은 시간을 계산한다.
  const labelOf = (message) => (message || '').replace(/\d+\s*\/\s*\d+/, '').trim();
  const label = labelOf(last.message);
  // 같은 이름의 진행 표시가 처음 나온 시각을 기준으로 문항당 시간을 구한다.
  // 사이에 끼는 'LLM 응답 대기 중'처럼 숫자가 없는 단계는 건너뛴다.
  let startedAt = null;
  for (let i = stages.length - 1; i >= 0; i--) {
    const s = stages[i];
    const m = /(\d+)\s*\/\s*(\d+)/.exec(s.message || '');
    if (!m) continue;
    if (labelOf(s.message) !== label) break;
    if (Number(m[1]) === 1) { startedAt = s.elapsed; break; }
  }
  if (startedAt == null) return null;
  const spent = last.elapsed - startedAt;
  const finished = done - 1;
  if (finished < 1 || spent <= 1) return estimateFromLlm(events);
  return Math.max(0, (spent / finished) * (total - done));
}

// LLM 호출은 시간을 예측하기 어렵지만, 지금까지의 평균 응답 시간과
// 남은 판단 수(단계 메시지의 총계에서 현재 위치를 뺀 값)로 어림한다.
function estimateFromLlm(events) {
  const done = events.filter(e => e.kind === 'llm' && e.phase !== 'start' && e.phase !== 'retry' && !e.cached && !e.error && e.seconds > 0);
  if (done.length < 2) return null;
  const average = done.reduce((sum, e) => sum + e.seconds, 0) / done.length;

  // 가장 최근에 나온 'n/m' 진행 표시에서 남은 항목 수를 가져온다.
  let remainingItems = null;
  for (let i = events.length - 1; i >= 0; i--) {
    const m = /(\d+)\s*\/\s*(\d+)/.exec(events[i].message || '');
    if (m) { remainingItems = Number(m[2]) - Number(m[1]) + 1; break; }
  }
  if (remainingItems == null || remainingItems < 0) return null;
  // 남은 항목은 묶음 단위라 호출 수와 다르다. 보수적으로 항목당 평균 한 번으로 본다.
  return average * remainingItems;
}

function elapsedText(seconds) {
  seconds = Math.max(0, Math.round(seconds || 0));
  const h = Math.floor(seconds / 3600), m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  return h ? h + ':' + String(m).padStart(2,'0') + ':' + String(s).padStart(2,'0')
           : m + ':' + String(s).padStart(2,'0');
}

function renderDetail() {
  if (!job) return;
  const card = $('detail-card');
  if (!card) return;
  const events = detailEvents;
  const lastEvent = events[events.length - 1];
  const elapsed = liveElapsed();
  $('detail-elapsed').textContent = elapsedText(elapsed);
  const limitLeft = showTimeLimit();
  let remaining = terminal.has(job.status) ? 0 : estimateRemaining(events);
  if (remaining != null && limitLeft != null) remaining = Math.min(remaining, limitLeft);
  $('detail-eta').textContent = terminal.has(job.status) ? '—' : (remaining == null ? '계산 중' : elapsedText(remaining));

  const llmDone = events.filter(e => e.kind === 'llm' && e.phase !== 'start');
  const calls = llmDone.filter(e => e.phase !== 'retry' && !e.cached && !e.error).length;
  const retries = llmDone.filter(e => e.phase === 'retry').length;
  const cached = llmDone.filter(e => e.cached).length;
  const failed = llmDone.filter(e => e.error).length;
  $('detail-calls').textContent = calls + (failed ? ' (실패 ' + failed + ')' : '') + (retries ? ' · 토큰 확장 ' + retries + '회' : '');
  $('detail-cached').textContent = cached;
  $('detail-findings').textContent = events.filter(e => e.kind === 'finding').length;
  const secs = llmDone.filter(e => e.phase !== 'retry' && e.seconds && !e.cached && !e.error).map(e => e.seconds);
  $('detail-avg').textContent = secs.length ? (secs.reduce((a,b)=>a+b,0)/secs.length).toFixed(1) + '초' : '—';
  let tin = 0, tout = 0;
  for (const e of llmDone) {
    const u = e.usage || {};
    tin += u.prompt_tokens || 0;
    tout += u.completion_tokens || 0;
  }
  $('detail-tokens').textContent = tin.toLocaleString() + '/' + tout.toLocaleString();

  // 단계 표시
  const stageEvents = events.filter(e => e.kind === 'stage');
  const current = stageEvents.length ? stageEvents[stageEvents.length - 1].stage : null;
  const reached = new Set(stageEvents.map(e => e.stage));
  const finished = terminal.has(job.status);
  $('detail-steps').replaceChildren(...STAGE_ORDER.map(name => {
    const cls = 'detail-step' + (finished ? ' done' : (name === current ? ' now' : (reached.has(name) ? ' done' : '')));
    return node('span', cls, STAGE_LABEL[name] || name);
  }));

  // 대기 중인 LLM 판단
  const starts = events.filter(e => e.kind === 'llm' && e.phase === 'start');
  const lastStart = starts[starts.length - 1];
  // 마지막 이벤트가 곧 'start'이면 아직 답을 기다리는 중이다.
  const waiting = lastStart && lastEvent && lastEvent.seq === lastStart.seq;
  if (waiting && !finished) {
    const since = lastStart.elapsed;
    const spent = Math.max(0, liveElapsed() - since);
    $('detail-wait-text').textContent = (lastStart.message || lastStart.task + ' 응답을 기다리는 중') + ' · ' + spent.toFixed(1) + '초 경과';
    $('detail-wait').hidden = false;
  } else $('detail-wait').hidden = true;

  // 실시간 발견
  const found = events.filter(e => e.kind === 'finding');
  $('dFindCount').textContent = found.length;
  if (found.length) {
    $('detail-findings-list').replaceChildren(...found.slice().reverse().map(f => {
      const row = node('div', 'detail-feed-row');
      const badge = node('span', 'status', f.memo_kind);
      badge.style.cssText = 'background:' + (colors[f.memo_kind] || '#775bb6') + '1a;color:' + (colors[f.memo_kind] || '#775bb6');
      row.append(badge);
      const body = node('div');
      const quote = node('span', 'q', f.quote || '');
      body.append(quote, node('div', '', f.comment), node('div', 'muted', f.source + ' · 원문 ' + (f.line + 1) + '행'));
      row.append(body);
      return row;
    }));
  }

  // LLM 호출 표
  const rows = events.filter(e => e.kind === 'llm' && e.phase !== 'start').slice().reverse();
  if (rows.length) {
    $('detail-llm-rows').replaceChildren(...rows.map(e => {
      const tr = node('tr');
      const u = e.usage || {};
      const note = e.cached ? '캐시 재사용' : (e.message || (e.error ? '오류: ' + e.error : (u.completion_tokens_details && u.completion_tokens_details.reasoning_tokens ? '생각 ' + u.completion_tokens_details.reasoning_tokens : '')));
      tr.append(
        node('td', 'muted', eventTime(e)),
        node('td', '', e.task || ''),
        node('td', 'num', e.seconds != null ? e.seconds : '—'),
        node('td', 'num', u.prompt_tokens ? u.prompt_tokens.toLocaleString() : (e.prompt_chars ? '~' + Math.round(e.prompt_chars/4) : '—')),
        node('td', 'num', u.completion_tokens ? u.completion_tokens.toLocaleString() : '—'),
        node('td', 'muted', note)
      );
      return tr;
    }));
  }

  // 동작 로그
  const logLines = events.filter(e => e.kind === 'stage' || e.kind === 'run' || e.kind === 'document' || e.kind === 'findings' || e.kind === 'end');
  $('dLogCount').textContent = logLines.length;
  const pre = $('detail-log');
  const stick = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 30;
  pre.replaceChildren(...logLines.map(e => {
    const line = node('span', e.kind === 'end' && e.status === 'failed' ? 'err' : (e.kind === 'stage' ? 'ev' : 't'));
    let text = '[' + eventTime(e) + ' KST] ';
    if (e.kind === 'run') text += '▶ 시작 · ' + (MODE_LABEL[e.mode] || '정밀 검토') + (e.time_limit_seconds ? ' (제한 ' + Math.round(e.time_limit_seconds / 60) + '분)' : '') + ' · ' + e.filename + ' · 모델 ' + e.model + ' · 변환기 ' + e.converter + ' · ' + (e.source_kind || '');
    else if (e.kind === 'stage') text += e.stage + ' · ' + e.message + ' (' + (e.percent != null ? e.percent + '%' : '') + ')';
    else if (e.kind === 'document') text += '본문 ' + e.lines + '행 · 표 ' + e.tables + '개';
    else if (e.kind === 'findings') text += '의견 ' + e.count + '건 정리';
    else if (e.kind === 'end') text += (e.status === 'failed' ? '■ 실패: ' + (e.error || '') : '■ 끝 · ' + (e.status === 'partial' ? '일부 미완료' : '완료'));
    line.textContent = text + '\n';
    return line;
  }));
  if (stick) pre.scrollTop = pre.scrollHeight;
}

async function pollDetail(force) {
  if (!job) return;
  try {
    const value = await api('/api/jobs/' + job.id + '/events?since=' + detailSeq);
    if (value.events && value.events.length) {
      detailEvents = detailEvents.concat(value.events);
      if (detailEvents.length > 3000) detailEvents = detailEvents.slice(-3000);
      detailSeq = value.events[value.events.length - 1].seq;
      detailStartAt = Date.now();   // 마지막 이벤트를 받은 시각(그 뒤로 흐른 시간을 더한다)
      if (!detailClock) startClock();
    }
    renderDetail();
    if (!terminal.has(value.status)) detailTimer = setTimeout(() => pollDetail(true), 1500);
  } catch (error) {
    if (!terminal.has(job.status)) detailTimer = setTimeout(() => pollDetail(true), 3000);
  }
}

function resetDetail() {
  detailSeq = 0; detailEvents = []; clearTimeout(detailTimer); clearInterval(detailClock); detailClock = null; detailStartAt = 0;
  $('detail-findings-list').replaceChildren(node('div', 'empty-state', '검토가 진행되면 발견한 의견이 여기에 바로 쌓입니다.'));
  $('detail-llm-rows').replaceChildren();
  $('detail-log').replaceChildren();
}

for (const tab of document.querySelectorAll('[data-dtab]')) {
  tab.addEventListener('click', () => {
    document.querySelectorAll('[data-dtab]').forEach(el => el.classList.toggle('on', el === tab));
    document.querySelectorAll('.detail-panel').forEach(el => el.classList.toggle('on', el.id === tab.dataset.dtab));
  });
}
