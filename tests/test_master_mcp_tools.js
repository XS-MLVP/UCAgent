/** Keep file-tool choices stable through Launch rendering, events, previews and payloads. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '../ucagent/interfaces/server/templates/launch.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

/** Run the production page with form elements and unrelated compilation UI stubbed. */
function launchPage(backend, disabled) {
  const elements = new Map();
  const fields = new Map();
  const listeners = {};
  const getElementById = (id) => {
    if (!elements.has(id)) {
      const element = {id, value: '', textContent: '', disabled: false, options: [], matches: () => false};
      let markup = '';
      Object.defineProperty(element, 'innerHTML', {
        get() { return markup; },
        set(value) {
          markup = value;
          if (id !== 'dynamic-launch-settings') return;
          fields.clear();
          for (const [, tag, attributes, content] of value.matchAll(/<(input|textarea)\b([^>]*data-launch-key="[^"]+"[^>]*)>([^<]*)/g)) {
            const key = attributes.match(/data-launch-key="([^"]+)"/)[1];
            fields.set(key, {
              dataset: {launchKey: key, launchType: attributes.match(/data-launch-type="([^"]+)"/)[1]},
              checked: /\bchecked\b/.test(attributes),
              value: tag === 'textarea' ? content.trim() : (attributes.match(/value="([^"]*)"/)?.[1] || ''),
              matches: (selector) => selector === '[data-launch-key]',
            });
          }
        },
      });
      elements.set(id, element);
    }
    return elements.get(id);
  };
  const context = vm.createContext({
    URLSearchParams, console, setTimeout,
    window: {location: {search: ''}, addEventListener() {}},
    document: {
      getElementById,
      querySelector: (selector) => fields.get(selector.match(/data-launch-key="([^"]+)"/)?.[1]) || null,
      querySelectorAll: () => [...fields.values()],
      addEventListener: (name, callback) => { listeners[name] = callback; },
    },
  });
  vm.runInContext(script, context);
  const evaluate = (code) => vm.runInContext(code, context);
  getElementById('backend').options = ['codex', 'opencode', 'claude', 'langchain', 'blank'].map(value => ({value}));
  getElementById('launch-mode').options = [{value: 'process'}];
  evaluate(`
    renderSimulatorChoices = () => {}; renderLaunchModeStatus = () => {};
    syncRelaunchLockedFields = () => {};
    getSelectedModule = () => 'Adder'; getMainFile = () => null;
    getSelectedSimulator = () => 'verilator'; collectEnvOverrides = () => ({});
    getCompileInfo = () => ({dut_name: 'Adder'}); isCompileCurrent = () => true;
    updateLaunchState = () => { document.getElementById('command-preview').textContent = buildCommandPreview(); };
    state.workspace = {workspace_dir: '/tmp/launch', files: []}; state.workspaceId = 'test';
    state.launchConfig = {mcp_server: true, mcp_server_no_file_tools: ${disabled}, backend: ${JSON.stringify(backend)}};
    applyLaunchDefaults(state.launchConfig);
    state.batchItems = [{workspaceId: 'batch', dutName: 'Adder', selectedModule: 'Adder', workspace: {files: []}}];
  `);
  return {evaluate, fields, listeners, getElementById};
}

for (const backend of ['codex', 'opencode', 'claude', 'langchain', 'blank']) {
  for (const disabled of [false, true]) {
    test(`${backend}: configured file-tool choice ${disabled} survives previews and payloads`, () => {
      const page = launchPage(backend, disabled);
      assert.equal(page.fields.get('mcp_server_no_file_tools').checked, disabled);
      // Exercise manual changes in both directions after applying configuration.
      for (const choice of [!disabled, disabled]) {
        page.fields.get('mcp_server_no_file_tools').checked = choice;
        const singlePreview = page.evaluate('buildCommandPreview()');
        const batchPreview = page.evaluate('state.batchMode = true; buildBatchCommandPreview()');
        for (const preview of [singlePreview, batchPreview]) {
          assert.equal((preview.match(/--mcp-server(?=\s|$)/g) || []).length, 1);
          assert.equal(preview.includes('--mcp-server-no-file-tools'), choice);
        }
        for (const expression of ['collectLaunchPayload()', 'collectBatchLaunchPayload(state.batchItems[0])']) {
          const payload = page.evaluate(expression);
          assert.equal(payload.mcp_server, true);
          assert.equal(payload.mcp_server_no_file_tools, choice);
        }
        assert.equal(page.fields.get('mcp_server_no_file_tools').checked, choice);
      }
    });
  }
}

for (const selector of ['toffee-ut:ut', 'formal:formal', 'toffee-ut:adopt', 'toffee-ut:review']) {
  test(`${selector}: preset selection keeps workflow separate from config`, () => {
    const page = launchPage('codex', false);
    const plugin = selector.split(':')[0];
    page.evaluate(`
      state.launchBaseConfig = {mcp_server: true};
      state.configOptions = [normalizeConfigOptionFromApi({name: 'Workflow', value: '${selector}',
        source: 'predefined', defaults: {applications: ['${selector}']}})];
      document.getElementById('config-path').value = '${selector}';
      applySelectedConfigDefaults();
    `);
    for (const expression of ['collectLaunchPayload()', 'collectBatchLaunchPayload(state.batchItems[0])']) {
      const payload = page.evaluate(expression);
      assert.ok(!Object.hasOwn(JSON.parse(JSON.stringify(payload)), 'config'));
      assert.deepEqual(Array.from(payload.applications), [selector]);
      assert.equal(payload.output, '');
    }
    for (const expression of ['buildCommandPreview()', 'state.batchMode = true; buildBatchCommandPreview()']) {
      const preview = page.evaluate(expression);
      assert.ok(preview.includes(`--application ${selector}`));
      assert.ok(!preview.includes('--config'));
      assert.ok(!preview.includes('--output'));
    }
    const option = page.evaluate(`configPresetToOption('Workflow', {applications: ['${selector}']})`);
    assert.equal(option.value, selector);
    assert.equal(option.defaults.config, undefined);
  });
}

test('Launch keeps an explicit YAML override distinct from an application preset', () => {
  const page = launchPage('blank', false);
  page.evaluate(`state.batchItems[0].fields = {config: 'batch.yaml'}`);
  assert.equal(page.evaluate('collectBatchLaunchPayload(state.batchItems[0]).config'), 'batch.yaml');
  assert.ok(page.evaluate('state.batchMode = true; buildBatchCommandPreview()').includes('--config'));
  page.evaluate('state.batchMode = false');
  page.getElementById('config-path').value = 'user.yaml';
  assert.equal(page.evaluate('collectLaunchPayload().config'), 'user.yaml');
  assert.ok(page.evaluate('buildCommandPreview()').includes('--config user.yaml'));
});

test('backend change/input events and YAML import preserve a manual file-tool choice', async () => {
  const page = launchPage('codex', false);
  for (const choice of [false, true]) {
    const checkbox = page.fields.get('mcp_server_no_file_tools');
    checkbox.checked = choice;
    await page.listeners.change({target: checkbox});
    assert.equal(checkbox.checked, choice);
    for (const backend of ['opencode', 'langchain', 'codex']) {
      const target = page.getElementById('backend');
      target.value = backend;
      await page.listeners.change({target});
      await page.listeners.input({target});
      assert.equal(checkbox.checked, choice);
    }
    page.evaluate("applyLaunchYamlFields({fields: {backend: 'opencode'}})");
    assert.equal(checkbox.checked, choice);
  }
});

test('disabling MCP is preserved in both previews and payloads', () => {
  const page = launchPage('langchain', false);
  page.fields.get('mcp_server').checked = false;
  assert.doesNotMatch(page.evaluate('buildCommandPreview()'), /--mcp-server/);
  assert.doesNotMatch(page.evaluate('state.batchMode = true; buildBatchCommandPreview()'), /--mcp-server/);
  assert.equal(page.evaluate('collectLaunchPayload().mcp_server'), false);
  assert.equal(page.evaluate('collectBatchLaunchPayload(state.batchItems[0]).mcp_server'), false);
});


test('unset stage resumes progress and an explicit zero remains numeric', () => {
  const page = launchPage('codex', false);
  page.evaluate('renderDynamicLaunchSettings({force_stage_index: null});');
  const field = page.fields.get('force_stage_index');
  assert.equal(field.dataset.launchType, 'number');
  assert.equal(page.evaluate('collectLaunchPayload().force_stage_index'), null);
  assert.ok(!page.evaluate('buildCommandPreview()').includes('--force-stage-index'));
  field.value = '0';
  assert.equal(page.evaluate('collectLaunchPayload().force_stage_index'), 0);
  assert.match(page.evaluate('buildCommandPreview()'), /--force-stage-index 0/);
  page.evaluate(`state.relaunch = true; state.launchDefaultForceStageIndex = '0';
    syncRelaunchForceStageIndex();`);
  assert.equal(field.value, '');
  assert.equal(page.evaluate('collectLaunchPayload().force_stage_index'), null);
});


test('multiple applications survive single and batch previews and submissions', () => {
  const page = launchPage('blank', false);
  page.evaluate(`state.launchConfig.applications = ['formal', 'toffee-ut:ut'];
    renderDynamicLaunchSettings(state.launchConfig);`);
  for (const preview of [page.evaluate('buildCommandPreview()'), page.evaluate('state.batchMode = true; buildBatchCommandPreview()')]) {
    assert.match(preview, /--application formal --application toffee-ut:ut/);
    assert.ok(!preview.includes('--workflow'));
  }
  assert.deepEqual(Array.from(page.evaluate('collectLaunchPayload().applications')), ['formal', 'toffee-ut:ut']);
  assert.deepEqual(Array.from(page.evaluate('collectBatchLaunchPayload(state.batchItems[0]).applications')), ['formal', 'toffee-ut:ut']);
});


test('framework-only application preset is not mistaken for a configuration filename', () => {
  const page = launchPage('blank', false);
  page.evaluate(`state.launchConfig.applications = []; state.launchConfig.plugin = [];
    renderDynamicLaunchSettings(state.launchConfig);
    state.configOptions = [configPresetToOption('Framework', {applications: []})];
    document.getElementById('config-path').value = 'Framework';`);
  assert.equal(page.evaluate('selectedConfigFile()'), '');
  assert.equal(page.evaluate('mergeLaunchConfigForConfigOption(state.configOptions[0]).config'), undefined);
  for (const preview of [page.evaluate('buildCommandPreview()'), page.evaluate('state.batchMode = true; buildBatchCommandPreview()')]) {
    assert.ok(preview.includes('applications=[]'));
    assert.ok(preview.includes('plugin.selectors=[]'));
    assert.ok(!preview.includes('--config Framework'));
  }
});
