/** Review an existing task independently of all new-task and batch settings. */
'use strict';
(() => {
  const list=byId('existing-list'), id=byId('existing-id'), review=byId('existing-review');
  const submit=byId('existing-submit'), result=byId('existing-result'), details=byId('existing-details');
  const stage=byId('resume-stage'), instruction=byId('resume-instruction');
  const backend=byId('resume-backend'), config=byId('resume-config');
  const previous=byId('existing-previous'), next=byId('existing-next');
  const initial=new URLSearchParams(location.search);
  let selection=null, revision=0, pageRevision=0, started=false, busy=false;
  let existingQuery='action=existing';

  function updateTarget(query){
    existingQuery=query.toString();
    if(!byId('existing-task').hidden&&location.search!=='?'+existingQuery){
      history.replaceState(null,'','?'+existingQuery);
    }
  }

  function message(text,kind=''){
    result.className='status '+kind;
    result.textContent=text;
  }

  function switchMode(existing){
    for(const name of ['new','existing']){
      const active=existing===(name==='existing');
      byId(name+'-tab').setAttribute('aria-pressed',String(active));
      byId(name+'-tab').classList.toggle('primary',active);
      byId(name+'-task').hidden=!active;
    }
    history.replaceState(null,'',existing?'?'+existingQuery:location.pathname);
    if(!existing&&!started){
      started=true;
      loadDefinitions().catch(error=>setResult(error.message,'failure'));
    }
    if(existing&&!pageRevision)loadPage();
  }

  /** List a bounded page. Changing pages never replaces the reviewed execution. */
  async function loadPage(cursor={}){
    const version=++pageRevision;
    const pageInfo=byId('existing-page');
    previous.disabled=next.disabled=list.disabled=true;
    pageInfo.textContent='Loading tasks…';
    try{
      const page=await api('/api/tasks?'+new URLSearchParams({limit:50,...cursor}));
      if(version!==pageRevision)return;
      progress.restore(page.management_root);
      list.replaceChildren(new Option('Select a task…',''));
      for(const task of page.tasks){
        const label=[task.task_id,task.dut_name,task.workflow,task.task_outcome||task.process_status].filter(Boolean);
        const option=new Option(label.join(' · '),task.task_id);
        option.dataset.client=task.client_id;
        list.append(option);
      }
      list.value=[...list.options].some(option=>option.value===id.value)?id.value:'';
      previous.disabled=!page.has_previous;
      next.disabled=!page.has_more;
      previous.onclick=()=>loadPage({before:page.first});
      next.onclick=()=>loadPage({after:page.cursor});
      pageInfo.textContent=page.tasks.length?'Only finished tasks can be resumed.':'No tasks on this page.';
    }catch(error){
      pageInfo.textContent=error.message+' Enter a task ID to review it directly.';
    }finally{
      if(version===pageRevision)list.disabled=busy;
    }
  }

  function reset(){
    revision++;
    updateTarget('action=existing');
    selection=null;
    details.hidden=true;
    submit.disabled=true;
    submit.textContent='Resume Task';
    for(const field of [stage,instruction,backend,config])field.value='';
    message('Select a task or enter a task ID.');
  }

  function showSummary(data){
    const {task,workspace,ucagent_info:info}=data;
    const summary=byId('existing-summary');
    summary.replaceChildren();
    const progress=info.all_completed?'Completed':info.stage_index!=null?'Stage '+info.stage_index:
      info.load_error||'No saved stage';
    for(const [label,value] of Object.entries({
      'Task ID':data.task_id, 'Last execution':task?.client_id||'No recorded execution',
      'Workspace':workspace.workspace_dir, 'DUT':task?.dut_name||info.dut_name,
      'Workflow':task?.workflow||info.workflow_ref, 'Run mode':workspace.agent_role==='super'?'Multi · Super':'Single',
      'Status':task?.task_outcome||task?.process_status||(data.can_relaunch?'Prepared':workspace.launch_status),
      'Progress':progress
    })){
      const term=document.createElement('dt'), item=document.createElement('dd');
      term.textContent=label;
      item.textContent=value||'Unavailable';
      summary.append(term,item);
    }
  }

  /** A link pins the execution the operator actually saw. Only an explicit review can replace it. */
  async function inspect(params){
    reset();
    const version=revision;
    const taskId=params.get('task_id'), expected=params.get('expected_client_id');
    const directory=params.get('sub_workspace'), action=params.get('action'), suggested=params.get('force_stage_index');
    id.value=taskId||'';
    list.value=[...list.options].some(option=>option.value===taskId)?taskId:'';
    if(!/^task-[1-9][0-9]*$/.test(taskId)||!['existing','resume','retry_preparation'].includes(action)||
        (expected&&/[\\/]/.test(expected))||(suggested!==null&&!/^(0|[1-9][0-9]*)$/.test(suggested))||
        (directory&&(/[\\/]/.test(directory)||!directory.startsWith(taskId+'@')||expected))||
        (!expected&&!directory&&action!=='existing')){
      message('Select a valid task and review its current execution.','failure');
      return;
    }
    const query=new URLSearchParams({action,task_id:taskId});
    if(directory)query.set('sub_workspace',directory);
    if(expected)query.set('expected_client_id',expected);
    if(suggested!==null)query.set('force_stage_index',suggested);
    updateTarget(query);
    message('Checking saved progress…');
    try{
      const selectors=directory?{sub_workspace:directory}:{task_id:taskId};
      const {data}=await api('/api/relaunch/status?'+new URLSearchParams(selectors));
      if(version!==revision)return;
      const task=data.task, retry=data.can_retry_preparation;
      if(data.task_id!==taskId||(expected&&expected!==task?.client_id)||(directory&&task)||
          (task&&!task.client_id)){
        throw Error('Execution changed. Review current task before continuing.');
      }
      showSummary(data);
      details.hidden=false;
      const note=byId('existing-note');
      const options=byId('existing-options');
      options.hidden=true;
      note.textContent='';
      if(!data.can_relaunch&&!retry)throw Error(data.message||'Task unavailable.');
      if(!task&&!directory)throw Error('Open the prepared Single from Saved Workspaces to confirm its directory.');
      if(action!=='existing'&&retry!==(action==='retry_preparation')){
        throw Error('The available action changed. Review current task before continuing.');
      }
      const superTask=data.workspace.agent_role==='super';
      const canReopen=!retry&&(!superTask||task?.evidence_status==='accepted');
      options.hidden=retry;
      for(const field of [backend,config])field.closest('label').hidden=superTask;
      instruction.closest('label').hidden=!superTask;
      stage.closest('label').hidden=!canReopen;
      const stages=task?.stages||task?.display_snapshot?.mission?.stages||task?.runtime_snapshot?.stages||[];
      byId('resume-stages').replaceChildren(...stages.map((row,index)=>
        new Option(row?.title||row?.name||'Stage '+index,String(row?.index??index))));
      if(stages.length)stage.max=String(stages.length-1);
      else stage.removeAttribute('max');
      if(retry){
        note.textContent='The failed directory will be archived. Original inputs will be prepared again. '+
          'Execution will start after preparation.';
      }else{
        note.textContent='Leave fields blank to keep saved settings and progress. '+
          (superTask&&!canReopen?'Reopening a Super stage requires accepted evidence.':
           'A stage index starts at 0 and resets that stage and all later stages.')+
          (!superTask&&data.ucagent_info.all_completed?' A completed Single will not redo work unless you reopen a stage.':'');
      }
      if(suggested!==null){
        if(!canReopen){
          throw Error('This stage cannot be reopened. Review current task to continue without a stage selection.');
        }
        stage.value=suggested;
      }
      const target=directory?selectors:{task_id:taskId,workspace_id:data.workspace_id,expected_client_id:task.client_id};
      selection={target,taskId,retry,superTask,canReopen};
      submit.textContent=retry?'Retry preparation':'Resume Task';
      submit.disabled=false;
      message('Review the task and confirm to request a new execution.');
      query.set('action',retry?'retry_preparation':'resume');
      if(task)query.set('expected_client_id',task.client_id);
      updateTarget(query);
    }catch(error){
      if(version===revision)message(error.message,'failure');
    }
  }

  /** Never merge launch defaults, hidden inputs or query parameters into this request. */
  function requestFields(current){
    const body={...current.target};
    if(current.retry)return {...body,retry_preparation:true};
    if(current.superTask){
      if(instruction.value.trim())body.instruction=instruction.value.trim();
    }else{
      if(backend.value.trim())body.backend=backend.value.trim();
      if(config.value.trim())body.config=config.value.trim();
    }
    if(current.canReopen){
      if(!stage.checkValidity())throw Error('Enter an available, non-negative integer stage index.');
      if(stage.value!==''){
        if(current.superTask&&!body.instruction)throw Error('Enter an instruction to reopen Super stages.');
        body.force_stage_index=stage.valueAsNumber;
      }
    }
    return body;
  }

  function setBusy(value){
    busy=value;
    for(const field of [list,id,review,backend,config,stage,instruction])field.disabled=value;
    submit.disabled=busy||!selection;
  }

  submit.onclick=async()=>{
    const current=selection;
    if(!current||busy)return;
    try{
      const body=requestFields(current);
      if(body.force_stage_index!==undefined&&!confirm('Reopen '+current.taskId+' from stage '+body.force_stage_index+
          '? This resets that stage and all later stages.'))return;
      if(current.retry&&!confirm('Archive the failed directory and retry preparation for '+current.taskId+'?'))return;
      const pending=pendingSubmission(body,current);
      setBusy(true);
      message('Submitting…');
      const response=await api('/api/relaunch',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...body,submission_key:pending.key})});
      if(selection!==current)return;
      const task=response.task;
      if(task?.task_id!==current.taskId||!task.client_id||task.client_id===body.expected_client_id){
        throw Error('Missing execution receipt.');
      }
      if(task.submission_key!==pending.key){
        selection=null;
        message('The task has a different submission. Review current task and its history.','failure');
        return;
      }
      selection=null;
      progress.track(task);
      const failed=response.status==='failed';
      message([task.task_id,task.client_id,task.process_status,failed&&task.error].filter(Boolean).join(' · '),
        failed?'failure':'success');
      const link=document.createElement('a');
      link.href=taskReceiptPath(task);
      link.textContent='Open task';
      result.append(' · ',link);
    }catch(error){
      if(current!==selection)return;
      if(error.status===409){
        selection=null;
        message(error.message+' Review current task before continuing.','failure');
      }else if(error.status>=400&&error.status<500){
        delete current.pendingLaunch;
        message(error.message,'failure');
      }else{
        message(error.message+(current.pendingLaunch?' No receipt. Retry unchanged to check the same submission.':''),'failure');
      }
    }finally{setBusy(false);}
  };

  list.onchange=()=>{
    const option=list.selectedOptions[0];
    if(!option?.value){id.value='';reset();return;}
    inspect(new URLSearchParams({action:'existing',task_id:option.value,expected_client_id:option.dataset.client}));
  };
  id.oninput=()=>{list.value='';reset();};
  review.onclick=()=>inspect(new URLSearchParams({action:'existing',task_id:id.value.trim()}));
  byId('new-tab').onclick=()=>switchMode(false);
  byId('existing-tab').onclick=()=>switchMode(true);
  const existing=['action','task_id','sub_workspace','expected_client_id'].some(key=>initial.has(key));
  switchMode(existing);
  if(existing&&(initial.get('action')!=='existing'||initial.has('task_id')))inspect(initial);
})();
