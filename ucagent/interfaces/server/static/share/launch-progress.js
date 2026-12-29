/** Read-only tracking for confirmed executions. One scheduler per Launch tab. */
'use strict';

function createLaunchProgress({get, panel, linkFor, storage, onFocus, document:page, schedule=setTimeout, unschedule=clearTimeout}){
  const labels={accepted:'Verified',verifying:'Execution ended · awaiting verification',
    preparation_failed:'Preparation failed',verification_failed:'Verification failed',
    queued:'Queued',preparing:'Preparing',starting:'Starting',pending:'Pending',
    waiting_human:'Waiting for review',idle:'Waiting for input',running:'Running',
    stopped:'Stopped',stopping:'Stopping',failed:'Failed',paused:'Paused',cancelled:'Cancelled',
    unavailable:'Execution record unavailable'};
  const key='ucagent.launch.receipts';
  const rows=new Map();
  let root, focus, timer, controller, cursor=null, delay=3500, paused=false, warning='', rotation=0;
  function save(){
    if(!root)return;
    try{
      storage.setItem(key,JSON.stringify({root,focus,receipts:Array.from(rows.values(),r=>[r.id,r.client])}));
    }catch{/* Private browsing may disable session storage. */}
  }
  function render(){
    panel.hidden=rows.size===(focus?1:0)&&!warning;
    const content=panel.querySelector('[data-rows]');
    panel.querySelector('[data-note]').textContent=warning;
    content.replaceChildren();
    for(const row of rows.values()){
      const item=page.createElement('div'), link=page.createElement('a');
      const t=row.task||{}, progress=t.progress||{}, status=progress.state||t.process_status;
      const stage=t.stage_index??t.runtime_snapshot?.stage_index;
      const href=row.historical
        ?'/task/history/?'+new URLSearchParams({task:row.id,client:row.client})
        :linkFor({task_id:row.id,client_id:row.client});
      if(focus&&row.id===focus[0]&&row.client===focus[1]){
        onFocus(row,labels[status]||status||'Submitted',href);
      }
      link.href=href;
      link.textContent=row.id+' · '+row.client;
      const summary=[t.workflow,t.agent_mode,labels[status]||status||'Submitted',
        t.queue_position?'Queue #'+t.queue_position:'',
        Number.isInteger(stage)&&stage>=0?'Stage '+stage:'',
        progress.reason,row.historical?'Earlier execution':'',row.time].filter(Boolean);
      item.className='status '+(status==='accepted'?'success':/failed|unavailable/.test(status)?'failure':'');
      item.append(link,' · '+summary.join(' · '));
      if(row.historical){
        const current=page.createElement('a');
        current.href='/task/?task_id='+encodeURIComponent(row.id);
        current.textContent='Current task';
        item.append(' · ',current);
      }
      content.append(item);
    }
  }
  function apply(row,task){
    if(task.task_id!==row.id||task.client_id!==row.client)throw Error('Execution changed. Inspect task history.');
    if(root&&task.management_root&&root!==task.management_root)throw Error('Management root changed. Open Tasks.');
    row.task=task;
    row.time=new Date().toLocaleTimeString();
    row.done=task.progress?.terminal===true;
  }
  function stop(){
    unschedule(timer);
    controller?.abort();
    controller=null;
  }
  function start(after=0){
    unschedule(timer);
    if(!controller&&!paused&&!page.hidden&&[...rows.values()].some(row=>!row.done)){
      timer=schedule(refresh,after);
    }
  }
  async function refresh(){
    if(controller||page.hidden||paused)return;
    const active=controller=new AbortController();
    const read=async path=>{
      const data=await get(path,{signal:active.signal,cache:'no-store'});
      if(active.signal.aborted)throw Error('Cancelled');
      return data;
    };
    async function check(row){
      const path='/api/task/'+encodeURIComponent(row.id);
      try{
        let task;
        if(!row.historical){
          const summary=focus&&row.id===focus[0]&&row.client===focus[1]?'&include_launch=true':'';
          task=(await read(path+'?include_logs=false'+summary)).task;
        }
        if(!task||task.client_id!==row.client){
          row.historical=true;
          task=(await read(path+'/execution/'+encodeURIComponent(row.client))).task;
        }
        apply(row,task);
        row.checked=true;
      }catch(error){
        if(error.status!==404||active.signal.aborted)throw error;
        row.task={progress:{state:'unavailable'}};
        row.done=true;
      }
    }
    try{
      const pending=[...rows.values()].filter(r=>!r.done);
      if(pending.length===1)await check(pending[0]);
      else if(pending.length){
        if(cursor===null)cursor=(await read('/api/tasks?limit=1')).watermark;
        const candidates=pending.filter(r=>!r.checked||r.historical||r.task?.process_status==='waiting');
        const sorted=candidates.slice(rotation).concat(candidates.slice(0,rotation));
        for(const row of sorted.slice(0,8))await check(row);
        rotation=candidates.length?(rotation+8)%candidates.length:0;
        for(let pageNo=0;pageNo<4;pageNo++){
          const feed=await read('/api/task-changes?after='+encodeURIComponent(cursor));
          for(const change of feed.changes){
            for(const row of pending){
              if(row.id!==change.task_id||row.done||row.historical)continue;
              if(change.deleted||change.task?.client_id!==row.client)await check(row);
              else apply(row,change.task);
            }
          }
          cursor=feed.cursor;
          if(!feed.has_more)break;
        }
      }
      delay=3500;warning='';
    }catch(error){
      if(active.signal.aborted)return;
      if([401,403].includes(error.status)){
        paused=true;
        warning='Sign in again, then refresh to continue tracking.';
      }else{
        warning='Cannot refresh. Showing last confirmed progress. '+error.message;
        delay=Math.min(delay*2,30000);
      }
    }finally{
      if(controller===active){
        controller=null;
        render();
        start(delay);
      }
    }
  }
  function track(task,batch=false,showDetails=false){
    if(!task?.task_id||!task.client_id)throw Error('Missing execution identity. Inspect Tasks.');
    if(!root&&task.management_root)restore(task.management_root);
    const row={id:task.task_id,client:task.client_id,batch};
    apply(row,task);
    if(showDetails)focus=[row.id,row.client];
    rows.set(row.id+'/'+row.client,row);
    save();render();start();
  }
  function restore(workspace){
    if(root===workspace&&root)return;
    if(root&&root!==workspace){stop();rows.clear();focus=undefined;cursor=null;}
    root=workspace;
    if(!root){warning='Refresh recovery unavailable. Open Tasks to inspect earlier submissions.';render();return;}
    let saved;
    try{saved=JSON.parse(storage.getItem(key));}catch{return;}
    if(saved?.root!==root||!Array.isArray(saved.receipts)){render();return;}
    for(const pair of saved.receipts){
      if(!Array.isArray(pair)||pair.length!==2||!pair.every(value=>typeof value==='string'&&value))continue;
      const [id,client]=pair;
      if(onFocus&&saved.focus?.[0]===id&&saved.focus?.[1]===client)focus=pair;
      if(!rows.has(id+'/'+client))rows.set(id+'/'+client,{id,client});
    }
    render();start();
  }
  function clear(batchOnly=false){
    stop();
    for(const [key,row] of rows){
      if(focus&&row.id===focus[0]&&row.client===focus[1])continue;
      if(!batchOnly||row.batch)rows.delete(key);
    }
    cursor=null;warning='';paused=false;
    save();render();start();
  }
  page.addEventListener('visibilitychange',()=>page.hidden?stop():start());
  page.defaultView?.addEventListener('pagehide',stop);
  page.defaultView?.addEventListener('pageshow',()=>start());
  function unfocus(){
    focus=undefined;
    save();render();
  }
  return {track,restore,clear,refresh,stop,unfocus};
}
