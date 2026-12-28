/** Global conversation and turn cancellation use the owner's durable inbox. */
(() => {
  const el=id=>document.getElementById(id);
  const {api}=window.agentNavigation;
  const input=el('input'),interrupt=el('interrupt');
  const view=new UCAgentConsoleView({output:el('console-output'),notice:el('notice'),newButton:el('latest'),
    tabs:{message:el('message'),console:el('console')},input,request:async path=>{
      const response=await fetch(path);
      if(!response.ok)throw Error('Global session unavailable');
      return response.json();
    }});
  el('clear').onclick=()=>view.clear();
  const send=async body=>{
    el('action-error').textContent='';
    try{await api('/action',body);await refresh();return true;}
    catch(error){el('action-error').textContent=error.message;return false;}
  };
  document.querySelector('form').onsubmit=async event=>{
    event.preventDefault();
    const message=input.value.trim();
    if(!message||input.disabled)return;
    input.disabled=true;
    try{if(await send({action:'message',message}))input.value='';}
    finally{input.disabled=false;input.focus();}
  };
  async function refresh(){
    try{
      const {inbox}=await api('');
      interrupt.disabled=!inbox.active_operation;
      interrupt.onclick=()=>send({action:'interrupt',operation_id:inbox.active_operation});
      await view.refresh();
    }catch(error){el('notice').textContent=error.message;}
  }
  refresh();setInterval(refresh,2000);
})();
