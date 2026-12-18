/** One scoped, paged navigation tree for Global, Super and Sub. */
(() => {
  const role=document.documentElement.dataset.role;
  const [root,selection]=location.pathname.split('api/session/actors/');
  if(role!=='global'&&!selection)return;
  const [task,client,sub]=selection?selection.split('/'):[];
  const ui=(tag,text,cls)=>{
    const el=document.createElement(tag);
    if(text!==undefined)el.textContent=text;
    if(cls)el.className=cls;
    return el;
  };
  const button=(text,action)=>{
    const el=ui('button',text);
    el.onclick=action;
    return el;
  };
  const link=(title,path)=>{
    const el=ui('a',title);
    el.href=path;
    if(path===location.pathname)el.setAttribute('aria-current','page');
    return el;
  };
  const actor=(id,run,child='-',attempt=0)=>root+'api/session/actors/'+[id,run,child,attempt].map(encodeURIComponent).join('/')+'/';
  async function api(path,body){
    const options=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
    const response=await fetch(root+'api/session'+path,options);
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Connection unavailable');
    return data;
  }
  const nav=ui('nav'),drawer=ui('dialog'),list=ui('div'),search=ui('input');
  nav.id='agent-path';drawer.id='agent-drawer';
  const toggle=button('Agents',()=>{drawer.showModal();render();search.focus();});
  nav.append(toggle,link('Global',root));
  if(task)nav.append(' / ',link(task,actor(task,client)));
  if(sub&&sub!=='-')nav.append(' / ',ui('span',sub));
  document.getElementById('hdr').firstElementChild.after(nav);
  const header=ui('header');
  header.append(ui('strong','Agents'),button('Close',()=>drawer.close()));
  search.placeholder='Search this page';search.type='search';
  drawer.append(header,search,link('Global',root),list);document.body.append(drawer);
  drawer.onclick=e=>{if(e.target===drawer&&e.clientX>drawer.getBoundingClientRect().right)drawer.close();};
  const key='agents:'+root;
  const state=JSON.parse(sessionStorage.getItem(key)||'{"page":{},"expanded":{},"children":{}}');
  if(task)state.expanded[task]=true;
  function paging(page,select){
    const bar=ui('div',undefined,'agent-paging');
    if(page.has_previous)bar.append(button('First',()=>select({})),button('Previous',()=>select({before:page.first})));
    if(page.has_more)bar.append(button('Next',()=>select({after:page.cursor})));
    return bar;
  }
  const sessionId=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  const action=(name,row,extra={})=>api('/action',{session_id:sessionId,action:name,task_id:row.task_id,client_id:row.client_id,...extra});
  function taskActions(row){
    if(row.task_outcome==='succeeded'&&row.evidence_status==='accepted')return [];
    if(['stopped','failed'].includes(row.process_status))return row.continuation?.status==='pending'?[]:['continue'];
    if(['pending','waiting','preparing','starting'].includes(row.process_status))return ['cancel'];
    if(row.process_status!=='running'||row.status==='stopping')return [];
    if(row.cmd_api.status!=='running'||row.continuation?.status==='pending')return ['cancel'];
    if(['idle','paused'].includes(row.status))return ['continue','cancel'];
    if(row.status==='running')return ['pause','cancel'];
    return ['cancel'];
  }
  function entry(row,summary){
    const line=ui('div',undefined,'agent-row');
    const id=row.task_id;
    const title=[row.agent_role,row.display_name||row.task_name||row.dut_name,row.display_name?null:id,row.status,row.stage_count?Math.min(row.stage_index+1,row.stage_count)+'/'+row.stage_count:''].filter(Boolean).join(' · ');
    if(!summary&&row.agent_role!=='single')line.append(button(state.expanded[id]?'−':'+',()=>{state.expanded[id]=!state.expanded[id];render();}));
    const active=row.process_status==='running'&&row.cmd_api.status==='running';
    if(active)line.append(link(title,actor(id,row.client_id)));
    else line.append(link(title,historyPath(id,row.client_id)));
    if(summary){
      const controls=ui('div');
      for(const name of taskActions(row)){
        const control=button(name[0].toUpperCase()+name.slice(1),async()=>{
          if(!confirm(name+' '+id+'?'))return;
          control.disabled=true;
          try{
            const result=await action(name,row);
            if(!result.accepted)throw Error(result.error||result.next_action);
            await render();
          }
          catch(error){alert(error.message);}
          finally{control.disabled=false;}
        });
        controls.append(control);
      }
      line.append(controls);
    }
    return line;
  }
  function historyPath(task,client,sub){
    const params=new URLSearchParams({task,client});
    if(sub)params.set('sub',sub);
    return root+'api/session/history/?'+params;
  }
  async function children(parent,container){
    const id=parent.task_id;
    const params=new URLSearchParams({task_id:id,...state.children[id]});
    try{
      const page=await api('/children?'+params);
      for(const row of page.children){
        const name=[row.display_name||row.sub_id,row.workspace_mode,row.status].filter(Boolean).join(' · ');
        const live=row.client_id===parent.client_id&&!row.historical&&!row.final&&row.workspace_active;
        container.append(ui('div',undefined,'agent-row'));
        container.lastChild.append(live?link(name,actor(id,row.client_id,row.sub_id,row.sub_attempt)):
          link(name,historyPath(id,row.client_id,row.sub_id)));
      }
      container.append(paging(page,page=>{state.children[id]=page;render();}));
    }catch(error){container.textContent=error.message;}
  }
  const summary=document.getElementById('task-summary');
  let version=0;
  async function render(){
    const token=++version;
    sessionStorage.setItem(key,JSON.stringify(state));
    try{
      const count=await api('/counts');
      toggle.textContent='Agents'+(count.waiting_human?' · '+count.waiting_human:'');
      if(summary)document.getElementById('counts').textContent=count.active+' active · '+count.waiting_human+' waiting for you';
      if(!drawer.open&&!summary)return;
      const page=await api('/tasks?'+new URLSearchParams(state.page));
      if(token!==version)return;
      const select=next=>{state.page=next;render();};
      list.replaceChildren();summary?.replaceChildren();
      for(const row of page.agents){
        summary?.append(entry(row,true));
        const title=[row.agent_role,row.task_id,row.display_name,row.task_name,row.dut_name,row.workflow,row.status].join(' ').toLowerCase();
        if(!title.includes(search.value.toLowerCase()))continue;
        list.append(entry(row,false));
        if(drawer.open&&row.agent_role!=='single'&&state.expanded[row.task_id]){
          const container=ui('div',undefined,'agent-children');
          list.append(container);children(row,container);
        }
      }
      list.append(paging(page,select));summary?.append(paging(page,select));
    }catch(error){(drawer.open?list:summary||toggle).textContent=error.message;}
  }
  search.oninput=render;
  window.agentNavigation={api,root,superUrl:actor(task,client),guide:message=>action('guide',{task_id:task,client_id:client},
    {sub_id:sub,attempt:Number(selection.split('/')[3]),message})};
  if(role==='sub')document.getElementById('runtime-cmd-input').placeholder='Send guidance to Super about this Sub…';
  render();setInterval(render,5000);
})();
