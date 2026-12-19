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
    return {subs: [{client_id: 'run', sub_id: 'sub', status: 'verified'}], has_more: true, cursor: 'next'};
  }, () => {calls.push('open'); return {document};});
  await context.openTaskHistory('task', 'subs');
  assert.deepEqual(calls, ['open', 'fetch']);
  assert.equal(children[1].children[0].href, '/task/history/?task=task&client=run&sub=sub');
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
