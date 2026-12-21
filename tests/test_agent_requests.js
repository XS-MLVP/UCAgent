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
