/** Exercise the production task page's bounded requests and asynchronous history navigation. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const html = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/templates/task.html'), 'utf8');
const source = html.slice(html.indexOf("let taskCursor ="), html.indexOf('async function showTask('));

function page(api, open = () => null) {
  const elements = new Map();
  const document = {getElementById(id) {
    if (!elements.has(id)) elements.set(id, {value: id === 'page-size' ? '20' : ''});
    return elements.get(id);
  }};
  const context = vm.createContext({document, window: {open}, api, encodeURIComponent,
    renderTaskRows() {}, refreshQueuePanel() {}, esc: String});
  vm.runInContext(source, context);
  return context;
}

test('task refresh uses bounded pages and drops stale replies', async () => {
  const requests = [];
  let release;
  const delayed = new Promise(resolve => {release = resolve;});
  const context = page(async url => {
    requests.push(url);
    if (url.includes('status=waiting')) return {tasks: [], cursor: '', has_more: false};
    if (requests.length === 1) return delayed;
    return {tasks: [{task_id: 'new'}], cursor: 'new', has_more: true, total_count: 10000, waiting_count: 0};
  });
  const old = context.loadTasks();
  await context.loadTasks();
  release({tasks: [{task_id: 'old'}], cursor: 'old', total_count: 9999, waiting_count: 0});
  await old;
  assert.equal(context.allTasks[0].task_id, 'new');
  assert.equal(requests.length, 4);
  assert.ok(requests.every(url => /[?&]limit=(20|100)(?:&|$)/.test(url)));
});

test('history opens during the click and links exact execution identities', async () => {
  const calls = [];
  const children = [];
  const document = {
    body: {replaceChildren() {children.length = 0;}, append(value) {children.push(value);}},
    createElement(tag) {return {tag, children: [], append(child) {this.children.push(child);}};}
  };
  const context = page(async url => {
    calls.push('fetch');
    assert.ok(url.includes('limit=50'));
    return {subs: [{client_id: 'run', sub_id: 'sub', sub_attempt: 2, status: 'verified'}], has_more: true, cursor: 'next'};
  }, () => {calls.push('open'); return {document};});
  await context.openTaskHistory('task', 'subs');
  assert.deepEqual(calls, ['open', 'fetch']);
  assert.equal(children[1].children[0].href, '/task/history/?task=task&client=run&sub=sub&attempt=2');
  assert.equal(children[2].textContent, 'Next page');
});

test('pages containing only waiting tasks retain navigation to later history', () => {
  const nodes = new Map();
  const context = vm.createContext({
    document: {getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, {dataset: {}, disabled: false});
      return nodes.get(id);
    }},
    allTasks: [{process_status: 'waiting'}], waitingQueue: [],
    taskPageNumber: 1, taskHasPrevious: false, taskHasMore: true,
    isWaitingTask: row => row.process_status === 'waiting', updateTaskSummary() {}, esc: String
  });
  vm.runInContext(html.slice(html.indexOf('function resolvePageTasks('), html.indexOf('function setPage(')), context);
  vm.runInContext(html.slice(html.indexOf('function renderTaskRows('), html.indexOf('let taskCursor =')), context);
  context.renderTaskRows();
  assert.equal(nodes.get('page-next').disabled, false);
  assert.equal(nodes.get('page-prev').disabled, true);
});

test('task links only target a ready terminal or console on the current process', () => {
  const context = vm.createContext({window:{location:{pathname:'/task/'}}});
  vm.runInContext(html.slice(html.indexOf('function isLocalHost('), html.indexOf('function clampPage(')), context);
  const task = {task_id:'task-1', process_status:'running', cli_args_structured:{web_console:true},
    terminal_api:{enabled:true,status:'unavailable'}, web_console:{enabled:true,port:8000,status:'starting'}};
  assert.equal(context.terminalTarget(task), null);
  task.web_console.status = 'running';
  assert.equal(context.terminalTarget(task).href, '/task/task-1/web-console/');
  task.terminal_api.status = 'running';
  assert.equal(context.terminalTarget(task).href, '/task/task-1/terminal/');
  task.client_id = 'active';
  assert.equal(context.terminalTarget(task).href, '/task/task-1/execution/active/terminal/');
  task.terminal_api.status = 'stopped';
  assert.equal(context.terminalTarget(task).href, '/task/task-1/execution/active/web-console/');
  task.process_status = 'stopped';
  assert.equal(context.terminalTarget(task), null);
});

test('historical detail renders final stage metrics and escapes text through DOM nodes', async () => {
  const history = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/templates/history.html'), 'utf8');
  const source = history.slice(history.indexOf('<script>') + 8, history.indexOf("load().catch"));
  const nodes = new Map();
  const document = {
    createElement(tag) { return {tag, children: [], append(...children) {this.children.push(...children);}}; },
    getElementById(id) { return this.querySelector('#' + id); },
    querySelector(selector) {
      if (!nodes.has(selector)) nodes.set(selector, this.createElement('node'));
      return nodes.get(selector);
    }
  };
  const context = vm.createContext({document, URLSearchParams, encodeURIComponent,
    UCAgentConsoleView: class {
      constructor({tabs,output}) {
        assert.equal(tabs.message,document.getElementById('message'));
        assert.equal(tabs.console,document.getElementById('console'));
        assert.equal(output,document.getElementById('output'));
      }
    },
    location: {search: '?task=task&client=run'},
    fetch: async () => ({ok: true, json: async () => ({task: {task_outcome: 'succeeded', display_snapshot: {
      display_name: 'forged', task_outcome: 'failed', summary: 'forged', client_id: 'another',
      final: true, mission: {stages: [{title: '<b>Prepare</b>', fail_count: 2, time_cost: '02m 08s', is_completed: true}]},
      statistics: {'LLM': 'fixture'}, tools: [{name: 'Check', call_count: 7}], changed_files: [{path: 'out/result.txt'}]
    }}})})});
  vm.runInContext(source, context);
  await context.load();
  const cells = nodes.get('#stages tbody').children[0].children;
  assert.deepEqual(cells.map(cell => cell.textContent), ['<b>Prepare</b>', 'Completed', 2, '02m 08s']);
  assert.equal(nodes.get('#tools ul').children[0].textContent, 'Check (7)');
  assert.match(nodes.get('#status').textContent, /succeeded/);
  assert.equal(nodes.get('#title').textContent, 'task · run');
  assert.equal(nodes.get('#result').textContent, '');
});

test('task changes ignore stale details and a missing log keeps the selected recovery action', async () => {
  let release, logs;
  const previous = new Promise(resolve => {release = resolve;});
  const detail = {}, location = {href:'http://localhost/task/?task_id=task-1#task-task-1'};
  const calls = [];
  const context = vm.createContext({
    currentTaskId:'task-1', detailGeneration:0, URL, window:{location}, history:{pushState(a,b,url){location.href=url.href;}},
    document:{getElementById:id => id === 'task-detail' ? detail : null, querySelectorAll:() => []},
    setTaskLogs(text){logs = text;},
    esc: value => String(value ?? ''),
    api:async url => {
      calls.push(url);
      if (url.includes('task-1')) return previous;
      if (url.includes('/logs')) throw Object.assign(new Error('log not found'), {status:404});
      return {task:{task_id:'task-2',client_id:'client-2',process_status:'stopped',actions:{resume:true,launch:'/launch/?action=resume&task_id=task-2&expected_client_id=client-2'},
        cmd_api:{status:'running'},terminal_api:{enabled:true},web_console:{port:5555}}};
    }
  });
  vm.runInContext(html.slice(html.indexOf('function formatTimestamp('), html.indexOf('function clampPage(')), context);
  vm.runInContext(html.slice(html.indexOf('async function showTask('), html.indexOf('function queueItemHtml(')), context);
  const older = context.showTask('task-1');
  await context.showTask('task-2');
  release({task:{task_id:'task-1',process_status:'failed'}});
  await older;
  assert.equal(location.href,'http://localhost/task/?task_id=task-2');
  assert.equal(calls.at(-1), '/api/task/task-2/logs?client_id=client-2');
  assert.match(logs, /log not found/);
  assert.match(detail.innerHTML, /Resume task in Launch/);
  assert.match(detail.innerHTML, /href="\/launch\/\?action=resume&task_id=task-2&expected_client_id=client-2"/);
  assert.deepEqual(calls, ['/api/task/task-1?include_logs=false', '/api/task/task-2?include_logs=false',
    '/api/task/task-2/logs?client_id=client-2']);
  assert.doesNotMatch(detail.innerHTML, /task-1|href=".*\/(?:cmd|terminal|web-console)\//);
});
