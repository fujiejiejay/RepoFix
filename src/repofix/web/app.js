'use strict';
const $ = id => document.getElementById(id);
let selected = null, task = null, events = [], tab = 'events', streamController = null;
const headers = () => ({'Content-Type':'application/json', ...($('token').value ? {'Authorization':'Bearer '+$('token').value} : {})});
function fail(error) { $('error').textContent = error.message; $('error').hidden = false; }
async function api(path, options={}) { const r=await fetch(path,{...options,headers:headers()}); if(!r.ok){const d=await r.json().catch(()=>({detail:r.statusText}));throw new Error(d.detail||r.statusText);} return r.json(); }
function render() {
  if(!task)return;
  $('detail-title').textContent=task.repository;
  $('summary').textContent=`${task.status} · ${task.id.slice(0,10)}\n${task.next_node} · ${task.steps} steps · ${task.patch_attempts} candidates\nTokens ${task.input_tokens} / ${task.output_tokens}${task.error?'\n'+task.error:''}`;
  $('cancel').disabled=!['queued','running','retry_wait'].includes(task.status);
  $('resume').disabled=!(task.status.startsWith('paused_')||task.status==='failed')||(task.next_retry_at&&Date.now()<task.next_retry_at*1000);
  $('checks').replaceChildren();
  for(const [name,r] of Object.entries(task.verification)){const e=document.createElement('span');e.className='check'+(r.exit_code?' bad':'');e.textContent=`${name}: ${r.passed.length} passed / ${r.failed.length} failed`;$('checks').append(e);}
  $('output').textContent=tab==='diff'?(task.diff||'尚无补丁'):tab==='report'?(task.report||'尚无报告'):events.map(e=>`${new Date(e.created*1000).toLocaleTimeString()}  ${e.kind}\n${JSON.stringify(e.data)}`).join('\n\n')||'等待 worker 领取任务…';
}
async function refresh() {
  const tasks=await api('/api/tasks');$('tasks').replaceChildren();
  if(!tasks.length){const p=document.createElement('p');p.className='muted';p.textContent='暂时没有任务。';$('tasks').append(p);}
  for(const item of tasks){const b=document.createElement('button');b.className='task'+(item.id===selected?' selected':'');const title=document.createElement('strong');title.textContent=item.repository;const status=document.createElement('span');status.textContent=`${item.status} · ${item.id.slice(0,8)}`;b.append(title,status);b.onclick=()=>select(item.id).catch(fail);$('tasks').append(b);}
}
async function select(id) {
  if(streamController)streamController.abort();selected=id;events=[];task=await api('/api/tasks/'+id);render();await refresh();
  streamController=new AbortController();const controller=streamController;
  try{const response=await fetch(`/api/tasks/${id}/events`,{headers:headers(),signal:controller.signal});if(!response.ok)throw new Error('无法读取执行事件');const reader=response.body.getReader();const decoder=new TextDecoder();let buffer='';
    while(true){const {value,done}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});let end;
      while((end=buffer.indexOf('\n\n'))>=0){const block=buffer.slice(0,end);buffer=buffer.slice(end+2);const data=block.split('\n').find(l=>l.startsWith('data: '));if(data){events.push(JSON.parse(data.slice(6)));if(selected!==id)return;task=await api('/api/tasks/'+id);render();}}
    }if(selected===id){task=await api('/api/tasks/'+id);render();await refresh();}
  }catch(error){if(error.name!=='AbortError')fail(error);}
}
async function connect(){ $('error').hidden=true;const [repos,health]=await Promise.all([api('/api/repositories'),api('/health')]);$('repository').replaceChildren();for(const repo of repos){const o=document.createElement('option');o.value=o.textContent=repo.id;$('repository').append(o);}$('health').textContent=`${health.execution_backend.toUpperCase()} · ${health.live_model_configured?'模型已配置':'模型待配置'} · worker 独立启动`;await refresh(); }
$('connect').onclick=()=>connect().catch(fail);$('refresh').onclick=()=>refresh().catch(fail);
$('task-form').onsubmit=async e=>{e.preventDefault();try{const payload={repository:$('repository').value,issue:$('issue').value,failure_log:$('log').value};if($('revision').value)payload.revision=$('revision').value;const created=await api('/api/tasks',{method:'POST',body:JSON.stringify(payload)});await select(created.id);}catch(error){fail(error);}};
for(const button of document.querySelectorAll('[data-tab]'))button.onclick=()=>{tab=button.dataset.tab;document.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('active',b===button));render();};
for(const name of ['cancel','resume'])$(name).onclick=async()=>{try{await api(`/api/tasks/${selected}/${name}`,{method:'POST'});if(name==='resume')await select(selected);else{task=await api('/api/tasks/'+selected);render();}}catch(error){fail(error);}};
connect().catch(fail);
