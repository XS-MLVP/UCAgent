/** The directory browser and the selected-only view share a single DUT-relative selection. */
'use strict';

function icon(name){
  return `<svg aria-hidden="true" class="${name}"><use href="#i-${name}"/></svg>`;
}

function fileName(file, label){
  const kind=/\.ya?ml$/i.test(file.name)?'yaml':/\.(md|txt|rst)$/i.test(file.name)?'doc':'code';
  return icon(kind)+`<span title="${esc(label)}">${esc(label)}</span>`;
}

function breadcrumb(root,path,interactive=false){
  const parts=[root,...(path?path.split('/'):[])];
  return parts.map((part,i)=>{
    if(i===parts.length-1)return `<b>${esc(part)}</b>`;
    return interactive
      ?`<button class="link" data-dir="${esc(parts.slice(1,i+1).join('/'))}">${esc(part)}</button>`
      :esc(part);
  }).join(icon('right'));
}

function navigate(path){
  state.onlySelected=false;
  byId('browse-search').value='';
  byId('directory-actions').hidden=true;
  byId('file-actions').setAttribute('aria-expanded','false');
  return browse(path,'').catch(error=>setResult(error.message,'failure'));
}

async function browse(path=state.path,search=state.search){
  const rootId=byId('source-root').value;
  if(!rootId||state.receipt||state.submitting)return;
  state.search=search;
  const version=++state.browseVersion;
  const listing=dir=>api(`/api/launch/files?root_id=${encodeURIComponent(rootId)}&path=${encodeURIComponent(dir)}`);
  const data=await listing(path);
  if(version!==state.browseVersion)return;
  const parent=path.split('/').slice(0,-1).join('/');
  const siblings=state.folders&&path?(await listing(parent)).dirs:data.dirs;
  if(version!==state.browseVersion||rootId!==byId('source-root').value)return;
  state.path=data.path;
  state.currentRoot=data.root;
  state.dirs=data.dirs;
  state.siblings=siblings;
  state.filesByPath=new Map(data.files.map(file=>[file.path,file]));
  byId('browse-path').innerHTML=breadcrumb(data.root.name,data.path,true);
  byId('browse-path').scrollLeft=byId('browse-path').scrollWidth;
  byId('browse-path').title=[data.root.path,data.path].filter(Boolean).join('/');
  fillSelect(byId('config-options'),data.files.filter(file=>/\.ya?ml$/i.test(file.name))
    .map(file=>({value:`${data.root.path}/${file.path}`})),'');
  byId('browse-up').disabled=!data.path;
  byId('select-directory').disabled=!data.path&&data.root.name==='examples';
  renderSelectedFiles();
}

function visibleFiles(){
  const term=state.search.toLowerCase();
  const matches=item=>item.path.toLowerCase().includes(term);
  if(state.onlySelected){
    return [...state.selectedFiles.values()].filter(matches).map(file=>({
      ...file,path:[state.selectedPath,file.path].filter(Boolean).join('/')
    }));
  }
  return [...(state.filesByPath?.values()||[])].filter(matches);
}

function fileRow(file,canSelect,index){
  const relative=dutRelativePath(file.path);
  const selected=canSelect&&state.selectedFiles.get(relative);
  if(selected&&file.size!=null)selected.size=file.size;
  const tags=selectedWorkflow()?.source_categories||{};
  const yaml=/\.ya?ml$/i.test(file.name);
  const path=esc(file.path),name=esc(file.name);
  const action=yaml&&!byId('batch-mode').checked
    ?`<button class="link mini" data-yaml-path="${path}">Apply YAML</button>`:'';
  let role=action||'<span></span>';
  if(selected){
    const options=Object.entries(tags).map(([key,label])=>
      `<option value="${esc(key)}" ${key===selected.category?'selected':''}>${esc(label)}</option>`);
    if(!Object.hasOwn(tags,selected.category)){
      options.unshift(`<option disabled selected>Unsupported role: ${esc(selected.category)}</option>`);
    }
    role=`<select aria-label="Role of ${esc(relative)}" data-file-category="${esc(relative)}">${options.join('')}</select>`;
  }
  return `<div class="file">
    <input id="launch-file-${index}" aria-label="Select ${path}" type="checkbox" data-file-path="${path}" data-yaml="${yaml}" ${canSelect?'':'disabled'} ${selected?'checked':''}>
    <label class="row" for="launch-file-${index}">${fileName(file,state.onlySelected?relative:file.name)}</label>
    ${role}<span class="size meta">${file.size==null?'—':humanSize(file.size)}</span>
    <button class="flat ellipsis" data-menu aria-label="Actions for ${name}" aria-expanded="false">···</button>
  </div>
  <div class="file-menu actions" hidden>
    <span class="help">${state.uploadId?'Upload':'Server'} · ${path}</span>
    ${selected?`<button class="link mini" data-remove-file="${esc(relative)}">Remove</button>${action}`:''}
    ${yaml&&canSelect?`<button class="link mini" data-use-config="${path}">Use as Config</button>`:''}
    <button class="link mini" data-dir="${esc(file.path.split('/').slice(0,-1).join('/'))}">Open folder</button>
  </div>`;
}

function renderSelectedFiles(){
  const current=state.currentRoot;
  const inside=state.selectedRoot?.id===current?.id&&state.selectedPath!==null&&
    (state.selectedPath===''||state.path===state.selectedPath||state.path.startsWith(state.selectedPath+'/'));
  const canSelect=state.onlySelected||inside||(state.selectedPath===null&&!!current&&(state.path!==''||current.name!=='examples'));
  const selected=state.selectedFiles.size;
  byId('selected-toggle').textContent=`Selected (${selected})`;
  for(const [id,on] of [['selected-toggle',state.onlySelected],['folders',state.folders]]){
    byId(id).setAttribute('aria-pressed',String(!!on));
    byId(id).classList.toggle('activefolder',!!on);
  }
  byId('explorer').classList.toggle('split',!!state.folders);
  byId('directory').hidden=!state.folders;
  const match=item=>item.name.toLowerCase().includes(state.search.toLowerCase());
  byId('browse-dirs').innerHTML=(state.folders?state.siblings||[]:[]).filter(match).map(dir=>{
    const active=dir.path===state.path;
    return `<button class="treeitem ${active?'activefolder':''}" data-dir="${esc(dir.path)}">
      ${icon('folder')}<span title="${esc(dir.name)}">${esc(dir.name)}</span>${active?icon('right'):''}</button>`;
  }).join('');
  const dirs=state.onlySelected||(state.folders&&!state.path)?[]:(state.dirs||[]).filter(match);
  const rows=dirs.map(dir=>`<button class="dir-row" data-dir="${esc(dir.path)}">${icon('folder')}${esc(dir.name)}${icon('right')}</button>`);
  const files=visibleFiles();
  const count=canSelect?files.filter(file=>state.selectedFiles.has(dutRelativePath(file.path))).length:0;
  const all=byId('select-all-files');
  all.disabled=!canSelect||!files.length;
  all.checked=count>0&&count===files.length;
  all.indeterminate=count>0&&!all.checked;
  byId('clear-files').disabled=!selected;
  const table=byId('selected-files-table');
  table.innerHTML=rows.concat(files.map((file,index)=>fileRow(file,canSelect,index))).join('')||
    `<div class="empty">${state.onlySelected?'No selected files':state.search?'No matching files or folders':'No files in this directory'}</div>`;
  byId('browser-status').textContent=!inside&&state.selectedPath!==null
    ?`DUT: ${state.selectedPath||state.selectedRoot.name}. Use Directory actions → Select DUT Directory to change it.`:'';
  updatePreview();
}

function showFileControls(){
  byId('folders').onclick=()=>{
    state.folders=!state.folders;
    if(state.folders&&state.path)return browse().catch(error=>setResult(error.message,'failure'));
    renderSelectedFiles();
  };
  byId('selected-toggle').onclick=()=>{
    state.onlySelected=!state.onlySelected;
    byId('browse-search').value=state.search='';
    renderSelectedFiles();
  };
  byId('file-actions').onclick=()=>togglePanel('file-actions','directory-actions');
  byId('toggle-source-path').onclick=()=>{
    togglePanel('toggle-source-path','source-path-actions');
    if(!byId('source-path-actions').hidden)byId('new-source-path').focus();
  };
  byId('browse-search-button').onclick=byId('browse-search').oninput=()=>{
    state.search=byId('browse-search').value.trim();
    renderSelectedFiles();
  };
  document.addEventListener('keydown',event=>{
    if(event.key==='/'&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&!byId('new-task').hidden&&!state.receipt&&
       !event.target.matches('input,textarea,select,[contenteditable]')){
      event.preventDefault();
      byId('browse-search').focus();
    }
  });
  for(const id of ['browse-path','explorer']){
    byId(id).addEventListener('click',async event=>{
      const button=event.target.closest('button');
      if(!button)return;
      const {dir,menu,yamlPath,useConfig}=button.dataset;
      if(dir!==undefined)return navigate(dir);
      if(menu!==undefined){
        const panel=button.parentElement.nextElementSibling;
        panel.hidden=!panel.hidden;
        button.setAttribute('aria-expanded',String(!panel.hidden));
      }
      if(yamlPath){
        try{await applyYaml(state.currentRoot.id,yamlPath);}
        catch(error){byId('yaml-status').textContent=error.message;}
      }
      if(useConfig){
        if(state.selectedPath===null)selectCurrentDirectory();
        const relative=dutRelativePath(useConfig);
        if(!relative)return;
        state.selectedFiles.set(relative,{path:relative,name:relative.split('/').at(-1),category:'config'});
        byId('config').value=relative;
        byId('config').dataset.edited='1';
        renderSelectedFiles();
      }
    });
  }
}

function togglePanel(button,panel){
  const element=byId(panel);
  element.hidden=!element.hidden;
  byId(button).setAttribute('aria-expanded',String(!element.hidden));
}
