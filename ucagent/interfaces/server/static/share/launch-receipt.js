/** Read-only presentation of a confirmed execution. Never persist form values. */
'use strict';

function submissionView(fields){
  return {
    workflow:fields.workflow, agent_mode:fields.agent_mode, launch_mode:fields.launch_mode,
    backend:fields.backend, output:fields.output, task_name:fields.task_name, dut_name:fields.dut_name,
    ...state.effective, command:byId('launch-preview').textContent,
    root:state.selectedRoot.name, path:fields.source_path, config:byId('config').value,
    envCount:state.environments.length, files:[...state.selectedFiles.values()].map(file=>({...file})),
    tags:selectedWorkflow()?.source_categories||{}, submitted:Date.now()/1000
  };
}

function summaryRow(label,value){
  return `<div class="summaryrow"><span>${esc(label)}</span><b>${esc(value??'—')}</b></div>`;
}

function submittedInputs(view,mode){
  const field=(label,value)=>`<div class="field"><div class="fieldline">${label}</div><div class="ctrl" title="${esc(value)}">${esc(value||'—')}</div></div>`;
  const heading=(title,key)=>`<div class="title">${icon(key)}<h2>${title}</h2></div>`;
  const files=view.files||[];
  const tags=view.tags||{};
  const rows=files.map(file=>`<div class="file">
    <span class="tick">${icon('check')}</span><div class="row">${fileName(file,file.path)}</div>
    <span class="role">${esc(tags[file.category]||file.category)}</span>
    <span class="size meta">${file.size==null?'—':humanSize(file.size)}</span></div>`);
  const count=view.envCount;
  return `<section class="box pad">${heading('Workflow','workflow')}
    <div class="pair">${field('Application / Workflow',view.workflow)}${field('Run mode',mode)}</div></section>
    ${files.length?`<section class="box pad">
      <div class="between">${heading('Source files','folder')}<span class="pill dim">${files.length} file${files.length===1?'':'s'}</span></div>
      <div class="crumb">${icon('folder')}${breadcrumb(view.root,view.path)}</div>
      <div class="files"><div class="file head"><span></span><span>File name</span><span>File role</span><span class="size">Size</span></div>${rows.join('')}</div>
      <div class="leftstatus">${[...new Set(files.map(file=>file.category))].map(key=>`<span class="check">${icon('ok')}${esc(tags[key]||key)}</span>`).join('')}</div>
    </section>`:''}
    <section class="box pad">${heading('Configuration','settings')}<div class="pair">
      ${field('Config Path',view.config)}${field('Environment variables',count==null?'':count+(count===1?' variable':' variables'))}
    </div></section>`;
}

/** The tracker has already matched the management root, task and execution. */
function renderReceipt(row,status,link){
  const task=row.task||{};
  const args=task.cli_args_structured||{};
  const view=state.receipt={...state.receipt,task_id:row.id,client_id:row.client};
  if(task.launch_summary&&!view.files){
    Object.assign(view,task.launch_summary);
    const source=task.source_workspace||'';
    const root=state.roots.find(item=>source===item.path||source.startsWith(item.path+'/'));
    view.root=root?.name||source.split('/').at(-1);
    view.path=root?source.slice(root.path.length+1):'';
  }
  view.workflow=task.workflow||args.workflow||view.workflow;
  view.agent_mode=task.agent_mode||view.agent_mode;
  view.config=view.config||args.config;
  view.tags??=state.workflows.find(item=>item.workflow===view.workflow)?.source_categories;
  const mode=view.agent_mode?launchSettingLabel(view.agent_mode):'—';
  byId('launch-draft').hidden=true;
  byId('task-details').hidden=false;
  byId('batch-mode').disabled=true;
  byId('open-task').href=link;
  byId('submitted-inputs').innerHTML=submittedInputs(view,mode);
  byId('submitted-name').textContent=task.task_name||view.task_name||task.dut_name||view.dut_name||row.id;
  byId('submitted-id').textContent=row.id;
  byId('task-status').innerHTML=`<i class="dot"></i>${esc(status)}`;
  byId('task-status').className='pill '+(/failed|unavailable|cancelled/i.test(status)?'failure':'ok');
  byId('task-trace').innerHTML=summaryRow('Workflow',view.workflow)+summaryRow('Run mode',mode)+
    summaryRow('Backend',view.backend||args.backend)+summaryRow('Launch mode',task.launch_mode||view.launch_mode||args.launch_mode)+
    summaryRow('Output directory',view.output||args.output);
  const created=task.created_at||view.submitted;
  const reason=task.progress?.reason||task.error;
  byId('task-timing').innerHTML=(task.queue_position?summaryRow('Queue position','#'+task.queue_position):'')+
    (created?summaryRow('Submitted',new Date(created*1000).toLocaleString()):'')+
    (reason?summaryRow('Details',reason):'');
  const command=view.command||task.resolved_command?.join(' ');
  byId('command-details').hidden=!command;
  byId('submitted-command').textContent=command||'';
  byId('task-receipt').textContent=JSON.stringify({
    task_id:row.id,client_id:row.client,workflow:view.workflow,agent_mode:view.agent_mode,
    process_status:task.process_status,progress:task.progress,created_at:created
  },null,2);
}

function createAnotherTask(){
  if(!state.receipt||state.submitting)return;
  progress.unfocus();
  state.receipt=null;
  byId('task-details').hidden=true;
  byId('launch-draft').hidden=false;
  byId('batch-mode').disabled=false;
  byId('launch-response').textContent='';
  setResult('');
  if(state.uploadId){
    state.roots=state.roots.filter(root=>root.id!==state.selectedRoot.id);
    fillSourceRoots(state.roots[0]?.id);
    byId('source-root').onchange();
  }
  byId('task-name').value='';
  if(!state.currentRoot&&byId('source-root').value)navigate('');
  updatePreview();
}
