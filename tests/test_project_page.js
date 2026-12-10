/** Verify project creation and launch controls use the shared project APIs. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/templates/projects.html'), 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];

/** Execute the page with a small DOM and deterministic authenticated API responses. */
async function page() {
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
        project_id: 'project-a', dut: 'DUT', task: {task_id: 'project-a', process_status: 'running', web_console: {enabled: true}}}]})};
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
  p.fields.set('application', 'toffee-ut:ut');
  p.fields.set('backend', 'opencode');
  p.fields.set('dut', 'DUT');
  const article = p.elements.get('projects').children[0];
  assert.equal(article.children[0].textContent, '<project A>');
  const nav = article.children[2];
  await nav.children[0].onclick();
  const launch = p.requests.find(r => r.url === '/api/projects/project-a/start');
  assert.deepEqual(launch.body, {dut_name: 'DUT', backend: 'opencode', applications: ['toffee-ut:ut']});
  await nav.children[1].onclick();
  assert(p.requests.some(r => r.url === '/api/task/project-a/stop'));
  assert(!p.requests.some(r => r.url === '/api/workspace'));
  assert.equal(nav.children[3].href, '/task/project-a/web-console/');
});
