
const API = '';
const state = { view: 'workspace', data: null, selectedRequestId: null, selectedStepId: null, userId: 'usr_jrivera' };
const $ = (sel, root=document) => root.querySelector(sel);
const esc = (s='') => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[c]));
async function api(path, opts={}){
  const res = await fetch(API + path, {headers:{'Content-Type':'application/json','X-User-Id':state.userId}, ...opts});
  const json = await res.json();
  if(!res.ok) throw new Error(json.message || json.error || res.statusText);
  return json;
}
async function load(){ state.data = await api('/api/bootstrap'); if(!state.selectedRequestId) state.selectedRequestId = state.data.requests[0]?.id; render(); }
async function requestDetail(){ return state.selectedRequestId ? await api('/api/requests/'+state.selectedRequestId) : null; }
function statusLabel(s){ return `<span class="status ${esc(s)}">${esc(String(s).replaceAll('_',' '))}</span>`; }
function shell(inner){
  const views=[['workspace','Workspace'],['dashboard','Dashboard'],['agents','Agent registry'],['metrics','Metrics'],['settings','Settings'],['audit','Audit']];
  return `<div class="app"><div class="topnav"><div class="brand"><i></i><span>Aegis</span></div><div class="nav">${views.map(([id,label])=>`<button type="button" class="${state.view===id?'active':''}" data-view="${id}">${label}</button>`).join('')}</div><div class="spacer"></div><span class="role">${esc(state.userId)}</span><button type="button" class="ghost" data-seed>Reseed demo</button></div><section class="hero"><div class="badges"><span class="badge">Self-hostable</span><span class="badge">Human-gated writes</span><span class="badge">Registry agents</span><span class="badge">Audit evidence</span></div><h1>A multi-agent control plane for <span>enterprise workflow</span>.</h1><p>Runnable MVP of the Aegis plan: chat intake, dynamic plans, approval gates, redacted artifacts, registry-defined agents, audit logs, metrics, memory policy, and seeded enterprise workflows.</p></section><main class="layout">${inner}</main></div>`;
}
function bindShell(){ document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{state.view=b.dataset.view; render();}); const seed=$('[data-seed]'); if(seed) seed.onclick=async()=>{await api('/api/seed',{method:'POST'}); state.selectedRequestId=null; await load();}; }
async function workspace(){
  const req = await requestDetail();
  if(!req) return shell('<div class="panel card">No requests seeded.</div>');
  let selectedStep = req.steps.find(s=>s.id===state.selectedStepId);
  const waitingStep = req.steps.find(s=>s.status==='awaiting_user_validation');
  if (!selectedStep || (selectedStep.status === 'done' && waitingStep)) selectedStep = waitingStep || req.steps[0];
  state.selectedStepId = selectedStep?.id;
  const artifact = req.artifacts.find(a=>a.step_id===state.selectedStepId);
  const side = `<aside class="panel side"><h3>Requests</h3>${state.data.requests.map(r=>`<button type="button" class="req ${r.id===req.id?'active':''}" data-req="${r.id}"><b>${esc(r.title)}</b><small>${esc(r.system)} · ${esc(r.status)}</small></button>`).join('')}<div class="notice mono">Role split: regular users submit and approve own gates. AI Ops promotes agent changes. Compliance co-signs production promotion.</div></aside>`;
  const chat = `<section class="pane"><div class="pane-head"><span>Chat · 30%</span></div><div class="bubble me">${esc(req.prompt)}</div><div class="bubble">I drafted an editable plan and paused any system-of-record write at a human gate.</div><div class="bubble">Selected step: ${esc(selectedStep.title)}. Review artifacts before approval.</div><form class="prompt" id="newReq"><input name="prompt" placeholder="Start a new workflow… e.g. Prepare Dentsu campaign launch package"/><button class="primary" type="submit">Plan</button></form></section>`;
  const plan = `<section class="pane"><div class="pane-head"><span>Dynamic plan · 24%</span><b>v${req.plan.version}</b></div>${req.steps.map(s=>`<div class="step ${s.status==='done'?'done':''} ${s.id===state.selectedStepId?'active':''}" data-step="${s.id}"><span class="dot">${s.status==='done'?'✓':s.position}</span><div><b>${esc(s.title)}</b><br><small>${esc(s.assigned_agent)} · ${esc(s.action_class)} · ${esc(s.gate)}</small></div></div>`).join('')}</section>`;
  const artPayload = artifact?.redacted_payload_json || selectedStep.payload_json || {};
  const artifactRows = Object.entries(artPayload).map(([k,v])=>`<div class="row"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join('');
  const artifacts = `<section class="pane"><div class="pane-head"><span>Artifacts · 46%</span><b>${esc(selectedStep.status)}</b></div><div class="artifact"><div class="pane-head"><span>${artifact?esc(artifact.name):'draft payload'}</span><b>${Math.round(selectedStep.confidence*100)}%</b></div>${artifactRows || '<p>No artifact yet. Approve or run the step to produce one.</p>'}<div class="row"><span>target system</span><b>${esc(selectedStep.target_system)}</b></div><div class="row"><span>data classes</span><b>${esc((selectedStep.data_classes||[]).join(', ') || 'none')}</b></div><div class="actions"><button type="button" class="primary" data-approve="${selectedStep.id}">Approve gate</button><button type="button" class="danger" data-override="${selectedStep.id}">Override payment terms</button></div></div><div class="notice">External writes remain gated. The backend records approvals, artifacts, traces, and hash-chained audit entries.</div></section>`;
  return shell(`<div class="workspace">${side}<section class="panel content"><div class="toolbar"><h2>${esc(req.title)}</h2>${statusLabel(req.status)}<span class="status">${esc(req.workflow)}</span><span class="status">${esc(req.compliance_flag)}</span></div><div class="three">${chat}${plan}${artifacts}</div></section></div>`);
}
function dashboard(){
  return shell(`<div class="grid">${state.data.requests.map(r=>`<div class="card"><h3>${esc(r.title)}</h3><p>${esc(r.prompt)}</p>${statusLabel(r.status)}<p class="mono">${esc(r.system)} · ${esc(r.opened_at)}</p></div>`).join('')}</div>`);
}
function agents(){
  return shell(`<div class="split"><section class="panel card"><h2>Agent registry</h2><p>Form-backed definitions compiled into runtime agent specs. Markdown remains the versioned source artifact.</p>${state.data.agents.map(a=>`<div class="card"><h3>${esc(a.name)} <small>v${esc(a.version)}</small></h3><p>${esc(a.role)}</p><p class="mono">gate: ${esc(a.gate_policy)} · status: ${esc(a.status)}</p></div>`).join('')}</section><section class="panel card"><h2>Source preview</h2><pre class="markdown">${esc(state.data.agents[0]?.markdown || '')}</pre></section></div>`);
}
function metrics(){
  const m=state.data.metrics; const trace=m.trace||{};
  return shell(`<div class="grid"><div class="card dark"><h3>Requests</h3><div class="metric">${Object.values(m.requests||{}).reduce((a,b)=>a+b,0)}</div><p>${Object.entries(m.requests||{}).map(([k,v])=>`${k}: ${v}`).join(' · ')}</p></div><div class="card dark"><h3>Approvals</h3><div class="metric">${m.approvals?.approvals||0}</div><p>Human gates recorded as SOX evidence.</p></div><div class="card dark"><h3>Tokens</h3><div class="metric">${(trace.tokens_in||0)+(trace.tokens_out||0)}</div><p>Trace summaries indexed for retrieval; WORM audit is system of record.</p></div></div><section class="panel card" style="margin-top:18px"><h2>Agent quality</h2><div class="table"><table><thead><tr><th>Agent</th><th>Steps</th><th>Avg confidence</th></tr></thead><tbody>${(m.agents||[]).map(a=>`<tr><td>${esc(a.agent)}</td><td>${a.steps}</td><td>${Number(a.avg_confidence||0).toFixed(2)}</td></tr>`).join('')}</tbody></table></div></section>`);
}
function settings(){
  const s=state.data.settings;
  return shell(`<div class="grid">${Object.entries(s).map(([k,v])=>`<div class="card"><h3>${esc(k.replaceAll('_',' '))}</h3><pre class="markdown">${esc(JSON.stringify(v,null,2))}</pre></div>`).join('')}</div>`);
}
async function audit(){
  const rows = await api('/api/audit');
  return shell(`<section class="panel card"><h2>Hash-chained audit log</h2><div class="audit">${rows.map(r=>`<div class="audit-item"><b>${r.seq}. ${esc(r.action)}</b><p class="mono">actor=${esc(r.actor)} · hash=${esc(r.hash.slice(0,18))} · prev=${esc(r.prev_hash.slice(0,18))}</p><small>${esc(JSON.stringify(r.payload_json))}</small></div>`).join('')}</div></section>`);
}
async function render(){
  let html = '';
  if(!state.data) html = shell('<div class="panel card">Loading…</div>');
  else if(state.view==='workspace') html = await workspace();
  else if(state.view==='dashboard') html = dashboard();
  else if(state.view==='agents') html = agents();
  else if(state.view==='metrics') html = metrics();
  else if(state.view==='settings') html = settings();
  else if(state.view==='audit') html = await audit();
  $('#app').innerHTML = html; bindShell(); bindView();
}
function bindView(){
  document.querySelectorAll('[data-req]').forEach(b=>b.onclick=async()=>{state.selectedRequestId=b.dataset.req; state.selectedStepId=null; await render();});
  document.querySelectorAll('[data-step]').forEach(b=>b.onclick=async()=>{state.selectedStepId=b.dataset.step; await render();});
  document.querySelectorAll('[data-approve]').forEach(b=>b.onclick=async()=>{await api(`/api/steps/${b.dataset.approve}/approve`,{method:'POST',body:JSON.stringify({decision:'approved'})}); await load();});
  document.querySelectorAll('[data-override]').forEach(b=>b.onclick=async()=>{await api(`/api/steps/${b.dataset.override}/approve`,{method:'POST',body:JSON.stringify({decision:'override',diff:{payload:{payment_terms:'Net-30',override_reason:'User correction at gate'}}})}); await load();});
  const form=$('#newReq'); if(form) form.onsubmit=async(e)=>{e.preventDefault(); const prompt=new FormData(form).get('prompt'); if(!prompt) return; const req=await api('/api/requests',{method:'POST',body:JSON.stringify({prompt, workflow: prompt.toLowerCase().includes('claim')?'claims':prompt.toLowerCase().includes('campaign')?'ad_campaign':'procurement'})}); state.selectedRequestId=req.id; state.selectedStepId=null; await load();};
}
load().catch(err=>{$('#app').innerHTML=`<pre>${esc(err.stack||err)}</pre>`});
