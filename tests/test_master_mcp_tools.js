/** Verify manual Launch settings and form submissions preserve operator choices. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/static/share/launch.js'), 'utf8');

/** Run the production form with minimal DOM controls and captured HTTP submissions. */
function launchPage(backend = 'blank', disabled = false) {
  const elements = new Map(), fields = new Map(), requests = [];
  const getElementById = id => {
    if (!elements.has(id)) {
      const element = {id, value: '', textContent: '', disabled: false, options: [], files: [], classList: {toggle() {}},
        append(option) { this.options.push(option); },
        listeners: {},
        addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
        dispatch(type, target) { for (const handler of this.listeners[type] || []) handler({target}); },
        closest() { return {hidden: false}; },
        querySelectorAll() { return []; },
        replaceChildren() { this.options = []; this.value = ''; }};
      let markup = '';
      Object.defineProperty(element, 'innerHTML', {
        get() { return markup; },
        set(value) {
          markup = value;
          if (id !== 'dynamic-launch-settings') return;
          fields.clear();
          for (const [, tag, attributes, content] of value.matchAll(/<(input|textarea)\b([^>]*data-launch-key="[^"]+"[^>]*)>([^<]*)/g)) {
            fields.set(attributes.match(/data-launch-key="([^"]+)"/)[1], {
              dataset: {launchKey: attributes.match(/data-launch-key="([^"]+)"/)[1],
                launchType: attributes.match(/data-launch-type="([^"]+)"/)[1]},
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
  const context = vm.createContext({console, FormData, setTimeout:()=>0, clearTimeout:()=>{},
    fetch: () => new Promise(() => {}),
    document: {getElementById, querySelector: () => getElementById(getElementById('agent-mode-multi').checked ? 'agent-mode-multi' : 'agent-mode'),
      querySelectorAll: selector => selector.includes('agent-mode')
        ? [getElementById('agent-mode'), getElementById('agent-mode-multi')] : [...fields.values()],
      createElement: () => ({dataset: {}, append() {}, setAttribute() {}}), createTextNode: text => text},
  });
  vm.runInContext(script, context);
  const evaluate = code => vm.runInContext(code, context);
  context.api = async (url, options) => {
    requests.push({url, body: options.body});
    return {status: 'ok', task: {task_id: 'task-1', process_status: 'waiting'}};
  };
  for (const [key, value] of Object.entries({'backend': backend, 'source-root': 'root-1',
    'agent-mode': 'single', 'workflow': 'toffee-ut:ut', 'dut-name': 'Adder', 'launch-mode': 'process', 'launch-profile':'standard'})) getElementById(key).value = value;
  getElementById('agent-mode-multi').value='multi';getElementById('agent-mode-multi').checked=false;
  evaluate(`state.selectedPath = ''; state.currentRoot={id:'root-1',name:'examples',path:'/repo/examples'}; state.selectedRoot=state.currentRoot; state.selectedFiles=new Map([['DUT.v',{path:'DUT.v',name:'DUT.v',size:20,category:'main_verilog'}],['README.md',{path:'README.md',name:'README.md',size:30,category:'requirement'}]]); state.environments=[]; renderDynamicLaunchSettings({mcp_server:true,mcp_server_no_file_tools:${disabled}});`);
  return {evaluate, fields, getElementById, requests, context};
}

for (const backend of ['codex', 'opencode', 'claude', 'langchain', 'blank']) {
  for (const disabled of [false, true]) {
    test(`${backend} preserves the MCP file-tool choice ${disabled} through submission`, async () => {
      const page = launchPage(backend, disabled);
      assert.equal(page.fields.get('mcp_server_no_file_tools').checked, disabled);
      for (const choice of [!disabled, disabled]) {
        page.fields.get('mcp_server_no_file_tools').checked = choice;
        await page.evaluate('launchTask()');
        const request = page.requests.at(-1);
        assert.equal(request.url, '/api/launch/start');
        assert.equal(request.body.get('backend'), backend);
        const options = JSON.parse(request.body.get('launch_options'));
        assert.equal(options.mcp_server, true);
        assert.equal(options.mcp_server_no_file_tools, choice);
      }
    });
  }
}

test('disabling MCP and leaving a stage unset survive serialization', async () => {
  const page = launchPage();
  page.evaluate('renderDynamicLaunchSettings({mcp_server:false,force_stage_index:null})');
  await page.evaluate('launchTask()');
  let options = JSON.parse(page.requests.at(-1).body.get('launch_options'));
  assert.equal(options.mcp_server, false);
  assert.equal(options.force_stage_index, null);
  page.fields.get('force_stage_index').value = '0';
  await page.evaluate('launchTask()');
  options = JSON.parse(page.requests.at(-1).body.get('launch_options'));
  assert.equal(options.force_stage_index, 0);
});

test('workflow, mode and configuration remain separate submission choices', async () => {
  const page = launchPage();
  page.getElementById('agent-mode-multi').checked = true;
  page.getElementById('workflow').value = 'formal:formal';
  page.getElementById('config').value = '/configs/operator.yaml';
  page.getElementById('launch-mode').options = [{value: 'process', dataset: {enabled: 'true'}}, {value: 'docker', dataset: {enabled: 'true'}}];
  page.getElementById('launch-mode').value = 'docker';
  page.evaluate('updateMode()');
  assert.equal(page.getElementById('launch-mode').value, 'process');
  assert.equal(page.getElementById('launch-mode').options[1].disabled, true);
  await page.evaluate('launchTask()');
  assert.ok(page.requests.length, page.getElementById('result').textContent);
  const body = page.requests.at(-1).body;
  assert.equal(body.get('agent_mode'), 'multi');
  assert.equal(body.get('workflow'), 'formal:formal');
  assert.equal(body.get('config'), '/configs/operator.yaml');
  page.getElementById('agent-mode-multi').checked = false;
  page.evaluate('updateMode()');
  assert.equal(page.getElementById('launch-mode').options[1].disabled, false);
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
      '/api/launch/config': {default_args: {backend},
        backend_options: [{value: 'blank'}, {value: 'opencode'}],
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


test('individual file choices and tag edits update launch readiness immediately', () => {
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
  assert.equal(page.getElementById('launch').disabled, false);
  assert.doesNotMatch(page.getElementById('launch-readiness').textContent, /Missing/);
  choose('Adder/Adder.v', false);
  assert.equal(page.getElementById('launch').disabled, true);
  assert.match(page.getElementById('launch-readiness').textContent, /Main RTL/);
  choose('Adder/Adder.v', true);
  assert.equal(page.getElementById('launch').disabled, false);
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
    '/api/launch/config': {default_args: {}, backend_options: [], launch_modes: [{value:'process',enabled:true}], default_launch_mode:'process'},
    '/api/launch/workflows': {default_workflow:'toffee-ut:ut', workflows:[{workflow:'toffee-ut:ut',inputs:{}}], profiles:['standard']},
    '/api/launch/file-roots': {roots:[]}, '/api/launch/env-preview': {items:[]},
  })[url];
  await page.evaluate('loadDefinitions()');
  assert.equal(page.getElementById('workflow').value,'toffee-ut:ut');
});

test('only required environment keys block launch while inherited values can resolve later', () => {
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
  assert.equal(page.getElementById('launch').disabled,false);
});

test('Batch submits one task for each YAML entry and preserves per-YAML fields', async () => {
  const page = launchPage();
  const submitted = [];
  page.context.api = async (url, options) => {
    submitted.push({url, body: options.body});
    return {status: 'ok', task: {task_id: `task-${submitted.length}`, process_status: 'waiting'}};
  };
  page.evaluate(`byId('batch-mode').checked=true;state.batchItems=[
    {root_id:'root-1',source_path:'',path:'a.yaml',source_files:['A.v','A.md'],source_categories:{'A.v':'main_verilog','A.md':'requirement'},fields:{dut_name:'A',task_name:'alpha'}},
    {root_id:'root-1',source_path:'B',path:'b.yaml',source_files:['B.v','B.md'],source_categories:{'B.v':'main_verilog','B.md':'requirement'},fields:{dut_name:'B',task_name:'beta'}}
  ];`);
  await page.evaluate('launchTask()');
  assert.equal(submitted.length, 2);
  assert.equal(submitted[0].body.get('dut_name'), 'A');
  assert.equal(submitted[0].body.get('task_name'), 'alpha');
  assert.equal(submitted[0].body.get('source_files'), '["A.v","A.md"]');
  assert.equal(submitted[1].body.get('dut_name'), 'B');
  assert.equal(page.evaluate('state.batchItems.every(item=>item.status===\'success\')'), true);
});
