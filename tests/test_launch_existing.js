const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function makeElement(tagName, attrs = {}) {
  const classes = new Set();
  const el = {
    tagName: tagName.toUpperCase(),
    id: attrs.id || '',
    type: attrs.type || '',
    value: attrs.value ?? '',
    placeholder: '',
    hidden: false,
    disabled: false,
    required: false,
    textContent: '',
    className: '',
    classList: {
      toggle(name, flag) { if (flag) classes.add(name); else classes.delete(name); },
    },
    dataset: { ...(attrs.dataset || {}) },
    options: attrs.options || [],
    selectedOptions: [],
    attributes: {},
    setAttribute(k, v) { this.attributes[k] = String(v); },
    removeAttribute(k) { delete this.attributes[k]; },
    checkValidity() { return true; },
    replaceChildren(...items) { this.children = items; },
    append(...items) { this.children = [...(this.children || []), ...items]; },
    prepend() {},
    closest() { return { hidden: false }; },
    querySelectorAll() { return attrs.queryResults || []; },
    get valueAsNumber() { return Number(this.value); },
  };
  return el;
}

test('Resume Task renders and submits enum embed_tools separately from boolean selects', async () => {
  const scriptPath = path.join(__dirname, '..', 'ucagent/interfaces/server/static/share/launch-existing.js');
  const source = fs.readFileSync(scriptPath, 'utf8');

  const embedSelect = makeElement('select', {
    dataset: { option: 'embed_tools' },
    options: [
      { value: '', textContent: 'Inherit' },
      { value: 'auto', textContent: 'Auto' },
      { value: 'on', textContent: 'On' },
      { value: 'off', textContent: 'Off' },
    ],
  });
  const loopSelect = makeElement('select', {
    dataset: { option: 'loop' },
    options: [
      { value: '', textContent: 'Inherit' },
      { value: 'true', textContent: 'On' },
      { value: 'false', textContent: 'Off' },
    ],
  });
  const logSelect = makeElement('select', {
    dataset: { option: 'log' },
    options: [
      { value: '', textContent: 'Inherit' },
      { value: 'true', textContent: 'On' },
      { value: 'false', textContent: 'Off' },
    ],
  });

  const ids = {
    'existing-list': makeElement('select'),
    'existing-id': makeElement('input', { value: 'task-1' }),
    'existing-review': makeElement('button'),
    'existing-submit': makeElement('button'),
    'existing-result': makeElement('div'),
    'existing-details': makeElement('div'),
    'existing-summary': makeElement('dl'),
    'existing-note': makeElement('div'),
    'existing-options': makeElement('div'),
    'existing-previous': makeElement('button'),
    'existing-next': makeElement('button'),
    'existing-task': makeElement('section'),
    'new-task': makeElement('section'),
    'existing-tab': makeElement('button'),
    'new-tab': makeElement('button'),
    'resume-stage': makeElement('input', { type: 'number' }),
    'resume-stages': makeElement('datalist'),
    'resume-instruction': makeElement('textarea'),
    'resume-backend': makeElement('input'),
    'resume-config': makeElement('input'),
    'resume-advanced': makeElement('details', { queryResults: [embedSelect, loopSelect, logSelect] }),
    'resume-fields': makeElement('div'),
    'resume-preview': makeElement('button'),
    'resume-reload': makeElement('select'),
    'resume-override': makeElement('textarea'),
    'resume-reset': makeElement('button'),
  };

  let previewBody = null;
  const context = vm.createContext({
    byId: id => ids[id] || makeElement('div', { id }),
    document: {
      getElementById: id => ids[id] || makeElement('div', { id }),
      createElement: tag => makeElement(tag),
    },
    location: { search: '', pathname: '/launch/', hash: '' },
    history: { replaceState() {} },
    loadDefinitions: async () => {},
    setResult: () => {},
    URLSearchParams,
    Option: function (text, value) { return { text, value }; },
    api: async (url, init = {}) => {
      if (url.startsWith('/api/tasks')) {
        return { tasks: [], has_more: false, has_previous: false };
      }
      if (url.startsWith('/api/relaunch/status')) {
        return {
          data: {
            task_id: 'task-1',
            workspace_id: 'task-1',
            can_relaunch: true,
            can_retry_preparation: false,
            workspace: { agent_role: 'super', workspace_dir: '/tmp/ws/task-1@Adder@toffee-ut@ut' },
            ucagent_info: { all_completed: false },
            resume: {
              stage_required: false,
              stage_choices: [0, 1],
              settings: {
                backend: 'opencode',
                embed_tools: 'off',
                loop: true,
                log: false,
              },
            },
            task: {
              task_id: 'task-1',
              client_id: 'c1',
              agent_role: 'super',
              process_status: 'stopped',
              stages: [{ index: 0, name: 's0' }, { index: 1, name: 's1' }],
            },
          },
        };
      }
      if (url === '/api/relaunch/preview') {
        previewBody = JSON.parse(init.body);
        return { data: previewBody };
      }
      return { data: {} };
    },
    JSON,
    Error,
    String,
    Number,
    Array,
    Math,
    Promise,
  });

  vm.runInContext(source, context);

  // Trigger review
  await ids['existing-review'].onclick();

  // Verify Inherit labels: enum 'off' must show 'Inherit · Off', NOT 'Inherit · On'
  assert.equal(embedSelect.options[0].textContent, 'Inherit · Off');
  assert.equal(loopSelect.options[0].textContent, 'Inherit · On');
  assert.equal(logSelect.options[0].textContent, 'Inherit · Off');

  // Select enum 'auto' and boolean values, click Preview
  embedSelect.value = 'auto';
  loopSelect.value = 'false';
  logSelect.value = 'true';
  await ids['resume-preview'].onclick();

  assert.equal(previewBody.embed_tools, 'auto');
  assert.equal(previewBody.loop, false);
  assert.equal(previewBody.log, true);

  // Also test 'on' and 'off' enum values
  embedSelect.value = 'on';
  await ids['resume-preview'].onclick();
  assert.equal(previewBody.embed_tools, 'on');

  embedSelect.value = 'off';
  await ids['resume-preview'].onclick();
  assert.equal(previewBody.embed_tools, 'off');
});
