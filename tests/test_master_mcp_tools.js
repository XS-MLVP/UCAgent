/** Verify manual Launch settings and form submissions preserve operator choices. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = ['launch-progress.js','launch-files.js','launch-receipt.js','launch.js'].map(file => fs.readFileSync(
  path.join(__dirname, '../ucagent/interfaces/server/static/share',file), 'utf8')).join('\n');

/** Run the production form with minimal DOM controls and captured HTTP submissions. */
function launchPage(backend = 'langchain', disabled = false) {
  const elements = new Map(), fields = new Map(), requests = [];
  const controls = selector => [...fields.values()].filter(field =>
    selector === '[data-launch-key]' || selector === '[data-launch-type="' + field.dataset.launchType + '"]');
  const getElementById = id => {
    if (!elements.has(id)) {
      const element = {id, dataset:{}, setAttribute() {}, value: '', textContent: '', disabled: false, options: [], files: [], classList: {toggle() {}},
        querySelector(selector) {return getElementById(selector);},
        append(option) {
          if(id==='file-gate-status')this.textContent+=option.innerHTML;
          this.options.push(option);
          option.remove=()=>{this.options=this.options.filter(entry=>entry!==option);};
        },
        listeners: {},
        addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
        dispatch(type, target) { for (const handler of this.listeners[type] || []) handler({target}); },
        closest() { return {hidden: false,toggleAttribute(){}}; },
        querySelectorAll(selector) { return id === 'dynamic-launch-settings' ? controls(selector) : []; },
        replaceChildren() { this.options = []; this.value = ''; this.textContent=''; }};
      let markup = '';
      Object.defineProperty(element, 'innerHTML', {
        get() { return markup; },
        set(value) {
          markup = value;
          if (!['execution-fields','service-fields','advanced-fields'].includes(id)) return;
          if (id === 'execution-fields') fields.clear();
          for (const [, tag, attributes, content] of value.matchAll(/<(input|textarea|select)\b([^>]*data-launch-key="[^"]+"[^>]*)>([^<]*)/g)) {
            const key = attributes.match(/data-launch-key="([^"]+)"/)[1];
            fields.set(key, {
              dataset: {launchKey: key,
                launchType: attributes.match(/data-launch-type="([^"]+)"/)[1]},
              tagName: tag.toUpperCase(), closest: () => ({toggleAttribute(){}}),
              options: tag === 'select' ? [{textContent: markup.match(new RegExp(
                'data-launch-key="' + key + '"[^>]*><option value="">([^<]*)'))[1]}] : [],
              checked: /\bchecked\b/.test(attributes),
              value: tag === 'textarea' ? content.trim() : (attributes.match(/value="([^"]*)"/)?.[1] || ''),
            });
          }
        },
      });
      elements.set(id, element);
    }
    return elements.get(id);
  };
  let preview;
  const context = vm.createContext({console, FormData, crypto:require("node:crypto").webcrypto, setTimeout:callback=>{preview=callback;return 1;}, clearTimeout:()=>{},
    fetch: () => new Promise(() => {}),
    document: {hidden:true,addEventListener(){},getElementById, querySelector: selector =>
      selector.startsWith('[data-launch-key=') ? fields.get(selector.split('"')[1]) :
        getElementById(getElementById('agent-mode-multi').checked ? 'agent-mode-multi' : 'agent-mode'),
      querySelectorAll: selector => selector.startsWith('#') ? selector.split(',').map(id=>getElementById(id.slice(1))) : selector.includes('agent-mode')
        ? [getElementById('agent-mode'), getElementById('agent-mode-multi')] : controls(selector),
      createElement: () => ({dataset: {}, append() {}, setAttribute() {}}), createTextNode: text => text},
  });
  vm.runInContext(script, context);
  const evaluate = code => vm.runInContext(code, context);
  context.api = async (url, options) => {
    requests.push({url, body: options.body});
    if(url==='/api/launch/backends')return {backend_options:[{value:'opencode'}]};
    return {status: 'ok', task: {task_id: 'task-1', client_id: 'run-1', process_status: 'waiting'}};
  };
  for (const [key, value] of Object.entries({'backend': backend, 'source-root': 'root-1',
    'agent-mode': 'single', 'workflow': 'toffee-ut:ut', 'dut-name': 'Adder', 'launch-mode': 'process', 'launch-profile':'standard'})) getElementById(key).value = value;
  getElementById('agent-mode-multi').value='multi';getElementById('agent-mode-multi').checked=false;
  evaluate(`state.workflows=[{workflow:'toffee-ut:ut',source_categories:{main_verilog:'Main RTL',requirement:'Verification Needs',rtl_extra:'Extra RTL',spec:'Spec',config:'Config',misc:'Other Source'},source_suffixes:{main_verilog:['.v','.sv'],rtl_extra:['.v','.sv','.vh','.svh'],requirement:['.md'],spec:['.md']},required_source_categories:['main_verilog','requirement']}];state.selectedPath = ''; state.currentRoot={id:'root-1',name:'examples',path:'/repo/examples'}; state.selectedRoot=state.currentRoot; state.selectedFiles=new Map([['DUT.v',{path:'DUT.v',name:'DUT.v',size:20,category:'main_verilog'}],['README.md',{path:'README.md',name:'README.md',size:30,category:'requirement'}]]); state.environments=[]; renderDynamicLaunchSettings({mcp_server:true,mcp_server_no_file_tools:${disabled}}, ['mcp_server','mcp_server_no_file_tools','use_skill','force_todo','extra_skill_path','seed']);`);
  evaluate('state.backendScope=backendScope()');
  const tick = () => preview();
  const checkPreview = async () => {
    assert.equal(getElementById('launch').disabled,true);
    const pending=preview;
    await pending();
    if(preview!==pending)await preview();
    assert.equal(getElementById('launch').disabled,false,getElementById('launch-preview').textContent);
  };
  const submit = async () => {
    if(evaluate('!!state.receipt'))evaluate('createAnotherTask()');
    evaluate('updatePreview()');
    await checkPreview();
    await evaluate('launchTask()');
  };
  return {evaluate, fields, getElementById, requests, context, checkPreview, submit, tick};
}

for (const backend of ['codex', 'opencode', 'claude', 'langchain']) {
  for (const disabled of [false, true]) {
    test(`${backend} preserves the MCP file-tool choice ${disabled} through submission`, async () => {
      const page = launchPage(backend, disabled);
      const flag = page.fields.get('mcp_server_no_file_tools');
      assert.equal(flag.value, '');
      assert.equal(flag.options[0].textContent, disabled ? 'On' : 'Off');
      assert.deepEqual({...page.evaluate('collectLaunchSettings()')}, {});
      for (const choice of [!disabled, disabled]) {
        flag.value = String(choice);
        page.getElementById('dynamic-launch-settings').dispatch('input', flag);
        await page.submit();
        const request = page.requests.at(-1);
        assert.equal(request.url, '/api/launch/start');
        assert.equal(request.body.get('backend'), backend);
        const options = JSON.parse(request.body.get('launch_options'));
        assert.equal(Object.hasOwn(options, 'mcp_server'), false);
        assert.equal(options.mcp_server_no_file_tools, choice);
      }
    });
  }
}

for (const key of ['web_terminal', 'web_console']) {
  test(`${key} with a configured address supports inherit, on and off`, () => {
    const page = launchPage();
    page.evaluate(`renderDynamicLaunchSettings({${key}:'127.0.0.1:9000'}, ['${key}'])`);
    const choice = page.fields.get(key);
    assert.equal(choice.options[0].textContent, 'On');
    const settings = () => ({...page.evaluate('collectLaunchSettings()')});
    assert.deepEqual(settings(), {});
    page.getElementById('launch-address-' + key).value = '127.0.0.1:9010';
    for (const value of ['true', 'false', '']) {
      choice.value = value;
      page.getElementById('dynamic-launch-settings').dispatch('input', choice);
      assert.equal(page.getElementById('address-field-' + key).hidden, value === 'false');
      assert.deepEqual(settings(), value ? {[key]: value === 'true' ? '127.0.0.1:9010' : false} : {});
    }
  });
}

test('only explicit MCP and numeric values survive serialization, including false and zero', async () => {
  const page = launchPage();
  const container = page.getElementById('dynamic-launch-settings');
  const mcp = page.fields.get('mcp_server'), seed = page.fields.get('seed');
  mcp.value = 'false';
  container.dispatch('input', mcp);
  await page.submit();
  let options = JSON.parse(page.requests.at(-1).body.get('launch_options'));
  assert.deepEqual(options, {mcp_server:false});
  seed.value = '0';
  container.dispatch('input', seed);
  mcp.value = '';
  container.dispatch('input', mcp);
  await page.submit();
  options = JSON.parse(page.requests.at(-1).body.get('launch_options'));
  assert.deepEqual(options, {seed:0});
});

test('task preferences reset between previews and only Single submits TODO settings', () => {
  const page = launchPage();
  const skill = page.fields.get('use_skill'), todo = page.fields.get('force_todo');
  page.evaluate("showTaskPreferences({use_skill:{value:true,source:'task.yaml'}})");
  assert.equal(skill.options[0].textContent, 'On');
  assert.match(skill.title,/task.yaml/);
  todo.value = 'true';
  page.getElementById('dynamic-launch-settings').dispatch('input', todo);
  page.getElementById('dynamic-launch-settings').dispatch('input', page.fields.get('extra_skill_path'));
  assert.equal(skill.options[0].textContent, '');
  assert.deepEqual({...page.evaluate('collectLaunchSettings()')}, {force_todo:true});
  page.getElementById('agent-mode-multi').checked = true;
  page.evaluate('updateMode()');
  assert.deepEqual({...page.evaluate('collectLaunchSettings()')}, {});
});

test('workflow, mode and configuration remain separate submission choices', async () => {
  const page = launchPage();
  page.getElementById('agent-mode-multi').checked = true;
  page.getElementById('workflow').value = 'formal:formal';
  page.getElementById('config').value = '/configs/operator.yaml';
  page.getElementById('master').value = 'localhost:8700';
  page.getElementById('launch-mode').options = [{value: 'process', dataset: {enabled: 'true'}}, {value: 'docker', dataset: {enabled: 'true'}}];
  page.getElementById('launch-mode').value = 'docker';
  page.evaluate('updateMode()');
  assert.equal(page.getElementById('launch-mode').value, 'process');
  assert.equal(page.getElementById('launch-mode').options[1].disabled, true);
  await page.submit();
  assert.ok(page.requests.length, page.getElementById('result').textContent);
  const body = page.requests.at(-1).body;
  assert.equal(body.get('agent_mode'), 'multi');
  assert.equal(body.get('workflow'), 'formal:formal');
  assert.equal(body.get('config'), '/configs/operator.yaml');
  assert.equal(page.getElementById('master').disabled, true);
  assert.equal(body.get('master'), '');
  page.getElementById('agent-mode-multi').checked = false;
  page.evaluate('updateMode()');
  assert.equal(page.getElementById('launch-mode').options[1].disabled, false);
  assert.equal(page.getElementById('master').disabled, false);
  assert.equal(page.evaluate('launchFields().master'), 'localhost:8700');
});

test('missing source and invalid JSON fail visibly before submission', async () => {
  const page = launchPage();
  page.evaluate('state.selectedPath = null');
  await page.evaluate('launchTask()');
  assert.match(page.getElementById('result').textContent, /DUT directory/);
  page.evaluate("state.selectedPath = ''");
  page.getElementById('workflow-settings').value = '[]';
  await page.evaluate('launchTask()');
  assert.match(page.getElementById('result').textContent, /JSON object/);
  assert.equal(page.requests.length, 0);
  assert.equal(page.getElementById('launch').disabled, true);
});

for (const backend of ['opencode', undefined]) {
  test(`backend default ${backend} comes from task launch settings`, async () => {
    const page = launchPage();
    page.context.api = async url => ({
      '/api/launch/config': {task_options:['mcp_server','use_skill'], default_args: {backend},
        backend_options: [{value: 'langchain'}, {value: 'opencode'}],
        launch_modes: [{value: 'process', enabled: true}], default_launch_mode: 'process'},
      '/api/launch/workflows': {workflows: [{workflow: 'toffee-ut:ut', inputs: {}}], profiles: ['standard']},
      '/api/launch/file-roots': {roots: []}, '/api/launch/env-preview': {items: []},
    })[url];
    await page.evaluate('loadDefinitions()');
    assert.equal(page.getElementById('backend').value, backend || '');
    assert.equal(page.getElementById('launch-mode').options[0].textContent, 'process');
  });
}

test('DUT selection keeps its path while browsing another directory', () => {
  const page = launchPage();
  page.evaluate("state.path='Adder';state.currentRoot={id:'root-1',name:'examples',path:'/repo/examples'}");
  page.getElementById('select-directory').onclick();
  assert.equal(page.getElementById('dut-name').value,'Adder');
  assert.equal(page.getElementById('selected-directory').textContent,'/repo/examples/Adder');
  page.evaluate("state.path='FIFO';updateSelectedDut()");
  assert.equal(page.getElementById('selected-directory').textContent,'/repo/examples/Adder');
  assert.equal(page.evaluate('launchFields().source_path'),'Adder');
});

test('environment defaults show three rows and edited values alone are submitted', () => {
  const page = launchPage();
  page.evaluate(`state.environments=[
    {key:'API_KEY',mode:'required',value:'',masked:true,present:'no'},
    {key:'MODEL',value:'model',present:'yes'},
    {key:'FLAG',value:'false',present:'yes'},
    {key:'EXTRA',value:'value',present:'yes'}];renderEnvironmentTable()`);
  assert.equal((page.getElementById('environment-table').innerHTML.match(/<tr>/g)||[]).length,3);
  assert.equal(page.evaluate('JSON.stringify(collectEnvironmentOverrides())'),'{}');
  page.getElementById('env-all').onclick();
  assert.equal((page.getElementById('environment-table').innerHTML.match(/<tr>/g)||[]).length,4);
  page.evaluate("state.environments[1].value='new-model';state.environments[1].edited=true");
  assert.equal(page.evaluate('JSON.stringify(collectEnvironmentOverrides())'),'{"MODEL":"new-model"}');
  page.getElementById('add-env-override').onclick();
  assert.ok(page.evaluate('missingRequirements().some(item=>item.includes("API_KEY"))'));
  assert.equal(page.getElementById('launch').disabled,true);
});

test('inherited missing credentials do not appear to have a value', () => {
  const page = launchPage();
  page.evaluate("state.environments=[{key:'API_KEY',mode:'required',value:'',masked:true,present:'no'}];renderEnvironmentTable()");
  assert.ok(page.evaluate('missingRequirements().some(item=>item.includes("API_KEY"))'));
  assert.doesNotMatch(page.getElementById('environment-table').innerHTML,/••••/);
});


test('individual file choices and tag edits update launch readiness immediately', async () => {
  const page = launchPage();
  page.evaluate("state.selectedPath=null;state.selectedRoot=null;state.selectedFiles.clear();state.path='Adder';state.filesByPath=new Map([['Adder/Adder.v',{path:'Adder/Adder.v',name:'Adder.v',size:20}],['Adder/needs.txt',{path:'Adder/needs.txt',name:'needs.txt',size:30}]]);updatePreview()");
  const choose = (path, checked) => page.getElementById('browse-files').dispatch('change', {
    matches: () => true, dataset: {filePath:path}, checked,
  });
  assert.equal(page.getElementById('launch').disabled, true);
  choose('Adder/Adder.v', true);
  assert.equal(page.getElementById('dut-name').value, 'Adder');
  assert.match(page.getElementById('file-gate-status').textContent, /Verification Needs/);
  choose('Adder/needs.txt', true);
  assert.equal(page.getElementById('launch').disabled, true);
  page.getElementById('selected-files-table').dispatch('change', {dataset:{fileCategory:'needs.txt'},value:'requirement'});
  await page.checkPreview();
  assert.doesNotMatch(page.getElementById('launch-readiness').textContent, /Missing/);
  choose('Adder/Adder.v', false);
  assert.equal(page.getElementById('launch').disabled, true);
  assert.match(page.getElementById('launch-readiness').textContent, /Main RTL/);
  choose('Adder/Adder.v', true);
  await page.checkPreview();
});

test('switching the source root clears the previous DUT and selected files', async () => {
  const page = launchPage();
  page.context.api = async () => ({root:{id:'root-2',path:'/other',name:'other'},path:'',dirs:[],files:[]});
  page.getElementById('source-root').value = 'root-2';
  await page.getElementById('source-root').onchange();
  assert.equal(page.evaluate('state.selectedPath'), null);
  assert.equal(page.evaluate('state.selectedFiles.size'), 0);
  assert.equal(page.getElementById('dut-name').value, '');
  assert.equal(page.getElementById('launch').disabled, true);
  assert.match(page.getElementById('launch-readiness').textContent, /select a DUT directory/);
  assert.doesNotMatch(page.getElementById('result').textContent, /split/);
});

test('invalid advanced settings appear in the visible readiness reminder', () => {
  const page = launchPage();
  page.getElementById('workflow-settings').value = '[]';
  page.evaluate('updatePreview()');
  assert.equal(page.getElementById('launch').disabled, true);
  assert.match(page.getElementById('launch-readiness').textContent, /workflow-settings must be a JSON object/);
});


test('default ToffeeUT workflow is selected when the API has no configured default', async () => {
  const page = launchPage();
  page.context.api = async url => ({
    '/api/launch/config': {task_options:['mcp_server','use_skill'], default_args: {}, backend_options: [], launch_modes: [{value:'process',enabled:true}], default_launch_mode:'process'},
    '/api/launch/workflows': {default_workflow:'toffee-ut:ut', workflows:[{workflow:'toffee-ut:ut',inputs:{}}], profiles:['standard']},
    '/api/launch/file-roots': {roots:[]}, '/api/launch/env-preview': {items:[]},
  })[url];
  await page.evaluate('loadDefinitions()');
  assert.equal(page.getElementById('workflow').value,'toffee-ut:ut');
});

test('only required environment keys block launch while inherited values can resolve later', async () => {
  const page = launchPage();
  page.evaluate(`state.environments=[
    {key:'OPENAI_MODEL',mode:'required',value:'',present:'no',source:'environment'},
    {key:'OPENAI_API_KEY',mode:'required',value:'',present:'no',source:'environment'},
    {key:'OPENAI_API_BASE',mode:'required',value:'',present:'no',source:'environment'},
    {key:'ANTHROPIC_AUTH_TOKEN',mode:'reference',value:'$OPENAI_API_KEY',present:'no',source:'config'},
    {key:'CLAUDE_CODE_EFFORT_LEVEL',mode:'literal',value:'max',present:'yes',source:'config'}];renderEnvironmentTable()`);
  const missing = page.evaluate('missingRequirements()');
  assert.equal(missing.filter(item=>item.startsWith('configure environment')).length,1);
  assert.match(missing.at(-1),/OPENAI_MODEL, OPENAI_API_KEY, OPENAI_API_BASE/);
  page.evaluate("state.environments.slice(0,3).forEach(item=>{item.value='operator-value';item.edited=true});updatePreview()");
  assert.equal(page.evaluate('missingRequirements().some(item=>item.startsWith("configure environment"))'),false);
  await page.checkPreview();
});

test('Batch submits one task for each YAML entry and preserves per-YAML fields', async () => {
  const page = launchPage();
  const submitted = [];
  page.context.api = async (url, options) => {
    if(url==='/api/launch/preview'){
      const {dut_name}=JSON.parse(options.body);
      return {effective:{source_digest:'digest-'+dut_name}};
    }
    submitted.push({url, body: options.body});
    page.getElementById('workflow').value='formal:formal';
    return {status: 'ok', task: {task_id: `task-${submitted.length}`, client_id: `run-${submitted.length}`, process_status: 'waiting'}};
  };
  page.evaluate(`byId('config').value='/operator/shared.yaml';byId('output').value='shared';
    byId('master').value='localhost:8700';byId('workspace-base').value='/scratch';state.uploadId='old';
    byId('batch-mode').checked=true;state.batchItems=[
    {root_id:'root-1',source_path:'',path:'a.yaml',source_files:['A.v','A.md'],source_categories:{'A.v':'main_verilog','A.md':'requirement'},fields:{dut_name:'A',task_name:'alpha'}},
    {root_id:'root-1',source_path:'B',path:'b.yaml',source_files:['B.v','B.md'],source_categories:{'B.v':'main_verilog','B.md':'requirement'},fields:{dut_name:'B',task_name:'beta',output:'item',config:'own.yaml',workspace_base:'/b',master:'localhost:8701'}}
  ];`);
  await page.evaluate('launchTask()');
  assert.equal(submitted.length, 2);
  for(const i of [1,2]){
    assert.ok(page.getElementById('batch-queue').innerHTML.includes(
      `href="/task/?task_id=task-${i}&amp;expected_client_id=run-${i}">task-${i} · run-${i}</a>`));
  }
  assert.equal(submitted[0].body.get('dut_name'), 'A');
  assert.deepEqual(submitted.map(item=>item.body.get('source_digest')),['digest-A','digest-B']);
  assert.equal(submitted[0].body.get('task_name'), 'alpha');
  for(const [key, shared, own] of [['output','shared','item'],['config','/operator/shared.yaml','own.yaml'],
    ['workspace_base','/scratch','/b'],['master','localhost:8700','localhost:8701'],['upload_id','','']]){
    assert.equal(submitted[0].body.get(key),shared);
    assert.equal(submitted[1].body.get(key),own);
  }
  assert.equal(submitted[0].body.get('source_files'), '["A.v","A.md"]');
  assert.equal(submitted[1].body.get('dut_name'), 'B');
  assert.equal(submitted[1].body.get('workflow'), 'toffee-ut:ut');
  assert.equal(page.evaluate('state.batchItems.every(item=>item.status===\'success\')'), true);
});


test('YAML fields survive the directory refresh and option defaults', async () => {
  const page = launchPage();
  const root = {id:'external', name:'different', path:'/external'};
  page.context.api = async url => url.includes('apply-yaml') ? {
    source_path:'demo', source_files:['Block.v','README.md'],
    source_categories:{'Block.v':'main_verilog','README.md':'requirement'},
    fields:{dut_name:'Block',task_name:'runBlock',backend:'opencode',launch_mode:'docker',workspace_base:'/work'}
  } : {root,path:'demo',dirs:[],files:[]};
  page.evaluate('byId("source-root").value="external";state.roots=[{id:"external",name:"different",path:"/external"}]');
  await page.evaluate('applyYaml("external","demo/task.yaml")');
  const fields = page.evaluate('launchFields()');
  assert.equal(fields.task_name, 'runBlock');
  assert.equal(fields.dut_name, 'Block');
  assert.equal(fields.launch_mode, 'docker');
  assert.equal(fields.workspace_base, '/work');
});

test('Batch gates on its queue, preserves YAML settings and releases rejected items', async () => {
  const page=launchPage();
  page.evaluate("byId('batch-mode').checked=true;state.selectedFiles.clear();state.selectedPath=null;updatePreview()");
  assert.equal(page.getElementById('launch').disabled,true);
  page.getElementById('browse-files').querySelectorAll=()=>[
    {dataset:{yaml:'true',filePath:'first.yaml'}},{dataset:{yaml:'true',filePath:'second.yaml'}}];
  const attempts=[];
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/preview'){
      const {dut_name}=JSON.parse(options.body);
      return {effective:{source_digest:'digest-'+dut_name}};
    }
    if(url.includes('apply-yaml'))return {source_path:'demo',source_files:['DUT.v'],source_categories:{'DUT.v':'main_verilog'},
      fields:{dut_name:'DUT',backend:'opencode',task_name:JSON.parse(options.body).path}};
    attempts.push(options.body.get('task_name'));
    assert.equal(options.body.get('backend'),'opencode');
    if(attempts.length===1)throw new Error('Needs file missing');
    return {status:'ok',task:{task_id:'task-'+attempts.length,client_id:'run-'+attempts.length}};
  };
  await page.getElementById('add-batch-yaml').onclick();
  assert.equal(page.getElementById('launch').disabled,false);
  assert.doesNotMatch(page.getElementById('launch-readiness').textContent,/Missing/);
  await page.evaluate('launchTask()');
  assert.equal(page.evaluate('state.batchItems[0].status'),'failed');
  assert.equal(page.evaluate('state.batchItems[1].status'),'success');
  assert.equal(page.getElementById('clear-batch').disabled,false);
  await page.evaluate('launchTask()');
  assert.deepEqual(attempts,['first.yaml','second.yaml','first.yaml']);
});


test('a late YAML response cannot replace a new selection under the same root', async () => {
  const page=launchPage();
  let resolveYaml;
  const root={id:'root-1',name:'examples',path:'/repo/examples'};
  page.evaluate("state.roots=[state.currentRoot]");
  page.context.api=async url=>url.includes('apply-yaml')
    ? new Promise(resolve=>{resolveYaml=resolve;}) : {root,path:'New',dirs:[],files:[]};
  const pending=page.evaluate('applyYaml("root-1","Old/launch.yaml")');
  await page.evaluate("browse('New')");
  page.evaluate("selectCurrentDirectory()");
  resolveYaml({source_path:'Old',source_files:[],source_categories:{},fields:{dut_name:'Old'}});
  await pending;
  assert.equal(page.getElementById('dut-name').value,'New');
  assert.equal(page.evaluate('state.selectedPath'),'New');
});


test('changing YAML restores form defaults, retains operator edits and accepts config backends', async () => {
  const page=launchPage();
  const backend=page.getElementById('backend');
  let selected='langchain';
  backend.options=[{value:'langchain'}];
  Object.defineProperty(backend,'value',{get:()=>selected,set:value=>{selected=backend.options.some(o=>o.value===value)?value:'';}});
  page.evaluate(`state.roots=[state.currentRoot];byId('output').value='default-out'`);
  page.context.api=async (url,options)=>url.includes('apply-yaml')?{
    source_path:'demo',source_files:['DUT.v','needs.md','cfg.yaml'],source_categories:{'DUT.v':'main_verilog','needs.md':'requirement','cfg.yaml':'config'},
    fields:JSON.parse(options.body).path==='one.yaml'?{dut_name:'DUT',config:'cfg.yaml',output:'old',task_name:'first',backend:'custom',master:'host'}:{dut_name:'Second'}
  }:{root:{id:'root-1',name:'demo'},path:'demo',dirs:[],files:[]};
  await page.evaluate("applyYaml('root-1','one.yaml')");
  assert.equal(page.evaluate('launchFields().backend'),'custom');
  page.getElementById('browse-files').querySelectorAll=()=>['cfg.yaml','two.yaml'].map(name=>({dataset:{yaml:'true',filePath:'demo/'+name}}));
  assert.equal(page.evaluate('selectedYamlPaths().join()'),'demo/two.yaml');
  page.getElementById('master').value='edited';
  await page.evaluate("applyYaml('root-1','two.yaml')");
  const fields=page.evaluate('launchFields()');
  assert.equal(backend.options.some(option=>option.value==='custom'),false);
  assert.deepEqual([fields.dut_name,fields.config,fields.task_name,fields.backend,fields.output,fields.master],
    ['Second','','','langchain','default-out','edited']);
});

test('changing Multi profile invalidates the preview until the same request is approved', async () => {
  const page=launchPage();
  page.getElementById('agent-mode-multi').checked=true;
  page.evaluate('updateMode()');
  await page.checkPreview();
  const profile=page.getElementById('launch-profile');
  profile.value='alternative';
  profile.dispatch('change',profile);
  await page.checkPreview();
  assert.equal(JSON.parse(page.requests.at(-1).body).launch_profile,'alternative');
  await page.evaluate('launchTask()');
  assert.equal(page.requests.at(-1).body.get('launch_profile'),'alternative');
});

test('Batch keeps parse failures, reloads corrections and allows a fresh queue', async () => {
  const page=launchPage();
  page.evaluate("byId('batch-mode').checked=true");
  page.getElementById('browse-files').querySelectorAll=()=>['bad','one','broken','two'].map(filePath=>({dataset:{yaml:'true',filePath}}));
  const started=[];
  let fixed=false;
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/preview'){
      const {dut_name}=JSON.parse(options.body);
      return {effective:{source_digest:'digest-'+dut_name}};
    }
    if(url.includes('apply-yaml')){
      const path=JSON.parse(options.body).path;
      if(!fixed&&['bad','broken'].includes(path))throw new Error('missing source '+path);
      return {status:'ok',fields:{dut_name:path+(fixed?'Fixed':'')},source_files:[],source_categories:{}};
    }
    started.push(options.body.get('dut_name'));
    return {task:{task_id:'task-'+started.length,client_id:'run-'+started.length}};
  };
  await page.getElementById('add-batch-yaml').onclick();
  assert.equal(page.evaluate('state.batchItems.map(x=>x.status).join()'),'failed,queued,failed,queued');
  assert.match(page.getElementById('batch-queue').innerHTML,/missing source broken/);
  await page.evaluate('launchTask()');
  fixed=true;
  await page.evaluate('launchTask()');
  assert.deepEqual(started,['one','two','badFixed','brokenFixed']);
  assert.equal(page.getElementById('clear-batch').disabled,false);
  page.getElementById('clear-batch').onclick();
  assert.equal(page.evaluate('state.batchItems.length'),0);
  await page.getElementById('add-batch-yaml').onclick();
  assert.equal(page.evaluate('state.batchItems.length'),4);
});


test('a late preview cannot approve a superseded request or unlock a rejected one', async () => {
  const page=launchPage();
  const pending=[];
  page.context.setTimeout=fn=>pending.push(fn);
  let resolve;
  page.context.api=()=>new Promise(done=>{resolve=done;});
  page.evaluate('updatePreview()');
  const stale=pending.pop()();
  page.getElementById('task-name').value='task-1';
  page.evaluate('updatePreview()');
  page.context.api=async()=>{throw new Error('invalid task name');};
  await pending.pop()();
  resolve({command:'stale command'});
  await stale;
  assert.equal(page.getElementById('launch').disabled,true);
  assert.equal(page.getElementById('launch-preview').textContent,'invalid task name');
});

test('a selected business configuration is not counted as a launch manifest', () => {
  const page=launchPage();
  page.getElementById('browse-files').querySelectorAll=()=>['config.yaml','task.yaml'].map(filePath=>({dataset:{yaml:'true',filePath}}));
  for(const config of ['config.yaml','/repo/examples/config.yaml']){
    page.getElementById('config').value=config;
    assert.equal(page.evaluate('selectedYamlPaths().join()'),'task.yaml');
  }
});


test('the workflow declares file requirements independently of its help text', async () => {
  const page = launchPage();
  page.evaluate(`state.selectedFiles=new Map([['notes.txt',{category:'misc'}]]);
    state.workflows.push({workflow:'notes:read',required_source_categories:[]});
    byId('workflow').value='notes:read';updatePreview()`);
  await page.checkPreview();
  page.evaluate(`state.workflows[0].launch_source_help='Tag inputs';byId('workflow').value='toffee-ut:ut';updatePreview()`);
  assert.match(page.getElementById('file-gate-status').textContent,/Main RTL.*Verification Needs/);
});

test('the current workflow, mode, profile and selected config determine backend choices', async () => {
  const page=launchPage('langchain'), backend=page.getElementById('backend');
  const scopes=[];
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/preview')return {command:JSON.parse(options.body).backend};
    assert.equal(url,'/api/launch/backends');
    const fields=JSON.parse(options.body);
    scopes.push(fields);
    assert.equal('env' in fields||'master' in fields||'launch_options' in fields,false);
    const value=fields.config?'from_file':fields.workflow==='other:flow'?'from_workflow':fields.launch_profile;
    return {backend_options:[{value},{value:'opencode'}]};
  };
  page.getElementById('agent-mode-multi').checked=true;
  page.evaluate('updateMode()');
  assert.equal(backend.disabled,true);
  await page.checkPreview();
  assert.deepEqual(backend.options.map(option=>option.value),['','standard','opencode']);
  assert.equal(backend.value,'');
  backend.value='opencode';
  const profile=page.getElementById('launch-profile');
  profile.value='alternate';profile.dispatch('change',profile);
  await page.checkPreview();
  assert.equal(backend.value,'opencode');
  assert.equal(backend.options[1].value,'alternate');
  page.evaluate("byId('workflow').value='other:flow';updateInputs()");
  await page.checkPreview();
  assert.equal(backend.options[1].value,'from_workflow');
  page.evaluate("state.selectedFiles.set('cfg.yaml',{category:'config'});byId('config').value='cfg.yaml';updatePreview()");
  await page.checkPreview();
  assert.equal(backend.options[1].value,'from_file');
  assert.equal(scopes.at(-1).source_root,'root-1');
  assert.equal(JSON.parse(scopes.at(-1).source_categories)['cfg.yaml'],'config');
  backend.value='from_file';
  page.evaluate("byId('task-name').value='run';updatePreview()");
  await page.checkPreview();
  assert.equal(scopes.length,4);
  assert.equal(page.getElementById('launch-preview').textContent,'from_file');
});

test('out-of-order backend replies cannot replace newer choices or approve an invalid config', async () => {
  const page=launchPage('opencode'), backend=page.getElementById('backend');
  let resolve;
  page.context.api=()=>new Promise(done=>{resolve=done;});
  page.evaluate("byId('config').value='/configs/old';updatePreview()");
  const stale=page.tick();
  page.evaluate("byId('config').value='/configs/bad';updatePreview()");
  page.context.api=async()=>{throw new Error('invalid task configuration');};
  await page.tick();
  assert.equal(page.getElementById('launch').disabled,true);
  assert.match(page.getElementById('launch-preview').textContent,/invalid task configuration/);
  page.evaluate("byId('config').value='/configs/new';updatePreview()");
  page.context.api=async url=>url==='/api/launch/backends'?{backend_options:[{value:'new'}]}:{command:'new'};
  await page.checkPreview();
  resolve({backend_options:[{value:'stale'}]});
  await stale;
  assert.deepEqual(backend.options.map(option=>option.value),['','new']);
  assert.equal(page.getElementById('launch-preview').textContent,'new');
});

test('manifest backends survive refresh and an unknown explicit choice cannot silently fall back', async () => {
  const page=launchPage('langchain');
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/backends')return {backend_options:[{value:'fixture'}]};
    const request=JSON.parse(options.body);
    if(request.backend==='unknown')throw new Error('Unknown backend');
    return {command:request.backend};
  };
  page.evaluate("applyYamlFields({config:'profile.yaml',backend:'fixture'})");
  await page.checkPreview();
  assert.equal(page.getElementById('backend').value,'fixture');
  assert.equal(page.getElementById('launch-preview').textContent,'fixture');
  page.evaluate("resetYamlFields();applyYamlFields({config:'other.yaml',backend:'unknown'})");
  await page.tick();
  await page.tick();
  assert.equal(page.getElementById('launch').disabled,true);
  assert.equal(page.getElementById('launch-preview').textContent,'Unknown backend');
});


test('Launch suggests only filename suffixes declared by the active workflow', () => {
  const page=launchPage();
  page.evaluate('state.selectedFiles.clear()');
  assert.equal(page.evaluate("automaticFileCategory('Gate.SV')"),'misc');
  assert.equal(page.evaluate("automaticFileCategory('Gate.sv')"),'main_verilog');
  assert.equal(page.evaluate("automaticFileCategory('inputs.YAML')"),'config');
});

test('Switching workflows recomputes roles and submits only the new preparation fields and artifacts', () => {
  const page=launchPage(), get=page.getElementById;
  page.evaluate(`state.workflows.push({workflow:'custom:build',source_categories:{hdl:'Design',misc:'Other Source'},
    source_suffixes:{hdl:['.v']},required_source_categories:['hdl'],inputs:{'in/data':'Prior design'},
    preparation_schema:{properties:{count:{type:'integer'},check:{type:'boolean'}}}});
    byId('workflow-settings').value='{"obsolete":true}';byId('preparation').value='{"old":2}';
    byId('inputs').value='{"previous":{}}';byId('workflow').value='custom:build';byId('workflow').onchange()`);
  assert.deepEqual(JSON.parse(page.evaluate('sourceFields().source_categories')),{'DUT.v':'hdl','README.md':'misc'});
  assert.match(get('workflow-fields').innerHTML,/Prior design/);
  assert.equal(get('workflow-settings').value,'{}');
  for(const [option,kind,value] of [['count','integer','3'],['check','boolean','false']])
    get('workflow-fields').dispatch('input',{dataset:{option,kind},value});
  for(const [key,value] of Object.entries({task_id:'task-3',client_id:'exact',path:'out/data'}))
    get('workflow-fields').dispatch('input',{dataset:{artifact:'in/data',key},value});
  const fields=page.evaluate('launchFields()');
  assert.deepEqual(JSON.parse(fields.preparation),{count:3,check:false});
  assert.deepEqual(JSON.parse(fields.inputs),{'in/data':{task_id:'task-3',client_id:'exact',path:'out/data'}});
  get('workflow').value='toffee-ut:ut';
  get('workflow').onchange();
  assert.equal(get('inputs').value,'{}');
  assert.equal(get('preparation').value,'{}');
  assert.deepEqual(JSON.parse(page.evaluate('sourceFields().source_categories')),{'DUT.v':'main_verilog','README.md':'requirement'});
});

test('Mixed YAML batch keeps its own mode, workflow and options across form changes', async () => {
  const page=launchPage('langchain');
  page.evaluate(`byId('batch-mode').checked=true;byId('launch-mode').value='docker';
    byId('workflow-settings').value='{"skill.enabled":false}';byId('preparation').value='{"old":1}';
    state.backendScope=null;state.batchItems=[
      {root_id:'root-1',source_path:'a',path:'one.yaml',source_files:['d.v'],source_categories:{'d.v':'main_verilog'},
       fields:{workflow:'formal:formal',agent_mode:'multi',dut_name:'D'}},
      {root_id:'root-1',source_path:'b',path:'two.yaml',source_files:['b.v'],source_categories:{'b.v':'main_verilog'},
       fields:{agent_mode:'single',dut_name:'B',backend:'custom'}}];updatePreview()`);
  assert.equal(page.getElementById('launch').disabled,false);
  await page.evaluate('launchTask()');
  const [first,second]=page.requests.filter(item=>item.url==='/api/launch/start').map(item=>item.body);
  assert.equal(first.get('workflow'),'formal:formal');
  assert.equal(first.get('launch_mode'),'process');
  assert.equal(first.get('backend'),'');
  assert.equal(first.get('workflow_settings'),'{}');
  assert.equal(first.get('preparation'),'{}');
  assert.equal(second.get('launch_mode'),'docker');
  assert.equal(second.get('backend'),'custom');
  assert.equal(second.get('launch_profile'),'');
  assert.equal(second.get('preparation'),'{"old":1}');
});

test('YAML mode and workflow reset to the pre-import form and unsupported roles stay visible', () => {
  const page=launchPage();
  page.evaluate(`state.workflows.push({workflow:'demo:test',source_categories:{misc:'Other Source'},required_source_categories:[]});
    byId('launch-mode').value='docker';applyYamlFields({agent_mode:'multi',workflow:'demo:test'})`);
  assert.equal(page.evaluate('selectedAgentMode()'),'multi');
  page.getElementById('selected-toggle').onclick();
  assert.match(page.getElementById('selected-files-table').innerHTML,/Unsupported role/);
  assert.ok(page.evaluate('missingRequirements()').includes('correct unsupported file roles'));
  page.evaluate('resetYamlFields()');
  assert.equal(page.evaluate('selectedAgentMode()'),'single');
  assert.equal(page.getElementById('launch-mode').value,'docker');
  assert.equal(page.getElementById('workflow').value,'toffee-ut:ut');
});


test('changing Output or DUT refreshes the same file selectors used by preview', async () => {
  const page=launchPage('langchain');
  page.evaluate("byId('output').value='custom';updatePreview()");
  await page.checkPreview();
  page.evaluate("byId('dut-name').value='Second';updatePreview()");
  await page.checkPreview();
  const scopes=page.requests.filter(row=>row.url==='/api/launch/backends').map(row=>JSON.parse(row.body));
  assert.deepEqual(scopes.map(fields=>[fields.output,fields.dut_name]),[['custom','Adder'],['custom','Second']]);
});

test('lost launch receipt retries the same submission, acknowledged launches get a new key', async () => {
  const page=launchPage(), keys=[];
  page.getElementById('task-name').value='First';
  page.getElementById('output').value='my-output';
  const api=page.context.api;
  page.context.api=async (path,opts)=>{
    if(path==='/api/launch/start'){
      keys.push(opts.body.get('submission_key'));
      if(keys.length===1)throw new TypeError('Connection lost');
      if(keys.length===2)return {task:{task_id:'task-1'}};
    }
    return api(path,opts);
  };
  await page.submit();
  assert.match(page.getElementById('result').textContent,/Connection lost/);
  assert.equal(page.getElementById('launch-label').textContent,'Retry submission');
  assert.equal(page.getElementById('launch').disabled,false);
  await page.evaluate('launchTask()');
  assert.match(page.getElementById('result').textContent,/Missing task receipt/);
  await page.evaluate('launchTask()');
  page.evaluate('updatePreview()');
  await page.evaluate('launchTask()');
  assert.equal(keys.length,3);
  assert.equal(page.getElementById('launch').disabled,true);
  assert.equal(page.getElementById('open-task').href,'/task/?task_id=task-1&expected_client_id=run-1');
  page.getElementById('create-another').onclick();
  assert.equal(page.getElementById('task-name').value,'');
  assert.equal(page.getElementById('output').value,'my-output');
  assert.equal(page.getElementById('launch-draft').hidden,false);
  assert.equal(page.getElementById('task-details').hidden,true);
  assert.deepEqual(JSON.parse(page.evaluate('sourceFields().source_files')),['DUT.v','README.md']);
  await page.submit();
  assert.equal(keys.length,4);
  assert.match(keys[0],/^[a-f0-9]{32}$/);
  assert.equal(keys[0],keys[1]);
  assert.equal(keys[1],keys[2]);
  assert.notEqual(keys[2],keys[3]);
});

test('Batch never resubmits an admitted execution that has already failed', async () => {
  const page=launchPage(), attempts=[];
  page.evaluate(`byId('batch-mode').checked=true;state.batchItems=[{
    root_id:'root-1',source_path:'A',path:'A.yaml',source_files:['A.v'],
    source_categories:{'A.v':'main_verilog'},fields:{dut_name:'A'}}]`);
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/preview')return {effective:{source_digest:'digest-A'}};
    attempts.push(options.body.get('submission_key'));
    return {status:'failed',task:{task_id:'task-1',client_id:'run-1',error:'Preparation failed'}};
  };
  await page.evaluate('launchTask()');
  assert.match(page.getElementById('batch-queue').innerHTML,/expected_client_id=run-1.*Preparation failed/);
  await page.evaluate('launchTask()');
  assert.equal(attempts.length,1);
  assert.match(page.getElementById('result').textContent,/Preparation failed/);
});

test('Batch reconciles a missing receipt from its reviewed fields without rereading changed YAML', async () => {
  const page=launchPage(), attempts=[];
  page.evaluate(`byId('batch-mode').checked=true;state.batchItems=['A','B'].map(name=>({
    root_id:'root-1',source_path:name,path:name+'.yaml',source_files:[name+'.v'],
    source_categories:{[name+'.v']:'main_verilog'},fields:{dut_name:name}}));updatePreview()`);
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/preview'){
      const {dut_name}=JSON.parse(options.body);
      return {effective:{source_digest:'digest-'+dut_name}};
    }
    assert.equal(url,'/api/launch/start');
    attempts.push(Object.fromEntries(options.body.entries()));
    if(attempts.length===1)throw new TypeError('Connection lost');
    return {status:'ok',task:{task_id:'task-'+attempts.length,client_id:'run-'+attempts.length}};
  };
  await page.evaluate('launchTask()');
  assert.equal(page.evaluate('state.batchItems[0].status'),'failed');
  page.getElementById('output').value='a different choice';
  await page.evaluate('launchTask()');
  assert.equal(page.evaluate('state.batchItems.every(item=>item.status==="success")'),true);
  assert.equal(attempts.length,3);
  assert.deepEqual(attempts[2],attempts[0]);
  assert.notEqual(attempts[0].submission_key,attempts[1].submission_key);
});

test('a rejected Launch request requires a fresh preview before a new submission', async () => {
  const page=launchPage(), api=page.context.api;
  page.context.api=async (url,options)=>{
    if(url==='/api/launch/start')throw Object.assign(new Error('Choose a different source'),{status:400});
    return api(url,options);
  };
  await page.submit();
  assert.match(page.getElementById('result').textContent,/Choose a different source/);
  assert.equal(page.evaluate('state.pendingLaunch'),undefined);
  assert.equal(page.getElementById('launch').disabled,true);
  await page.checkPreview();
});

test('Explicit model permission follows mixed-workflow Batch items',async()=>{
  const page=launchPage();
  page.getElementById('agent-model-enabled').value='false';
  page.evaluate(`byId('batch-mode').checked=true;
    state.batchItems=['formal:formal','toffee-ut:ut'].map((workflow,i)=>({
      root_id:'root-1',source_path:'a',path:i+'.yaml',source_files:['d.v'],
      source_categories:{'d.v':'main_verilog'},fields:{workflow,dut_name:'D',
      ...(i?{workflow_settings:'{"skill.enabled":false}'}:{})}}));updatePreview()`);
  await page.evaluate('launchTask()');
  const submitted=page.requests.filter(item=>item.url==='/api/launch/start');
  assert.equal(submitted.length,2);
  assert.deepEqual(JSON.parse(submitted[0].body.get('workflow_settings')),{'runtime_options.agent_model_enabled':false});
  assert.deepEqual(JSON.parse(submitted[1].body.get('workflow_settings')),{
    'runtime_options.agent_model_enabled':false,'skill.enabled':false});
});
