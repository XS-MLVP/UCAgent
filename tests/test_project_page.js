/** Verify project creation and launch controls use the shared project APIs. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/templates/projects.html'), 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];

/** Execute the page with a small DOM and deterministic authenticated API responses. */
async function page(project = {}) {
  const elements = new Map(), requests = [], fields = new Map();
  function element() {
    return {children: [], textContent: '', disabled: false,
      append(...items) { this.children.push(...items); },
      replaceChildren() { this.children = []; },
      querySelector() { return this.button || (this.button = element()); }};
  }
  const context = vm.createContext({
    document: {hidden: false, createElement: element, getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    }},
    FormData: class { get(key) { return fields.get(key) || ''; } },
    setInterval() {}, encodeURIComponent,
    fetch: async (url, options) => {
      requests.push({url, body: options?.body ? JSON.parse(options.body) : null});
      return {ok: true, json: async () => ({projects: [{workspace: '<project A>', mode: 'single',
        project_id: 'project-a', dut: 'DUT', task: {task_id: 'project-a', client_id: 'run-a', process_status: 'running', web_console: {enabled: true, status: 'running'}}, ...project}]})};
    }
  });
  vm.runInContext(script, context);
  await new Promise(resolve => setImmediate(resolve));
  return {context, fields, elements, requests};
}

test('opening an existing project reads its mode instead of overwriting it', async () => {
  const p = await page();
  p.fields.set('workspace', '/projects/A');
  p.elements.get('project-form').onsubmit({preventDefault() {}});
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(p.requests.find(r => r.url === '/api/projects' && r.body).body, {workspace: '/projects/A'});
});

test('launch and stop use the project execution without allocating a task workspace', async () => {
  const p = await page();
  p.fields.set('backend', 'opencode');
  const article = p.elements.get('projects').children[0];
  assert.equal(article.children[0].textContent, '<project A>');
  const nav = article.children[2];
  assert.equal(nav.children[0].disabled,true);
  const stopped = await page({task:{task_id:'project-a', client_id:'run-a', process_status:'stopped'}});
  stopped.fields.set('backend','opencode');
  const start=stopped.elements.get('projects').children[0].children[2].children[0];
  assert.equal(start.disabled,false);
  await start.onclick();
  const launch = stopped.requests.find(r => r.url === '/api/projects/project-a/start');
  assert.deepEqual(launch.body, {backend: 'opencode', expected_client_id: 'run-a'});
  await nav.children[1].onclick();
  assert.deepEqual(p.requests.find(r => r.url === '/api/task/project-a/stop').body, {expected_client_id: 'run-a'});
  assert(!p.requests.some(r => r.url === '/api/workspace'));
  assert.equal(nav.children[3].href, '/task/project-a/web-console/');
});


test('unprepared projects never offer Start or report Ready', async () => {
  for(const status of ['pending','failed','interrupted']){
    const p=await page({prepared:false,preparation_status:status,task:{process_status:status==='pending'?'waiting':'failed'}});
    const article=p.elements.get('projects').children[0];
    assert.equal(article.children[2].children[0].disabled,true);
    assert.match(article.children[1].textContent,status==='pending'?/waiting/:new RegExp(status));
    assert.doesNotMatch(article.children[1].textContent,/Ready/);
  }
});

test('running projects hide unreachable console links', async () => {
  const p = await page({task:{task_id:'task-1', process_status:'running', web_console:{enabled:true, status:'unavailable'}}});
  const nav = p.elements.get('projects').children[0].children[2];
  assert.deepEqual(nav.children.map(item => item.textContent), ['Start / resume', 'Stop project', 'Execution and logs']);
});

test('finished projects keep execution details without stale Stop and console controls', async () => {
  for (const process_status of ['stopped', 'failed']) {
    const p = await page({task:{task_id:'task-1', process_status, web_console:{enabled:true}}});
    const nav = p.elements.get('projects').children[0].children[2];
    assert.deepEqual(nav.children.map(item => item.textContent), ['Start / resume', 'Execution and logs']);
    assert.equal(nav.children[1].href, '/task/?task_id=task-1');
  }
});
