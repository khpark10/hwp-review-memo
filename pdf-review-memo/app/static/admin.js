'use strict';
const $=id=>document.getElementById(id);
const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el};
let users=[];
function message(text,error=false){$('message').textContent=text;$('message').className=error?'error-text':''}
async function api(path,method='GET',data){const response=await fetch(path,{method,credentials:'same-origin',headers:{'Content-Type':'application/json'},...(data===undefined?{}:{body:JSON.stringify(data)})});const value=await response.json();if(!response.ok)throw new Error(typeof value.detail==='string'?value.detail:'입력값을 확인하세요.');return value}
async function action(button,fn){button.disabled=true;try{await fn()}catch(error){message(error.message,true)}finally{button.disabled=false}}
async function refresh(){
  const history=await api('/api/admin/history');users=await api('/api/admin/users');
  $('users').replaceChildren();
  for(const user of users){
    const row=node('div');row.className='account-row';const heading=node('div');heading.className='account-heading';heading.append(node('strong',user.username),node('span',user.is_admin?'관리자':user.active?'사용 중':'비활성'),node('span',user.must_change_password?'비밀번호 변경 필요':''));row.append(heading);
    if(!user.is_admin){
      const controls=node('form');controls.className='account-actions';const password=node('input');password.type='password';password.minLength=8;password.maxLength=256;password.autocomplete='new-password';password.required=true;password.placeholder='새 임시 비밀번호';password.setAttribute('aria-label',user.username+'의 새 임시 비밀번호');const reset=node('button','비밀번호 재설정');reset.className='secondary';reset.type='submit';
      controls.append(password,reset);controls.addEventListener('submit',event=>{event.preventDefault();action(reset,async()=>{await api('/api/admin/users/'+user.id,'PATCH',{password:password.value});password.value='';await refresh();message(user.username+'의 비밀번호를 재설정했습니다. 기존 로그인 세션은 종료됩니다.')})});
      const toggle=node('button',user.active?'비활성화':'다시 활성화');toggle.className='text-button';toggle.type='button';toggle.addEventListener('click',()=>action(toggle,async()=>{await api('/api/admin/users/'+user.id,'PATCH',{active:!user.active});await refresh();message('계정 상태를 변경했습니다. 기록은 보존됩니다.')}));controls.append(toggle);row.append(controls);
    }else row.append(node('p','admin 비밀번호는 문서 검토실의 ‘비밀번호 변경’에서 변경하세요.'));
    $('users').append(row);
  }
  $('legacy-history').replaceChildren();
  if(!history.length)$('legacy-history').append(node('p','이관할 이전 기록이 없습니다.'));
  for(const group of history){
    const row=node('div');row.className='history-row';const details=node('details');details.append(node('summary',`${group.jobs}건 · 현재 ${group.username} · 기록 ${group.owner.slice(0,8)}`));const list=node('ul');for(const filename of group.filenames||[])list.append(node('li',filename));details.append(list);row.append(details);
    const controls=node('div');controls.className='account-actions';const select=node('select');select.setAttribute('aria-label','기록 '+group.owner.slice(0,8)+'의 소유 계정');for(const user of users.filter(user=>user.active)){const option=node('option',user.username);option.value=user.id;option.selected=user.id===group.user_id;select.append(option)}const button=node('button','선택 계정으로 이관');button.className='secondary';button.addEventListener('click',()=>action(button,async()=>{await api('/api/admin/history/'+group.owner,'PUT',{user_id:select.value});await refresh();message('기록을 선택한 계정에 연결했습니다. 원본과 결과는 그대로 보존됩니다.')}));controls.append(select,button);row.append(controls);$('legacy-history').append(row);
  }
}
$('create-user').addEventListener('submit',event=>{event.preventDefault();const button=event.submitter;action(button,async()=>{await api('/api/admin/users','POST',{username:$('new-username').value,password:$('user-password').value});$('create-user').reset();await refresh();message('계정을 만들었습니다. 아이디와 임시 비밀번호를 사용자에게 전달하세요.')})});
(async()=>{try{const config=await api('/api/config');if(!config.user||!config.user.is_admin){message(config.authenticated?'관리자만 사용할 수 있습니다.':'문서 검토실에서 admin으로 로그인한 뒤 사용자 관리를 열어 주세요.',true);return}await refresh();$('admin-content').hidden=false}catch(error){message(error.message,true)}})();
