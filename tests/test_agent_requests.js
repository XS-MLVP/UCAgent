/** Exercise Agent page requests against the ordinary command API. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('ucagent/interfaces/server/templates/agent.html', 'utf8');
const functions = [
  source.slice(source.indexOf('function _withSubWorkspaceParam('), source.indexOf('function _cmdApiPathPrefix(')),
  source.slice(source.indexOf('async function apiFetch('), source.indexOf('/* ── status ── */')),
  source.slice(source.indexOf('async function doUpload('), source.indexOf('/* ── ANSI helpers ── */')),
].join('\n');

function page(fetch, extra = {}) {
  const context = vm.createContext({URL, FormData, fetch, _subWorkspace: 'subs/one',
    window: {location: {origin: 'http://localhost'}}, ...extra});
  vm.runInContext(source.slice(source.indexOf('/* ── helpers ── */'), source.indexOf('function qs(s)')), context);
  vm.runInContext(functions, context);
  return context;
}

test('commands and edits retain body, headers and selected workspace without extra requests', async () => {
  const requests = [];
  const context = page(async (url, options) => {
    requests.push({url, options});
    return {ok: true, json: async () => ({status: 'success', data: 'accepted'})};
  });
  for (const endpoint of ['/api/cmd', '/api/file/edit']) {
    const result = await vm.runInContext('apiFetch(' + JSON.stringify(endpoint) + ', {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"})', context);
    assert.equal(result.data, 'accepted');
  }
  assert.equal(requests.length, 2);
  assert.equal(requests[0].url, '/api/cmd?sub_workspace=subs%2Fone');
  assert.equal(requests[1].url, '/api/file/edit?sub_workspace=subs%2Fone');
  for (const {options} of requests) {
    assert.equal(options.method, 'POST');
    assert.equal(options.body, '{}');
    assert.equal(options.headers['Content-Type'], 'application/json');
  }
});

test('ordinary API errors preserve the code and corrective action', async () => {
  const context = page(async () => ({ok: false, json: async () => ({status: 'error',
    error: {code: 'stale_revision', message: 'Stage changed'}, detail: {next_action: 'Refresh stages'}})}));
  await assert.rejects(vm.runInContext('apiFetch("/api/stages/update", {method:"POST"})', context),
    error => error.code === 'stale_revision' && error.message === 'Stage changed Refresh stages');
});

test('uploads send multipart data to the selected directory and refresh files', async () => {
  const requests = [];
  const elements = {'#upload-do-btn': {}, '#upload-list': {innerHTML: ''}};
  let refreshed = false;
  const context = page(async (url, options) => {requests.push({url, options}); return {ok: true};}, {
    _curPath: 'out/reports', _uploadFiles: [new Blob(['evidence'])],
    qs: selector => elements[selector], refreshFiles: () => {refreshed = true;},
  });
  await vm.runInContext('doUpload()', context);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/file/upload?path=out%2Freports&sub_workspace=subs%2Fone');
  assert.equal(requests[0].options.method, 'POST');
  assert.equal(await requests[0].options.body.get('file').text(), 'evidence');
  assert.equal(elements['#upload-do-btn'].disabled, false);
  assert.match(elements['#upload-list'].innerHTML, /1 uploaded/);
  assert.equal(refreshed, true);
});


test('terminal links preserve task execution, task and agent proxy mounts', () => {
  const context = vm.createContext({window: {location: {}}, _relaunchTaskId: ''});
  vm.runInContext(source.slice(source.indexOf('function _taskProxyBase('), source.indexOf('async function fetchServerInfo(')), context);
  for (const base of ['/task/task-1/execution/current', '/task/task-1', '/agent/a%20b']) {
    context.window.location.pathname = base + '/cmd/';
    assert.equal(context._proxyTerminalUrl('web_console'), base + '/web-console/');
    assert.equal(context._proxyTerminalUrl('terminal_api'), base + '/terminal/');
  }
  context.window.location.pathname = '/';
  assert.equal(context._proxyTerminalUrl('web_console'), null);
});

/** Execute the actual panel, selection and submit handlers with controlled responses. */
function agentPanels(apiFetch) {
  const elements = {};
  const context = vm.createContext({
    window: {}, _subWorkspace: '', _selectedStages: new Set(), _stageActionBusy: false,
    document: {querySelectorAll: () => []}, qs: id => elements[id] ??= {style: {}},
    apiFetch, esc: String, _isStageCollapsed: () => false, fetchStatus: async () => {},
    UCAgentStageView: {renderStage: () => 'Verify'}, showErr: message => {context.error = message;},
  });
  const slice = (a, b) => source.slice(source.indexOf(a), source.indexOf(b, source.indexOf(a)));
  vm.runInContext([
    slice('/* ── helpers ── */', 'function qs(s)'),
    slice('function _selectedStageIndexes()', 'function _stageTaskPayload('),
    slice('async function fetchMission()', 'function getOutcomeShowCount()'),
    slice('async function fetchTools()', 'async function _syncConsoleWorkspace()'),
  ].join('\n'), context);
  return context;
}

for (const failed of [false, true]) {
  test('late tool ' + (failed ? 'error' : 'data') + ' cannot overwrite a newer render', async () => {
    const pending = [];
    const ctx = agentPanels(() => new Promise((resolve, reject) => pending.push({resolve, reject})));
    const older = ctx.fetchTools();
    const newer = ctx.fetchTools();
    pending[1].resolve({data: [{name: 'latest'}]});
    await newer;
    if (failed) pending[0].reject(Error('old error'));
    else pending[0].resolve({data: [{name: 'old'}]});
    await older;
    assert.match(ctx.qs('#tools-list').innerHTML, /latest/);
    assert.notEqual(ctx.qs('#tools-list').textContent, '(unavailable)');
  });
}

test('stage updates use the displayed revision and invalidate selections on refresh', async () => {
  const requests = [];
  let revision = 5;
  const ctx = agentPanels(async (path, opts) => {
    requests.push({path, opts});
    return {data: {control_revision: revision, client_id: 'run-A',
      stages: [{index: 1, can_edit_flags: true}]}};
  });
  await ctx.fetchMission();
  ctx.toggleStageSelection(1, true);
  await ctx.fetchMission();
  assert.deepEqual([...ctx._selectedStages], [1]);
  revision = 6;
  await ctx._postStageUpdate({indices: [1], skip: true});
  assert.equal(requests.some(req => req.path === '/api/stages/state'), false);
  const update = requests.find(req => req.opts?.method === 'POST');
  assert.equal(JSON.parse(update.opts.body).expected_revision, 5);
  assert.match(update.path, /expected_client_id=run-A/);
  assert.equal(ctx._selectedStages.size, 0);
  ctx.toggleStageSelection(1, true);
  revision++;
  await ctx.fetchMission();
  assert.equal(ctx._selectedStages.size, 0);
});

test('a workspace switch stops an upload batch before sending another file', async () => {
  const urls = [];
  const button = {}, list = {innerHTML: ''};
  const ctx = page(async url => {
    urls.push(url);
    vm.runInContext('_subWorkspace="other"; _panelRequests=new Map()', ctx);
    return {ok: true};
  }, {_curPath:'in', _uploadFiles:[new Blob(['first']), new Blob(['second'])],
      qs: id => id==='#upload-do-btn'?button:list, refreshFiles: () => assert.fail('stale refresh')});
  await ctx.doUpload();
  assert.deepEqual(urls, ['/api/file/upload?path=in&sub_workspace=subs%2Fone']);
  assert.equal(list.innerHTML, '');
});

test('automatic polls finish on a slow link and do not block a newly selected workspace', async () => {
  const ctx = agentPanels(() => {});
  const pending = [];
  const load = () => new Promise(done => pending.push(done));
  const first = ctx._pollPanel(load);
  await ctx._pollPanel(load);
  assert.equal(pending.length, 1);
  vm.runInContext('_panelRequests=new Map()',ctx);
  const second = ctx._pollPanel(load);
  assert.equal(pending.length, 2);
  pending[0]();
  await first;
  await ctx._pollPanel(load);
  assert.equal(pending.length, 2);
  pending[1]();
  await second;
  const third = ctx._pollPanel(load);
  assert.equal(pending.length, 3);
  pending[2]();
  await third;
});

test('command confirmation and pause stay bound to the displayed execution', async () => {
  const paths = [];
  const ctx = agentPanels(async (path, options) => {
    paths.push([path,JSON.parse(options.body)]);
    if(paths.length===1){
      vm.runInContext('_runtimeClient="next"',ctx);
      throw Object.assign(new Error('Confirm'),{code:'confirmation_required'});
    }
  });
  ctx.document.documentElement={dataset:{role:'single'}};
  ctx.window.confirm=()=>true;
  Object.assign(ctx,{_commandForConsoleMode:value=>value, _commandSession:'session',
    _focusRuntimeCmdInputSoon:()=>{}, _cmdHistory:[], _setRuntimeBusy:()=>{}});
  ctx.qs('#runtime-cmd-input').value='quit';
  const start = source.indexOf('async function sendRuntimeCmd()');
  vm.runInContext(source.slice(start,source.indexOf('/* ── console panel ── */',start)),ctx);
  vm.runInContext('_runtimeClient="original"',ctx);
  await ctx.sendRuntimeCmd();
  assert.deepEqual(paths.map(([path])=>path),Array(2).fill('/api/cmd?expected_client_id=original'));
  assert.deepEqual(paths.map(([,body])=>body.confirmed),[false,true]);
  await ctx.sendRuntimeInterrupt();
  assert.equal(paths[2][1].expected_client_id,'next');
});

test('finish is offered only while awaiting verification and stays pinned to that execution', async () => {
  const calls = [];
  const ctx = agentPanels(async (path, options) => calls.push([path, JSON.parse(options.body)]));
  ctx.document.documentElement = {dataset: {role: 'single'}};
  ctx.window.confirm = () => true;
  ctx._commandSession = 'operator';
  vm.runInContext(source.slice(source.indexOf('function renderFinalization('),
    source.indexOf('async function fetchRuntimeStatus()')), ctx);
  vm.runInContext('_runtimeClient="run-1"; renderFinalization({client_id:"run-1"}, _panelRequests)',ctx);
  const button = ctx.qs('#runtime-finish-btn');
  assert.equal(button.hidden, true);
  vm.runInContext('renderFinalization({client_id:"run-1",awaiting_finalization:true}, _panelRequests)',ctx);
  assert.equal(button.hidden, false);
  const finish = button.onclick;
  await finish();
  assert.deepEqual(calls, [['/api/cmd?expected_client_id=run-1',
    {cmd:'shutdown', session_id:'operator', confirmed:true}]]);
  vm.runInContext('_runtimeClient="run-2"',ctx);
  await finish();
  assert.equal(calls.length, 1);
});
