/** Navigate the current Super and its delegated attempts. */
(() => {
  if(!['super','sub'].includes(document.documentElement.dataset.role))return;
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
  const nav=ui('nav'),drawer=ui('dialog'),list=ui('div'),search=ui('input');
  nav.id='agent-path';drawer.id='agent-drawer';
  const toggle=button('Agents',()=>{drawer.showModal();refresh();search.focus();});
  const [prefix,local]=location.pathname.split('api/local-actors/');
  const base=prefix.endsWith('/')?prefix:prefix+'/';
  const [owner,child,attempt]=local?local.split('/'):[];
  const request=async(path,body)=>{
    const response=await fetch(base+'api/'+path,body===undefined?{}:{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'Execution unavailable');
    return data;
  };
  nav.append(toggle,link('Super',base));
  if(child)nav.append(' / ',ui('span',child+' · attempt '+attempt));
  document.getElementById('hdr').firstElementChild.after(nav);
  drawer.append(button('Close',()=>drawer.close()),search,list);
  document.body.append(drawer);
  search.placeholder='Search Subs';
  const session=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
  window.agentNavigation={superUrl:base,guide:message=>request('runtime/guide-sub?'+
    new URLSearchParams({expected_client_id:owner,guide_sub:child,attempt}),{message,session_id:session})};
  let serial=0;
  async function refresh(){
    const current=++serial;
    try{
      const query=owner?'?'+new URLSearchParams({expected_client_id:owner}):'';
      const {data}=await request('runtime/status'+query);
      if(current!==serial)return;
      const rows=data.children||[];
      list.replaceChildren();
      for(const row of rows){
        const label=[row.display_name||row.sub_id,'attempt '+row.sub_attempt,row.status].join(' · ');
        if(!label.toLowerCase().includes(search.value.toLowerCase()))continue;
        const line=ui('div',undefined,'agent-row');
        const path=base+'api/local-actors/'+[data.client_id,row.sub_id,row.sub_attempt].map(encodeURIComponent).join('/')+'/';
        if(row.workspace_active&&!row.historical&&!row.final)line.append(link(label,path));
        else if(base.startsWith('/task/'))line.append(link(label,'/task/history/?'+new URLSearchParams({
          task:data.task_id,client:data.client_id,sub:row.sub_id,attempt:row.sub_attempt})));
        else line.append(ui('span',label+' · workspace closed'));
        list.append(line);
      }
      if(!rows.length)list.textContent='No delegated tasks';
    }catch(error){if(current===serial)list.textContent=error.message;}
  }
  search.oninput=refresh;
  if(child)document.getElementById('runtime-cmd-input').placeholder='Send guidance to Super about this Sub…';
  setInterval(()=>{if(drawer.open)refresh();},5000);
})();
