/** Configure DUT sources and submit new Single or Multi tasks to Master. */

'use strict';
const byId = id => document.getElementById(id);
const state = {path:'', search:'', selectedPath:null, selectedRoot:null, roots:[], workflows:[], environments:[], envMax:3, envExpanded:false, previewTimer:null, previewVersion:0, previewFields:null, backendScope:null, yamlDefaults:new Map(), addingBatch:false, browseVersion:0, submitting:false, workspaceBaseDefault:'', manualWorkspaceBase:false, singleLaunchMode:null, selectedFiles:new Map(),batchItems:[],uploadId:''};

/** Call the authenticated Master API and surface request errors. */
async function api(path, options={}) {
  const response=await fetch(path,options);
  if(response.status===401||response.status===403){
    const error=new Error('Access denied. Check your login and permissions.');
    error.status=response.status;
    throw error;
  }
  const data=await response.json();
  if(!response.ok){
    const error=new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data));
    error.status=response.status;
    throw error;
  }
  return data;
}

/** Show a launch receipt or an actionable error. */
function setResult(message, kind='') {
  const result=byId('result'); result.textContent=message; result.className=`status ${kind}`;
}

/** Populate server-provided choices while retaining the configured default. */
function fillSelect(select, items, current, label=item=>item.value) {
  select.replaceChildren();
  for(const item of items){const option=document.createElement('option');option.value=item.value;option.textContent=label(item);select.append(option);}
  if(current && [...select.options].some(option=>option.value===current)) select.value=current;
}

/** Disambiguate roots with the same directory name without changing their IDs. */
function fillSourceRoots(current){
  const options=state.roots.map(root=>({value:root.id,
    label:state.roots.some(other=>other.id!==root.id&&other.name===root.name)?root.path:root.name}));
  fillSelect(byId('source-root'),options,current,item=>item.label);
}

/** Load workflow, execution and environment choices before enabling the form. */
async function loadDefinitions(){
  const [config, definitions, roots, env]=await Promise.all([
    api('/api/launch/config'), api('/api/launch/workflows'), api('/api/launch/file-roots'), api('/api/launch/env-preview')
  ]);
  progress.restore(config.management_root);
  state.workflows=definitions.workflows;
  state.environments=env.items.map(item=>({...item, value:item.masked?'':item.mode==='reference'?item.raw_value:item.value, edited:false}));
  state.roots=roots.roots;
  state.workspaceBaseDefault=config.default_args.workspace_base;
  for(const key of ['output','master']) byId(key).value=config.default_args[key]||'';
  // An untouched default belongs to the management root, not the selected DUT directory.
  byId('config').placeholder=config.default_args.config||'Default';
  fillSelect(byId('workflow'),[{value:''},...state.workflows.map(item=>({value:item.workflow}))], definitions.default_workflow, item=>item.value||'Select application / workflow');
  for(const option of byId('workflow').options){
    const reason=state.workflows.find(item=>item.workflow===option.value)?.unavailable;
    if(reason){option.disabled=true;option.textContent+=' · '+reason;}
  }
  fillSelect(byId('backend'),[{value:''},...config.backend_options],config.default_args.backend,
    item=>item.value||'Use configured backend');
  fillSelect(byId('launch-mode'),config.launch_modes,config.default_launch_mode,
    item=>`${item.value}${item.enabled?'':' · unavailable'}`);
  for(const item of config.launch_modes){
    const option=[...byId('launch-mode').options].find(candidate=>candidate.value===item.value);
    option.disabled=!item.enabled;
    option.dataset.enabled=String(item.enabled);
    option.dataset.reason=item.reason;
  }
  const profiles=definitions.profiles;
  fillSelect(byId('launch-profile'),profiles.map(value=>({value})),profiles.includes('standard')?'standard':profiles[0]);
  fillSourceRoots(roots.roots[0]?.id);
  if(selectedAgentMode()==='single'&&!byId('config').value.trim())state.backendScope=backendScope();
  renderEnvironmentTable();
  renderDynamicLaunchSettings(config.default_args,config.task_options);
  updateInputs();
  if(byId('source-root').value) await browse('');
  updateMode();
  updatePreview();
}

/** List source files and subdirectories within the selected configured root. */
async function browse(path=state.path,search=state.search){
  const rootId=byId('source-root').value;
  if(!rootId)return;
  const version=++state.browseVersion;
  state.search=search;
  const data=await api(`/api/launch/files?root_id=${encodeURIComponent(rootId)}&path=${encodeURIComponent(path)}&q=${encodeURIComponent(search)}`);
  if(version!==state.browseVersion||rootId!==byId('source-root').value)return;
  state.path=data.path;
  state.currentRoot=data.root;
  state.filesByPath=new Map(data.files.map(file=>[file.path,file]));
  byId('browse-path').textContent=`${data.root.name}${data.path?`/${data.path}`:''}`;
  const dirs=byId('browse-dirs');
  dirs.replaceChildren();
  for(const dir of data.dirs){
    const button=document.createElement('button');button.type='button';button.textContent=`📁 ${dir.name}`;
    button.onclick=()=>browse(dir.path).catch(error=>setResult(error.message,'failure'));
    dirs.append(button);
  }
  if(!data.dirs.length){const empty=document.createElement('span');empty.className='muted small';empty.textContent='No subdirectories';dirs.append(empty);}
  const files=byId('browse-files');
  files.replaceChildren();
  const insideDut=state.selectedPath!==null&&state.selectedRoot?.id===data.root.id
    &&(state.selectedPath===''||data.path===state.selectedPath||data.path.startsWith(state.selectedPath+'/'));
  const canSelect=insideDut||(state.selectedPath===null&&(data.path!==''||data.root.name!=='examples'));
  byId('select-all-files').disabled=!canSelect||!data.files.length;
  byId('clear-files').disabled=!state.selectedFiles.size;
  for(const file of data.files){
    if(file.is_dir)continue;
    const row=document.createElement('label');row.className='file-choice';
    const checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.dataset.filePath=file.path;checkbox.dataset.yaml=/\.ya?ml$/i.test(file.name)?'true':'false';
    checkbox.disabled=!canSelect;checkbox.checked=insideDut&&state.selectedFiles.has(dutRelativePath(file.path));
    if(checkbox.checked)state.selectedFiles.get(dutRelativePath(file.path)).size=file.size;
    const name=document.createElement('span');name.textContent=file.name;
    const size=document.createElement('span');size.className='muted small';size.textContent=humanSize(file.size);
    row.append(checkbox,name,size);files.append(row);
  }
  if(!data.files.length){const empty=document.createElement('span');empty.className='muted small';empty.textContent='No files in this directory';files.append(empty);}
  fillSelect(byId('config-options'),data.files.filter(file=>/\.ya?ml$/i.test(file.name)).map(file=>({value:`${data.root.path}/${file.path}`})),'');
  byId('browse-up').disabled=!data.path;
  byId('select-directory').disabled=!data.path && data.root.name==='examples';
  byId('browser-status').textContent=insideDut?`${state.selectedFiles.size} file(s) selected`:'Open the DUT directory to select files';
  renderSelectedFiles();
  updatePreview();
}

/** Show the selected DUT directory and keep launch readiness current. */
function humanSize(bytes){
  if(bytes<1024)return `${bytes} B`;
  if(bytes<1024*1024)return `${(bytes/1024).toFixed(1)} KB`;
  return `${(bytes/1024/1024).toFixed(1)} MB`;
}
/** Use the same declaration for automatic labels, the selector and the readiness check. */
function selectedWorkflow(){
  return state.workflows.find(item=>item.workflow===byId('workflow').value);
}

function automaticFileCategory(name){
  const workflow=selectedWorkflow();
  const used=new Set([...state.selectedFiles.values()].map(item=>item.category));
  for(const [role,suffixes] of Object.entries(workflow?.source_suffixes||{})){
    if(used.has(role)&&workflow.required_source_categories.includes(role))continue;
    if(suffixes.some(suffix=>name.endsWith(suffix)))return role;
  }
  return /\.ya?ml$/i.test(name)&&!used.has('config')?'config':'misc';
}
function dutRelativePath(rootRelative){
  const prefix=state.selectedPath?state.selectedPath+'/':'';
  if(!rootRelative.startsWith(prefix))return '';
  return rootRelative.slice(prefix.length);
}
function renderSelectedFiles(){
  const table=byId('selected-files-table');
  const tags=selectedWorkflow()?.source_categories||{};
  if(!state.selectedFiles.size){table.innerHTML='<tr><td colspan="7" class="muted">Select files from the DUT directory above.</td></tr>';updatePreview();return;}
  table.innerHTML=[...state.selectedFiles.values()].map(file=>`<tr>
    <td><input type="checkbox" data-selected-file="${esc(file.path)}" checked aria-label="Select ${esc(file.path)}"></td>
    <td>${esc(file.path)}</td><td>${esc(file.name.split('.').pop().toUpperCase())}</td>
    <td><select data-file-category="${esc(file.path)}">${Object.hasOwn(tags,file.category)?'':`<option disabled selected>Unsupported role: ${esc(file.category)}</option>`}${Object.entries(tags).map(([value,label])=>`<option value="${esc(value)}" ${file.category===value?'selected':''}>${esc(label)}</option>`).join('')}</select></td>
    <td>${state.uploadId?'Upload':'Server'}</td><td>${file.size==null?'—':humanSize(file.size)}</td><td><button type="button" class="danger" data-remove-file="${esc(file.path)}">Remove</button></td>
  </tr>`).join('');
  updatePreview();
}
function updateSelectedDut(){
  byId('selected-directory').textContent=state.selectedPath===null
    ?'Choose a DUT directory under examples or an added path.'
    :`${state.selectedRoot.path}${state.selectedPath?`/${state.selectedPath}`:''}`;
  if(state.selectedPath===null)byId('dut-name').value='';else if(!state.selectedRoot?.path.includes('/manual_launch_uploads/')||byId('dut-name').value==='')byId('dut-name').value=state.selectedPath.split('/').filter(Boolean).at(-1)||state.selectedRoot.name;
  updateReadiness();updatePreview();
}
function missingRequirements(){
  const missing=[];
  if(byId('batch-mode').checked){
    if(!state.batchItems.some(item=>!item.receipt))missing.push('add YAML files to the Batch queue');
  }else{
    if(state.selectedPath===null)missing.push('select a DUT directory');
    if(!state.selectedFiles.size)missing.push('select DUT files');
    const workflow=selectedWorkflow();
    if(workflow?.source_categories&&[...state.selectedFiles.values()].some(file=>!Object.hasOwn(workflow.source_categories,file.category)))
      missing.push('correct unsupported file roles');
    for(const category of workflow?.required_source_categories||[]){
      if([...state.selectedFiles.values()].filter(file=>file.category===category).length!==1)
        missing.push(`tag exactly one selected file as ${workflow.source_categories[category]}`);
    }
    if(!byId('dut-name').value.trim())missing.push('enter the DUT module name');
  }
  const batch=byId('batch-mode').checked;
  if(!byId('workflow').value&&(!batch||state.batchItems.some(item=>!item.fields?.workflow)))
    missing.push('select an application / workflow');
  const mode=[...byId('launch-mode').options].find(option=>option.value===byId('launch-mode').value);
  if(!batch&&mode?.disabled)missing.push(`${mode.value} unavailable (${mode.dataset.reason})`);
  if(!batch&&selectedAgentMode()==='multi'&&!byId('launch-profile').value)missing.push('select a Multi launch profile');
  const env=state.environments.filter(item=>
    !item.key.trim() ||
    (item.mode==='required' && (item.edited ? !item.value.trim() : item.present!=='yes')) ||
    (!item.mode && item.source==='custom' && !item.value.trim()));
  if(env.length)missing.push(`configure environment variables: ${env.map(item=>item.key||'unnamed variable').join(', ')}`);
  return missing;
}
function updateReadiness(errors=[]){
  const missing=[...missingRequirements(),...errors];
  const gate=byId('file-gate-status');
  const message=`Missing: ${missing.join('; ')}`;
  gate.textContent=missing.length?message:'Required DUT files and launch settings are configured.';
  gate.classList.toggle('ready',!missing.length);
  const readiness=byId('launch-readiness');
  readiness.textContent=missing.length?message:'Ready to launch. Review the command preview.';
  readiness.classList.toggle('ready',!missing.length);
  return missing;
}

/** Add an explicitly selected source root to the DUT browser. */
async function addSourcePath(){
  const path=byId('new-source-path').value.trim();
  if(!path)throw new Error('Enter a DUT source path');
  const data=await api('/api/launch/file-roots',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path})});
  const roots=[...data.roots,...state.roots.filter(root=>root.id.startsWith('upload-'))];
  state.uploadId='';state.roots=roots;
  fillSourceRoots(data.root.id);
  byId('new-source-path').value='';
  await byId('source-root').onchange();
}

/** Restrict Multi to the supported process executor. */
function selectedAgentMode(){
  return document.querySelector('[name="agent-mode"]:checked').value;
}
function updateMode(){
  for(const key of ['interaction_mode','force_todo','use_todo_tools']){
    const input=document.querySelector('[data-launch-key="'+key+'"]');
    if(input){input.disabled=selectedAgentMode()!=='single';input.closest('label').hidden=input.disabled;}
  }
  const multi=selectedAgentMode()==='multi';
  byId('launch-profile').disabled=!multi;
  byId('master').disabled=multi;
  byId('launch-profile').closest('label').hidden=!multi;
  const mode=byId('launch-mode');
  for(const option of mode.options){
    option.disabled=option.dataset.enabled==='false'||(multi&&option.value!=='process');
  }
  if(multi){
    state.singleLaunchMode??=mode.value;
    mode.value='process';
  }else if(state.singleLaunchMode!==null){
    mode.value=state.singleLaunchMode;
    state.singleLaunchMode=null;
  }
  if(!state.manualWorkspaceBase){
    const configured=state.workspaceBaseDefault;
    byId('workspace-base').value=typeof configured==='object'&&configured!==null
      ?configured[byId('launch-mode').value]||configured['*']||'':configured||'';
  }
  const selected=[...byId('launch-mode').options].find(option=>option.value===byId('launch-mode').value);
  byId('launch-mode-status').textContent=multi&&!selected?.disabled
    ?'Multi tasks use the process executor.'
    :selected?.dataset.reason||`${selected?.textContent||'Execution mode'} selected`;
  updatePreview();
}

/** Parse and validate an advanced JSON object before submitting. */
function objectField(id){
  const value=JSON.parse(byId(id).value||'{}');
  if(!value||Array.isArray(value)||typeof value!=='object')throw new Error(`${id} must be a JSON object`);
  return value;
}

const FIXED_LAUNCH_KEYS=new Set(['launch_mode','backend','config','applications','agent_mode','output','workspace_base','master','use_zip_workspace']);
const ADDRESS_SERVICES=['web_console','web_terminal'];
/** Escape dynamic field labels and values for HTML markup. */
function esc(value){return String(value??'').replace(/[&<>"']/g, ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));}
/** Preserve booleans, arrays and unset numeric fields in the request. */
function collectLaunchSettings(){
  const result={};
  for(const input of document.querySelectorAll('[data-launch-key]')){
    if(input.disabled || !input.dataset.edited)continue;
    const kind=input.dataset.launchType;
    if(input.tagName==='SELECT' && input.value==='')continue;
    if(input.dataset.launchKey==='extra_skill_path' && !input.value.trim())continue;
    if(kind==='optional-boolean'){
      if(input.value==='')continue;
      const key=input.dataset.launchKey;
      result[key]=input.value==='true';
      if(result[key]&&ADDRESS_SERVICES.includes(key)){
        const address=byId('launch-address-'+key).value.trim();
        if(address)result[key]=address;
      }
    }else if(kind==='boolean')result[input.dataset.launchKey]=input.checked;
    else if(kind==='array'){
      const key=input.dataset.launchKey;
      const entries=input.value.split('\n').filter(value=>value.trim());
      if(key==='skip'||key==='unskip'){
        if(entries.some(value=>!/^[-+]?\d+$/.test(value.trim())))throw new Error(`${key} requires one stage index per line.`);
        result[key]=entries.map(Number);
      }else result[key]=entries;
    }
    else if(kind==='json')result[input.dataset.launchKey]=JSON.parse(input.value);
    else if(kind==='number'){
      if(!input.value.trim())continue;
      const value=Number(input.value);
      if(!Number.isSafeInteger(value))throw new Error('Expected an integer');
      result[input.dataset.launchKey]=value;
    }
    else result[input.dataset.launchKey]=input.value;
  }
  return result;
}

/** Describe artifact references required by the selected workflow. */
function updateInputs(){
  const workflow=selectedWorkflow(),inputs=workflow?.inputs||{};
  byId('workflow-purpose').textContent=workflow?.purpose||'';
  const required=(workflow?.required_source_categories||[]).map(key=>workflow.source_categories[key]);
  byId('source-help').textContent=[workflow?.launch_source_help,workflow?.resume_blocker,required.length?'Required tags: '+required.join(', '):''].filter(Boolean).join(' ');
  byId('input-help').textContent=Object.keys(inputs).length?'Reference an accepted execution for each input.':'';
  const schema=workflow?.preparation_schema,properties=Object.entries(schema?.properties||{});
  const simple=properties.every(([,field])=>['boolean','integer','number','string'].includes(field.type));
  byId('preparation').closest('label').hidden=simple;
  const controls=[];
  const options=simple?objectField('preparation'):{},refs=objectField('inputs');
  if(simple)for(const [key,field] of properties){
    const value=options[key]??'',choices=field.enum||(field.type==='boolean'?[true,false]:null);
    const attrs=`data-option="${esc(key)}" data-kind="${field.type}"`;
    const label=esc(field.title||key)+(schema.required?.includes(key)?' *':'');
    const hint=esc(field.description||'');
    const input=choices?`<select ${attrs}><option value="">Default</option>${choices.map(choice=>`<option value="${esc(choice)}" ${String(value)===String(choice)?'selected':''}>${esc(choice)}</option>`).join('')}</select>`
      :`<input ${attrs} type="${field.type==='string'?'text':'number'}" value="${esc(value)}" placeholder="${esc(field.default??'')}">`;
    controls.push(`<label>${label}${input}<span class="help">${hint}</span></label>`);
  }
  for(const [path,description] of Object.entries(inputs)){
    controls.push(`<div class="span2">${esc(path)} · ${esc(description)}</div>`);
    for(const key of ['task_id','client_id','path'])
      controls.push(`<label>${launchSettingLabel(key)}<input data-artifact="${esc(path)}" data-key="${key}" value="${esc(refs[path]?.[key])}"></label>`);
  }
  byId('workflow-fields').innerHTML=controls.join('');
  renderSelectedFiles();
}

/** Serialize only the active workflow's controls into the ordinary launch request. */
byId('workflow-fields').addEventListener('input',event=>{
  const field=event.target,{option,kind,artifact,key}=field.dataset;
  if(option){
    const opts=objectField('preparation');
    if(field.value==='')delete opts[option];
    else opts[option]=kind==='string'?field.value:kind==='boolean'?field.value==='true':Number(field.value);
    byId('preparation').value=JSON.stringify(opts);
  }else if(artifact){
    const refs=objectField('inputs');
    refs[artifact]={...refs[artifact],[key]:field.value.trim()};
    byId('inputs').value=JSON.stringify(refs);
  }
  updatePreview();
});

/** Present configuration keys as readable field labels. */
function launchSettingLabel(key) {
  return String(key||'').replace(/_/g,' ').replace(/\b\w/g,ch=>ch.toUpperCase());
}

/** Render supported fields independently of defaults. Only edits enter the request. */
function renderDynamicLaunchSettings(config,options) {
  const container=byId('dynamic-launch-settings');
  const normalizedConfig={};
  const initial={use_skill:null,extra_skill_path:"",force_todo:null,use_todo_tools:null,
    loop:null,exit_on_completion:null,log:null,enable_context_manage_tools:null,
    embed_tools:"",interaction_mode:"",loop_msg:"",extra_args:[],ref:[],skip:[],unskip:[],no_write:[],
    stream_output:null,human:null,tui:null,mcp_server:null,mcp_server_no_file_tools:null,
    web_console:null,web_terminal:null,mcp_server_host:"",mcp_server_port:"",seed:"",
    sys_tips:"",log_file:"",msg_file:"",gen_instruct_file:"",ex_tools:[],append_py_path:[],template_cfg_override:[]};
  for(const key of options)if(key in config||key in initial)normalizedConfig[key]=config[key]??initial[key];
  // A configured service address still needs an explicit Off choice.
  const services=ADDRESS_SERVICES.filter(key=>key in normalizedConfig);
  const addresses={};
  for(const key of services){
    if(typeof normalizedConfig[key]==='string'){
      addresses[key]=normalizedConfig[key];
      normalizedConfig[key]=true;
    }
  }
  const entries=Object.entries(normalizedConfig).filter(([key])=>!FIXED_LAUNCH_KEYS.has(key));
  const booleanEntries=entries.filter(([,value])=>typeof value==='boolean'||value===null);
  const otherEntries=entries.filter(([,value])=>typeof value!=='boolean'&&value!==null);
  const extraArgsEntry=otherEntries.find(([key])=>key==='extra_args');
  const fieldOrder=['mcp_server_port','extra_skill_path'];
  const normalEntries=otherEntries.filter(([key])=>key!=='extra_args').sort(([a],[b])=>(fieldOrder.includes(a)?fieldOrder.indexOf(a):fieldOrder.length)-(fieldOrder.includes(b)?fieldOrder.indexOf(b):fieldOrder.length));
  const parts=[];
  if(booleanEntries.length){
    parts.push(`<div><label>CLI Flags</label><div class="chips">${booleanEntries.map(([key,value])=>`
      <label class="pill">${esc(launchSettingLabel(key))}<select data-launch-key="${esc(key)}" data-launch-type="optional-boolean"><option value="">Inherit ${value===null?'(task)':value?'(on, Web)':'(off, Web)'}</option><option value="true">On</option><option value="false">Off</option></select></label>`).join('')}
    </div></div>`);
  }
  for(const key of services){
    parts.push(`<label id="address-field-${key}" hidden>${esc(launchSettingLabel(key))} address<input id="launch-address-${key}" placeholder="HOST:PORT" value="${esc(addresses[key]||'')}"></label>`);
  }
  if(normalEntries.length){
    parts.push(`<div class="grid">${normalEntries.map(([key,value])=>{
      if(key==='embed_tools'||key==='interaction_mode'){
        const modes=key==='embed_tools'?['auto','on','off']:['standard','enhanced','advanced'];
        return `<label>${esc(launchSettingLabel(key))}<select data-launch-key="${esc(key)}" data-launch-type="string"><option value="">Inherit</option>${modes.map(mode=>`<option>${mode}</option>`).join('')}</select></label>`;
      }
      if(Array.isArray(value))return `<label>${esc(launchSettingLabel(key))}<textarea data-launch-key="${esc(key)}" data-launch-type="array">${esc(value.join('\n'))}</textarea></label>`;
      if(value&&typeof value==='object')return `<label>${esc(launchSettingLabel(key))}<textarea data-launch-key="${esc(key)}" data-launch-type="json">${esc(JSON.stringify(value,null,2))}</textarea></label>`;
      const type=typeof value==='number'||['seed','mcp_server_port'].includes(key)?'number':'string';
      return `<label>${esc(launchSettingLabel(key))}<input data-launch-key="${esc(key)}" data-launch-type="${type}" ${type==='number'?'inputmode="decimal"':''} value="${esc(value??'')}"></label>`;
    }).join('')}</div>`);
  }
  if(extraArgsEntry){
    const [key,value]=extraArgsEntry;
    parts.push(`<label>${esc(launchSettingLabel(key))}<textarea rows="2" data-launch-key="${esc(key)}" data-launch-type="array">${esc(Array.isArray(value)?value.join('\n'):String(value??''))}</textarea></label>`);
  }
  container.innerHTML=parts.join('');
  for(const input of container.querySelectorAll('[data-launch-type="optional-boolean"]')){
    input.dataset.inherited=input.options[0].textContent;
  }
  container.addEventListener('input',event=>{
    const input=event.target;
    input.dataset.edited='1';
    const key=input.dataset.launchKey;
    if(services.includes(key))byId('address-field-'+key).hidden=input.value!=='true';
    updatePreview();
  });
}

/** Render the editable environment table with the same initial three-row view. */
function renderEnvironmentTable(){
  const rows=state.envExpanded?state.environments:state.environments.slice(0,state.envMax);
  byId('environment-table').innerHTML=rows.map((item,index)=>`<tr>
    <td><input data-env-index="${index}" data-env-field="key" aria-label="Environment key ${index+1}" value="${esc(item.key)}"></td>
    <td><input data-env-index="${index}" data-env-field="value" aria-label="Value ${esc(item.key)}" value="${esc(item.value)}" placeholder="${item.masked&&item.present==='yes'?'••••••••':''}"></td>
    <td>${esc(item.mode==='reference'?'ref':item.source||'custom')}</td>
    <td><button type="button" class="danger" data-env-remove="${index}">Delete</button></td>
  </tr>`).join('')||'<tr><td colspan="4" class="muted">No environment variables configured.</td></tr>';
  byId('env-max').textContent=state.envMax;
  byId('env-minus').disabled=state.envMax===1;
  byId('env-all').textContent=state.envExpanded?'Show Less':`Show All (${state.environments.length})`;
  byId('env-all').hidden=state.environments.length<=state.envMax;
}

/** Preserve inherited credentials and send only explicitly edited environment values. */
function collectEnvironmentOverrides(){
  return Object.fromEntries(state.environments.filter(item=>item.edited&&item.key.trim()).map(item=>[item.key.trim(),item.value]));
}

/** Add a visible row for a task-local environment override. */
function addEnvironmentOverride(){
  state.environments.push({key:'',value:'',source:'custom',edited:true,masked:false});
  state.envExpanded=true;renderEnvironmentTable();updatePreview();
}

/** A batch may replace workflow-specific settings while retaining the operator's model policy. */
function withModelPolicy(workflowSettings,enabled){
  if(enabled){
    if('runtime_options.agent_model_enabled' in workflowSettings||'agent_model_enabled' in (workflowSettings.runtime_options||{})){
      throw new Error('Set current Agent model in one place only.');
    }
    workflowSettings['runtime_options.agent_model_enabled']=enabled==='true';
  }
  return workflowSettings;
}

/** Snapshot settings shared by the preview, individual launch and Batch queue. */
function sharedLaunchFields(){
  const workflowSettings=withModelPolicy(objectField('workflow-settings'),byId('agent-model-enabled').value);
  return {agent_mode:selectedAgentMode(),workflow:byId('workflow').value,launch_profile:byId('launch-profile').value,
    backend:byId('backend').value,launch_mode:byId('launch-mode').value,config:byId('config').value.trim(),
    output:byId('output').value.trim(),workspace_base:byId('workspace-base').value.trim(),master:byId('master').disabled?'':byId('master').value.trim(),
    env:JSON.stringify(collectEnvironmentOverrides()),workflow_settings:JSON.stringify(workflowSettings),
    preparation:JSON.stringify(objectField('preparation')),inputs:JSON.stringify(objectField('inputs')),
    launch_options:JSON.stringify(collectLaunchSettings())};
}

/** Share the same selected source and file labels with the preview and the backend list. */
function sourceFields(){
  return {source_root:state.selectedRoot?.id||byId('source-root').value,source_path:state.selectedPath,
    source_files:JSON.stringify([...state.selectedFiles.keys()]),
    source_categories:JSON.stringify(Object.fromEntries([...state.selectedFiles].map(([path,file])=>[path,file.category]))),
    upload_id:state.uploadId};
}
function launchFields(){
  return {...sharedLaunchFields(),...sourceFields(),dut_name:byId('dut-name').value.trim(),task_name:byId('task-name').value.trim()};
}

/** Keep environment values, credentials and unrelated form edits out of backend discovery. */
function backendScope(){
  const agent_mode=selectedAgentMode(),config=byId('config').value.trim();
  return JSON.stringify({agent_mode,workflow:byId('workflow').value,config,
    output:byId('output').value.trim(),dut_name:byId('dut-name').value.trim(),
    launch_profile:agent_mode==='multi'?byId('launch-profile').value:'',
    ...(config?sourceFields():{})});
}

/** Keep manifest choices visible until the server confirms or rejects their backend. */
function selectManifestBackend(value){
  const backend=byId('backend');
  if(value&&![...backend.options].some(option=>option.value===value)){
    const option=document.createElement('option');
    option.value=option.textContent=value;
    option.dataset.imported='true';
    option.disabled=true;
    backend.append(option);
  }
  backend.value=value;
}

async function refreshBackends(scope,version){
  try{
    const data=await api('/api/launch/backends',{method:'POST',headers:{'Content-Type':'application/json'},body:scope});
    if(version!==state.previewVersion)return;
    const backend=byId('backend'),selected=backend.value;
    fillSelect(backend,[{value:''},...data.backend_options],selected,item=>item.value||'Use configured backend');
    if(selected&&state.yamlDefaults.get('backend')?.imported===selected)selectManifestBackend(selected);
    state.backendScope=scope;
    updatePreview();
  }catch(error){
    if(version!==state.previewVersion)return;
    updateReadiness([error.message]);
    byId('launch-preview').textContent=error.message;
  }
}

/** Do not carry a previous workflow's defaults into a new or incomplete preview. */
function showTaskPreferences(preferences={}){
  for(const input of document.querySelectorAll('[data-launch-type="optional-boolean"]')){
    const setting=preferences[input.dataset.launchKey];
    input.options[0].textContent=input.value==='' && typeof setting?.value==='boolean'
      ?'Inherit ('+(setting.value?'on':'off')+', '+setting.source+')':input.dataset.inherited;
  }
}

/** Refresh the server-built command and ignore responses to superseded form edits. */
function updatePreview(){
  showTaskPreferences();
  clearTimeout(state.previewTimer);
  const version=++state.previewVersion;
  state.previewFields=null;
  state.previewDigest=null;
  if(byId('launch-effective'))byId('launch-effective').textContent='';
  if(byId('batch-mode').checked){
    const missing=updateReadiness();
    byId('launch-preview').textContent=missing.length?'Waiting for required inputs…':'Batch submits each queued YAML as a separate task.';
    byId('launch').disabled=Boolean(missing.length)||state.submitting||state.addingBatch;return;
  }
  const scope=backendScope();
  byId('backend').disabled=scope!==state.backendScope;
  if(scope!==state.backendScope&&byId('workflow').value&&
     (selectedAgentMode()!=='multi'||byId('launch-profile').value)&&
     (!byId('config').value.trim()||state.selectedPath!==null)){
    byId('launch').disabled=true;
    if(!updateReadiness().length){
      byId('launch-readiness').classList.toggle('ready',false);
      byId('launch-readiness').textContent='Updating backend choices…';
    }
    byId('launch-preview').textContent='Updating backend choices…';
    state.previewTimer=setTimeout(()=>refreshBackends(scope,version),180);
    return;
  }
  let fields;
  try{fields=launchFields();}
  catch(error){updateReadiness([error.message]);byId('launch-preview').textContent=error.message;byId('launch').disabled=true;return;}
  const missing=updateReadiness();
  const ready=missing.length===0;
  byId('launch').disabled=true;
  if(!ready){byId('launch-preview').textContent='Waiting for required inputs…';return;}
  byId('launch-readiness').classList.toggle('ready',false);
  byId('launch-readiness').textContent='Checking launch settings…';
  byId('launch-preview').textContent='Updating command preview…';
  state.previewTimer=setTimeout(async()=>{
    try{
      const data=await api('/api/launch/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(fields)});
      if(version!==state.previewVersion)return;
      showTaskPreferences(data.preferences);
      byId('launch-preview').textContent=data.command;
      state.previewDigest=data.effective?.source_digest;
      if(data.effective)byId('launch-effective').textContent=JSON.stringify(data.effective,null,2);
      state.previewFields=JSON.stringify(fields);
      updateReadiness();
      byId('launch').disabled=state.submitting;
    }catch(error){if(version===state.previewVersion){updateReadiness([error.message]);byId('launch-preview').textContent=error.message;byId('launch').disabled=true;}}
  },180);
}

/* Restore the pre-import values unless the operator changed them afterwards. */
function resetYamlFields(){
  for(const [id,previous] of state.yamlDefaults){
    if(id==='agent-mode'){
      if(selectedAgentMode()===previous.imported){
        byId('agent-mode').checked=previous.value==='single';
        byId('agent-mode-multi').checked=previous.value==='multi';
      }
      continue;
    }
    if(byId(id).value!==previous.imported)continue;
    if(id==='backend')selectManifestBackend(previous.value);else byId(id).value=previous.value;
    if(id==='workspace-base')state.manualWorkspaceBase=previous.manual;
  }
  state.yamlDefaults.clear();
  const backend=byId('backend');
  for(const option of [...backend.options]){
    if(option.dataset?.imported&&option.value!==backend.value)option.remove();
  }
  byId('yaml-status').textContent='';
  updateInputs();updateMode();
}

/** Apply one manifest over the current operator settings. */
function applyYamlFields(fields){
  if(fields.agent_mode){
    state.yamlDefaults.set('agent-mode',{value:selectedAgentMode(),imported:fields.agent_mode});
    byId('agent-mode').checked=fields.agent_mode==='single';
    byId('agent-mode-multi').checked=fields.agent_mode==='multi';
    updateMode();
  }
  if(fields.workflow&&fields.workflow!==byId('workflow').value){
    fields={workflow_settings:'{}',preparation:'{}',inputs:'{}',...fields};
  }
  for(const key of ['workflow','workflow_settings','preparation','inputs','launch_profile','task_name','config','backend','output','launch_mode','workspace_base','master']){
    if(fields[key]===undefined)continue;
    const id=key.replaceAll('_','-'),field=byId(id);
    state.yamlDefaults.set(id,{value:field.value,imported:String(fields[key]),manual:state.manualWorkspaceBase});
    if(id==='backend')selectManifestBackend(fields[key]);else field.value=fields[key];
    if(id==='workspace-base')state.manualWorkspaceBase=true;
  }
  if(fields.dut_name)byId('dut-name').value=fields.dut_name;
  updateInputs();updateMode();
}

/** Resolve the current manifest and its file list on the server. */
async function readYaml(rootId,path){
  return api('/api/launch/apply-yaml',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({root_id:rootId,path})});
}
async function applyYaml(rootId,path){
  const version=++state.browseVersion;
  clearTimeout(state.previewTimer);
  state.previewVersion++;
  state.previewFields=null;
  state.previewDigest=null;
  if(byId('launch-effective'))byId('launch-effective').textContent='';
  byId('launch').disabled=true;
  const data=await readYaml(rootId,path);
  if(version!==state.browseVersion)return;
  const root=state.roots.find(item=>item.id===rootId);
  if(!root||byId('source-root').value!==rootId)throw new Error('Source changed while loading YAML. Select it again.');
  resetYamlFields();
  if((data.fields.agent_mode||selectedAgentMode())==='multi'&&data.fields.launch_mode&&data.fields.launch_mode!=='process'){
    throw new Error('Multi tasks require launch_mode: process. Change the YAML or select Single.');
  }
  byId('source-root').value=rootId;state.selectedRoot=root;state.selectedPath=data.source_path;state.path=data.source_path;
  state.selectedFiles=new Map(data.source_files.map(file=>[file,{path:file,name:file.split('/').at(-1),imported:true,category:data.source_categories[file]}]));
  updateSelectedDut();applyYamlFields(data.fields);await browse(data.source_path);
  byId('yaml-status').textContent=`Applied ${path} · ${state.selectedFiles.size} source file(s)`;
}
function selectedYamlPaths(){
  const config=byId('config').value.trim();
  return [...byId('browse-files').querySelectorAll('input[data-file-path]:checked')]
    .filter(input=>{
      const path=input.dataset.filePath,relative=dutRelativePath(path);
      return input.dataset.yaml==='true'&&!state.selectedFiles.get(relative)?.imported
        &&(!config||(config!==relative&&config!==`${state.currentRoot.path}/${path}`));
    })
    .map(input=>input.dataset.filePath);
}
function renderBatchQueue(){
  const busy=state.submitting||state.addingBatch;
  byId('batch-queue').innerHTML=state.batchItems.length?`Batch queue (${state.batchItems.length})<div class="batch-items">${state.batchItems.map((item,index)=>
    `<span>${esc(item.path)} [${esc(item.status||'queued')}${item.receipt?
      ` · <a href="${esc(taskReceiptPath(item.receipt))}">${esc(item.receipt.task_id)} · ${esc(item.receipt.client_id)}</a>`:''}] ${esc(item.error||'')}
    <button type="button" data-remove-batch="${index}" ${busy||item.receipt?'disabled':''}>×</button></span>`).join('')}</div>`:'Batch queue is empty.';
  byId('clear-batch').disabled=busy||!state.batchItems.length;
}
/** Keep a key only until the server acknowledges this exact form or batch entry. */
function pendingSubmission(fields, owner){
  const snapshot=JSON.stringify(fields);
  if(owner.pendingLaunch?.snapshot!==snapshot){
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    owner.pendingLaunch={snapshot,digest:owner.previewDigest,key:Array.from(bytes,n=>n.toString(16).padStart(2,'0')).join('')};
  }
  return owner.pendingLaunch;
}

async function submitLaunch(fields, owner){
  pendingSubmission(fields,owner);
  const form=new FormData();
  for(const [key,value] of Object.entries(fields))form.append(key,value??'');
  if(owner.pendingLaunch.digest)form.append('source_digest',owner.pendingLaunch.digest);
  form.append('submission_key',owner.pendingLaunch.key);
  let result;
  try{
    result=await api('/api/launch/start',{method:'POST',body:form});
  }catch(error){
    // An explicit form rejection allows a corrected request. A transport
    // failure or missing receipt leaves admission uncertain.
    if(error.status===400||error.status===422)delete owner.pendingLaunch;
    throw error;
  }
  if(!result.task?.task_id||!result.task.client_id)throw new Error('Missing task receipt. Inspect Tasks or retry this submission.');
  delete owner.pendingLaunch;
  return result;
}

function taskReceiptPath(task){
  return '/task/?task_id='+encodeURIComponent(task.task_id)+'&expected_client_id='+encodeURIComponent(task.client_id);
}

const progress=createLaunchProgress({get:api, panel:byId('launch-progress'),linkFor:taskReceiptPath,
  storage:{getItem:key=>sessionStorage.getItem(key),setItem:(key,value)=>sessionStorage.setItem(key,value)},document});
byId('dismiss-progress').onclick=()=>progress.clear();
byId('agent-model-enabled').onchange=()=>updatePreview();

async function launchTask(){
  if(state.submitting||state.addingBatch)return;
  const button=byId('launch');button.disabled=true;
  let submittedFields=null;
  try{
    if(byId('batch-mode').checked){
      if(!state.batchItems.length)throw new Error('Add YAML files to the Batch queue first');
      state.submitting=true;
      // Use one snapshot for the entire batch, even if the form changes during a request.
      const shared=sharedLaunchFields(), modelPolicy=byId('agent-model-enabled').value;
      for(let index=0;index<state.batchItems.length;index++){
        const item=state.batchItems[index];if(item.receipt)continue;
        const retry=item.status==='failed';
        item.status='running';item.error='';renderBatchQueue();
        try{
          if(retry&&!item.pendingLaunch)Object.assign(item,await readYaml(item.root_id,item.path),{status:'running'});
          const settings=item.fields.workflow&&item.fields.workflow!==shared.workflow
            ?{workflow_settings:'{}',inputs:'{}',preparation:'{}'}:{};
          const request={...shared,...settings,...item.fields,dut_name:item.fields.dut_name||'',
            source_root:item.root_id,source_path:item.source_path,
            source_files:JSON.stringify(item.source_files),source_categories:JSON.stringify(item.source_categories),upload_id:''};
          if(settings.workflow_settings||item.fields.workflow_settings){
            request.workflow_settings=JSON.stringify(withModelPolicy(JSON.parse(request.workflow_settings),modelPolicy));
          }
          if(request.agent_mode==='multi'&&!item.fields.launch_mode)request.launch_mode='process';
          if(request.agent_mode!==shared.agent_mode&&!item.fields.backend)request.backend='';
          if(request.agent_mode==='single')request.launch_profile='';
          setResult(`Submitting Batch ${index+1}/${state.batchItems.length} · ${item.path}`);
          if(!item.pendingLaunch){
            const preview=await api('/api/launch/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(request)});
            item.previewDigest=preview.effective?.source_digest;
            if(preview.effective)byId('launch-effective').textContent=JSON.stringify(preview.effective,null,2);
          }
          const data=await submitLaunch(item.pendingLaunch?JSON.parse(item.pendingLaunch.snapshot):request,item);
          // Even a failed execution has been admitted. Only Launch → Resume Task can retry it.
          item.receipt={task_id:data.task.task_id,client_id:data.task.client_id};
          progress.track(data.task,true);
          if(data.status==='failed')throw new Error(data.task.error||data.task.process_status);
          item.status='success';
        }catch(error){
          item.status='failed';item.error=error.message+(item.pendingLaunch?' Submission unconfirmed. Retry unchanged to check the same request.':'');
        }
        renderBatchQueue();
      }
      const failures=state.batchItems.filter(item=>item.status==='failed').map(item=>`${item.path}: ${item.error}`);
      const receipts=state.batchItems.filter(item=>item.receipt).map(item=>item.receipt);
      const task_ids=receipts.map(row=>row.task_id);
      byId('launch-response').textContent=JSON.stringify({task_ids,receipts,failures},null,2);
      if(failures.length)setResult(failures.join('\n'),'failure');
      else setResult(`Batch accepted · ${task_ids.join(', ')}`,'success');
      return;
    }
    if(state.selectedPath===null)throw new Error('Select a DUT directory from the source path');
    if(missingRequirements().length)throw new Error(`Complete required settings: ${missingRequirements().join('; ')}`);
    state.submitting=true;
    const fields=launchFields();
    if(JSON.stringify(fields)!==state.previewFields)throw new Error('Wait for the current command preview and review it before launching.');
    setResult('Submitting task…');
    const data=await submitLaunch(fields,state);
    progress.track(data.task);
    submittedFields=JSON.stringify(fields);
    byId('launch-response').textContent=JSON.stringify(data,null,2);const task=data.task,taskId=task.task_id;
    if(fields.upload_id){
      state.roots=state.roots.filter(root=>root.id!==fields.source_root);
      const select=byId('source-root');
      const selected=select.value;
      fillSourceRoots(selected);
      if(selected===fields.source_root)select.onchange();
    }
    if(data.status==='failed')setResult(`Task ${taskId} · ${task.client_id} · ${task.error||task.process_status||'Task launch failed'}`,'failure');
    else setResult(`Task ${taskId} accepted · ${task.client_id} · ${task.process_status}`,'success');
    const link=document.createElement('a');link.href=taskReceiptPath(task);link.textContent='Open task';byId('result').append(document.createTextNode(' · '),link);
  }catch(error){byId('launch-response').textContent=error.message;setResult(error.message+(state.pendingLaunch?' Submission unconfirmed. Retry unchanged to check the same request.':''),'failure');}
  finally{
    state.submitting=false;
    renderBatchQueue();
    // An upload may already be consumed. Allow reconciliation using the
    // reviewed fields, while any intervening edit still requires a preview.
    if(state.pendingLaunch&&state.previewFields===state.pendingLaunch.snapshot&&!byId('batch-mode').checked){
      button.disabled=false;
    }else if(submittedFields && state.previewFields===submittedFields){
      state.previewFields=null;
      button.disabled=true;
      byId('launch-readiness').textContent='Task submitted. Edit the inputs to preview another task.';
    }else updatePreview();
  }
}

byId('source-root').onchange=()=>{
  resetYamlFields();
  const root=state.roots.find(item=>item.id===byId('source-root').value);
  state.uploadId=root?.id.startsWith('upload-')?root.name:'';
  state.selectedPath=null;state.selectedRoot=null;state.selectedFiles.clear();state.path='';state.search='';
  state.currentRoot=null;state.filesByPath=new Map();
  byId('browse-dirs').replaceChildren();byId('browse-files').replaceChildren();
  byId('select-directory').disabled=true;byId('select-all-files').disabled=true;
  updateSelectedDut();renderSelectedFiles();byId('browse-search').value='';
  return browse('','').catch(error=>setResult(error.message,'failure'));
};
byId('browse-up').onclick=()=>browse(state.path.split('/').slice(0,-1).join('/')).catch(error=>setResult(error.message,'failure'));
byId('browse-refresh').onclick=()=>{state.backendScope=null;return browse().catch(error=>setResult(error.message,'failure'));};
byId('browse-search-button').onclick=()=>browse(state.path,byId('browse-search').value.trim()).catch(error=>setResult(error.message,'failure'));
byId('browse-search').onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();byId('browse-search-button').click();}};
function selectCurrentDirectory(){
  if(state.currentRoot?.id!==byId('source-root').value)return;
  resetYamlFields();
  state.selectedPath=state.path;state.selectedRoot=state.currentRoot;state.selectedFiles.clear();
  updateSelectedDut();
}
byId('select-directory').onclick=()=>{
  selectCurrentDirectory();
  browse(state.path,state.search).then(()=>{byId('browser-status').textContent='Select DUT files from this directory';}).catch(error=>setResult(error.message,'failure'));
};

byId('select-all-files').onclick=()=>{
  if(state.selectedPath===null)selectCurrentDirectory();
  if(!state.currentRoot||state.currentRoot.id!==state.selectedRoot?.id)return;
  for(const checkbox of byId('browse-files').querySelectorAll('input[data-file-path]')){
    const file=state.filesByPath.get(checkbox.dataset.filePath);if(!file)continue;
    const relative=dutRelativePath(file.path);if(relative)state.selectedFiles.set(relative,{...file,path:relative,category:state.selectedFiles.get(relative)?.category||automaticFileCategory(file.name)});
  }
  renderSelectedFiles();
  browse(state.path,state.search).catch(error=>setResult(error.message,'failure'));
};
byId('clear-files').onclick=()=>{state.selectedFiles.clear();renderSelectedFiles();browse(state.path,state.search).catch(error=>setResult(error.message,'failure'));};
byId('browse-files').addEventListener('change',event=>{
  const checkbox=event.target;if(!checkbox.matches('input[data-file-path]'))return;
  const file=state.filesByPath.get(checkbox.dataset.filePath);if(!file)return;
  if(state.selectedPath===null)selectCurrentDirectory();
  if(state.selectedRoot?.id!==byId('source-root').value)return;
  const relative=dutRelativePath(file.path);if(!relative)return;
  if(checkbox.checked)state.selectedFiles.set(relative,{...file,path:relative,category:automaticFileCategory(file.name)});
  else state.selectedFiles.delete(relative);
  byId('clear-files').disabled=!state.selectedFiles.size;
  renderSelectedFiles();byId('browser-status').textContent=`${state.selectedFiles.size} file(s) selected`;
});
byId('selected-files-table').addEventListener('change',event=>{
  const selected=event.target.dataset.selectedFile;
  if(selected){
    state.selectedFiles.delete(selected);renderSelectedFiles();
    browse(state.path,state.search).catch(error=>setResult(error.message,'failure'));return;
  }
  const path=event.target.dataset.fileCategory;if(!path)return;
  const file=state.selectedFiles.get(path);file.category=event.target.value;
  if(selectedWorkflow()?.required_source_categories.includes(file.category)){
    for(const item of state.selectedFiles.values()){
      if(item!==file&&item.category===file.category)item.category=automaticFileCategory(item.name||item.path);
    }
  }
  renderSelectedFiles();
});
byId('selected-files-table').addEventListener('click',event=>{
  const path=event.target.dataset.removeFile;if(!path)return;
  state.selectedFiles.delete(path);renderSelectedFiles();browse(state.path,state.search).catch(error=>setResult(error.message,'failure'));
});

byId('add-source-path').onclick=()=>addSourcePath().catch(error=>setResult(error.message,'failure'));
byId('agent-mode').onchange=updateMode;byId('agent-mode-multi').onchange=updateMode;
byId('workflow').onchange=()=>{
  // File choices are reusable, workflow-specific roles and options are not.
  for(const id of ['workflow-settings','preparation','inputs'])byId(id).value='{}';
  const files=[...state.selectedFiles.values()];
  state.selectedFiles.clear();
  for(const file of files){
    const category=file.category==='config'?'config':automaticFileCategory(file.name||file.path);
    state.selectedFiles.set(file.path,{...file,category});
  }
  updateInputs();
};
byId('upload-files').onclick=()=>byId('upload-files-input').click();
byId('upload-files-input').onchange=async event=>{
  const form=new FormData();for(const file of event.target.files)form.append('files',file);
  try{const data=await api('/api/launch/upload',{method:'POST',body:form});resetYamlFields();state.roots.push(data.root);fillSourceRoots(data.root.id);state.uploadId=data.upload_id;state.path='';state.selectedRoot=data.root;state.selectedPath='';state.selectedFiles.clear();for(const file of data.files){const category=automaticFileCategory(file.name);state.selectedFiles.set(file.name,{...file,category});}const main=[...state.selectedFiles.values()].find(file=>file.category==='main_verilog');if(main)byId('dut-name').value=main.name.replace(/\.[^.]+$/,'');await browse('');updateSelectedDut();byId('yaml-status').textContent=`Uploaded ${data.files.length} file(s)`;}
  catch(error){setResult(error.message,'failure');}finally{event.target.value='';}
};
byId('apply-yaml').onclick=async()=>{try{const paths=selectedYamlPaths();if(paths.length!==1)throw new Error('Select exactly one YAML file to apply');await applyYaml(state.currentRoot.id,paths[0]);}catch(error){byId('yaml-status').textContent=error.message;}};
byId('batch-queue').addEventListener('click',event=>{const index=event.target.dataset.removeBatch;if(index===undefined||state.submitting||state.addingBatch)return;state.batchItems.splice(Number(index),1);renderBatchQueue();updatePreview();});
byId('clear-batch').onclick=()=>{if(state.submitting||state.addingBatch)return;progress.clear(true);state.batchItems=[];byId('yaml-status').textContent='';renderBatchQueue();updatePreview();};
byId('add-batch-yaml').onclick=async()=>{
  const root=state.currentRoot,button=byId('add-batch-yaml');
  if(state.submitting||button.disabled)return;
  state.addingBatch=true;button.disabled=true;renderBatchQueue();updatePreview();
  try{
    if(!root||root.id!==byId('source-root').value||root.id.startsWith('upload-'))throw new Error('Batch YAML must come from a server source directory');
    const paths=selectedYamlPaths();
    if(!paths.length)throw new Error('Select one or more YAML files to add');
    let added=0,failed=0;
    for(const path of paths){
      if(state.batchItems.some(item=>item.root_id===root.id&&item.path===path))continue;
      try{
        const data=await readYaml(root.id,path);
        state.batchItems.push({...data,root_id:root.id,path,status:'queued'});
        added++;
      }catch(error){
        state.batchItems.push({root_id:root.id,path,status:'failed',error:error.message});
        failed++;
      }
    }
    byId('yaml-status').textContent=`Added ${added} YAML task(s) · ${failed} failed. Launch Batch rereads failed files and skips accepted tasks.`;
  }catch(error){
    byId('yaml-status').textContent=error.message;
  }finally{
    state.addingBatch=false;button.disabled=false;
    renderBatchQueue();
    updatePreview();
  }
};
byId('batch-mode').onchange=()=>{const batch=byId('batch-mode').checked;byId('launch').textContent=batch?'Launch Batch':'Launch Task';byId('upload-files').disabled=batch;byId('upload-files-input').disabled=batch;renderBatchQueue();updatePreview();};
byId('launch').onclick=launchTask;
byId('add-env-override').onclick=()=>addEnvironmentOverride();
byId('env-minus').onclick=()=>{state.envMax=Math.max(1,state.envMax-1);renderEnvironmentTable();};
byId('env-plus').onclick=()=>{state.envMax++;renderEnvironmentTable();};
byId('env-all').onclick=()=>{state.envExpanded=!state.envExpanded;renderEnvironmentTable();};
byId('environment-table').addEventListener('input',event=>{
  const input=event.target;if(input.dataset.envIndex===undefined)return;
  const item=state.environments[Number(input.dataset.envIndex)];
  item[input.dataset.envField]=input.value;item.edited=true;updatePreview();
});
byId('environment-table').addEventListener('click',event=>{
  if(event.target.dataset.envRemove===undefined)return;
  state.environments.splice(Number(event.target.dataset.envRemove),1);renderEnvironmentTable();updatePreview();
});
byId('launch-mode').onchange=updateMode;
byId('workspace-base').addEventListener('input',()=>{state.manualWorkspaceBase=true;});
byId('new-source-path').onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();byId('add-source-path').click();}};
// A text field's change event fires on blur, before a Launch click can reach the button.
for(const field of document.querySelectorAll('#task-name,#dut-name,#config,#output,#workspace-base,#master,#workflow-settings,#preparation,#inputs')){
  field.addEventListener('input',updatePreview);
}
for(const field of document.querySelectorAll('#backend,#launch-profile')){
  field.addEventListener('change',updatePreview);
}
