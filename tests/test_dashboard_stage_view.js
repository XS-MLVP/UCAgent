/** Exercise actual Agent/Master renderers, progress, and command-session adapters. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const server = path.join(__dirname, '../ucagent/interfaces/server');
const agentHtml = fs.readFileSync(path.join(server, 'templates/agent.html'), 'utf8');
const masterHtml = fs.readFileSync(path.join(server, 'templates/master.html'), 'utf8');
const shared = fs.readFileSync(path.join(server, 'static/share/stage-view.js'), 'utf8');
const styles = fs.readFileSync(path.join(server, 'static/share/ucagent-shell.css'), 'utf8');

/** Load real template functions and the shared renderer with a small DOM surface. */
function page(html, start, end, extras = {}) {
  const elements = {};
  const context = vm.createContext({
    console, URLSearchParams, Uint8Array, ...extras,
    document: {getElementById: id => elements[id] ??= {}},
    qs: id => elements[id] ??= {},
    esc: value => String(value).replace(/[&<>"']/g, char => ({
      '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;',
    })[char]),
  });
  vm.runInContext(shared, context);
  const begin = html.indexOf(start);
  const finish = html.indexOf(end, begin);
  assert(begin >= 0 && finish > begin, 'Template function boundaries exist');
  vm.runInContext(html.slice(begin, finish), context);
  return {context, elements, run: code => vm.runInContext(code, context)};
}

const stages = [
  {index:0, title:'Done <artifact>', is_completed:true, fail_count:2, time_cost:'12s', needs_human_check:true},
  {index:1, title:'Working', is_completed:false, is_current:true, fail_count:1, skill_list:['review'], need_fail_llm_suggestion:true},
  {index:2, title:'Skip', is_completed:false, is_skipped:true, need_pass_llm_suggestion:true},
  {index:3, title:'Later', is_completed:false},
];

test('Activity distinguishes a live service from a failed model and an outstanding check', async () => {
  const activity = {service:'ready', loop:'failed', reason:'rate_limited', check:'Check',
    last_activity_at:1, next_action:'Wait for the current check.'};
  const view = page(agentHtml, 'async function fetchRuntimeActivity()', 'async function fetchRuntimeStatus()', {
    _subWorkspace:'', apiFetch:async () => ({data:activity}),
  });
  await view.run('fetchRuntimeActivity()');
  const text = view.elements['#runtime-activity'].textContent;
  assert.match(text, /Service: ready · Model: failed \(rate_limited\) · Check: Check/);
  assert.match(text, /Wait for the current check/);
});

for (const saved of [false, true]) {
  test(`Agent ${saved ? 'saved' : 'live'} view displays stage state and metadata`, async () => {
    const p = page(agentHtml, 'async function fetchMission()', '\nfunction getOutcomeShowCount', {
      window:{}, _subWorkspace:saved ? 'saved' : '', _selectedStages:new Set(),
      apiFetch:async () => ({data:{mission_name:'Review',current_index:1,stages}}),
      _setStageFeatureVisibility(){}, _pruneSelectedStages(){}, _isStageCollapsed(){return false;},
      _updateStageSelectionUi(){},
    });
    await p.run('fetchMission()');
    const markup=p.elements['#mission-list'].innerHTML;
    for (const state of ['completed','current','skipped','pending']) {
      assert.match(markup,new RegExp(`uc-stage-${state}`));
      assert.match(styles,new RegExp(`\\.uc-stage-${state} \\{ color:`));
    }
    assert.match(markup,/0 Done &lt;artifact&gt;/);
    assert.match(markup,/2 fails, 12s/);
    assert.match(markup,/Skills: review/);
    for (const label of ['Completed','Current','Skipped','Pending','HM','LF','LP']) assert(markup.includes(`[${label}]`));
    assert.match(markup,/onclick="openStageTask\(0\)"/);
    assert.doesNotMatch(markup,/<artifact>/);
  });
}

test('Master Detail uses structured rows and retains legacy ANSI fallback', () => {
  const p=page(masterHtml,'function buildMissionInfo(a)', '\nasync function refreshDetail', {
    agent:{current_stage_index:1,total_stage_count:4,mission_info_ansi:'obsolete summary',task_list:{task_list:{stage_list:stages}}},
    ansiToHtml:value=>`legacy:${value}`,
  });
  const markup=p.run('buildMissionInfo(agent)');
  assert.match(markup,/1\/4 completed · 1 skipped/);
  assert.match(markup,/width:50%/);
  assert.match(markup,/uc-stage-current/);
  assert.match(markup,/3 Later/);
  assert.doesNotMatch(markup,/obsolete summary/);
  assert.match(p.run('buildMissionInfo({mission_info_ansi:"old colored stages"})'),/legacy:old colored stages/);
});

test('Master list uses completed and skipped counts instead of stage position', () => {
  const agent={id:'a',current_stage_index:3,total_stage_count:4,task_list:{task_list:{stage_list:stages}}};
  const p=page(masterHtml,'function renderTable()', '\nfunction updatePaginationControls', {
    _dashboardRows:[{agent,task:null}],pageAgents:()=>[agent],updateMultiClientAlert(){}, _totalPages:1,_totalCount:1,
    _selectedIds:new Set(), _showUnregisterControls:false, updateBatchBtn(){}, _currentPage:1,
    isOnlineAgent:()=>true, clientRemovalAction:()=>({}), managedTaskStopAction:()=>null,
    formatTimestamp:()=>'', agentBadgeClass:()=>'', openTarget:()=>'',
    syncHeaderCheckbox(){}, updatePaginationControls(){},
  });
  p.run('renderTable()');
  assert.match(p.elements['agents-tbody'].innerHTML,/width:50%/);
  assert.match(p.elements['agents-tbody'].innerHTML,/1\/4 completed · 1 skipped/);
});

test('Dashboard includes discovered tasks without exposing client-only controls', async () => {
  const rows=[
    {task:{task_id:'task-2',client_id:'local',process_status:'stopped',status:'cancelled',
      dut_name:'<Adder>',stages,actions:{history:'/task/history/?task=task-2&client=local'}},agent:null},
    {task:{task_id:'task-3',client_id:'live',process_status:'running',status:'running',
      cmd_api:{status:'running'},actions:{connect:'/task/task-3/execution/live/cmd/'}},agent:null},
    {task:null,agent:{id:'external',status:'online'}},
  ];
  const requests=[];
  const p=page(masterHtml,'let _dashboardRows =','// ── ANSI', {
    dashboardSignal:new AbortController().signal,
    fetch:async url=>{
      requests.push(url);
      return {ok:true,json:async()=>({rows,count:3,total_pages:2,page:1,online_count:1,unregistered_count:2})};
    },
    localStorage:{setItem(){}},
  });
  p.elements['show-offline']={checked:true};
  p.elements['filter-status']={value:'all'};
  p.elements['search-box']={value:'Adder'};
  p.elements['multi-client-alert']={style:{}};
  p.elements['completed-task-btn']={style:{}};
  await p.run('_showUnregisterControls=true; _showStopControls=true; loadAgentPage()');
  p.run('renderTable(); toggleSelectAll(); updateStats()');
  const markup=p.elements['agents-tbody'].innerHTML;
  assert.match(requests[0],/^\/api\/dashboard\?/);
  assert.match(requests[0],/q=adder/);
  assert.match(markup,/href="\/task\/\?task_id=task-2"/);
  assert.match(markup,/&lt;Adder&gt;/);
  assert.match(markup,/cancelled · stopped/);
  assert.doesNotMatch(markup,/running · running/);
  assert.match(markup,/1\/4 completed · 1 skipped/);
  assert.match(markup,/href="\/task\/task-3\/execution\/live\/cmd\/"/);
  assert.match(markup,/data-task="task-3" data-client="live"/);
  assert.doesNotMatch(markup,/data-task="task-2"|data-id="(?:local|live)"/);
  assert.equal(p.run('Array.from(_selectedIds).join()'),'external');
  assert.equal(p.elements['stat-unregistered'].textContent,2);
  assert.equal(p.elements['page-next'].disabled,false);
  await p.run('nextPage()');
  assert.match(requests[1],/page=2/);
});

test('Dashboard stop targets the execution shown when the user opened confirmation', async () => {
  const requests=[];
  let confirm;
  const p=page(masterHtml,'function confirmStopManagedTask(', '// ── Countdown', {
    showConfirm(title,message,callback){confirm=callback;},
    dashboardFetch:async (url,options)=>{
      requests.push({url,method:options.method,body:JSON.parse(options.body)});
      return {ok:true,json:async()=>({})};
    },
    toast(){}, fetchAgents:async()=>{},
  });
  p.run("confirmStopManagedTask('task-2','local')");
  assert.equal(requests.length,0);
  await confirm();
  assert.deepEqual(requests,[{url:'/api/task/task-2/stop',method:'POST',
    body:{force:false,expected_client_id:'local'}}]);
});

test('Progress handles initial, last, skipped, complete, absent, and returned stages', () => {
  const context=vm.createContext({});
  vm.runInContext(shared,context);
  const view=context.UCAgentStageView;
  const make=(rows,index)=>({current_stage_index:index,total_stage_count:rows.length,task_list:{task_list:{stage_list:rows}}});
  assert.equal(view.progress(make([{is_completed:false},{is_completed:false}],0)).percent,0);
  assert.equal(view.progress(make([{is_completed:true},{is_completed:false}],1)).percent,50);
  const mixed=view.progress(make([{is_completed:true},{is_completed:true,is_skipped:true}],2));
  assert.equal(mixed.percent,100);
  assert.equal(mixed.label,'1/2 completed · 1 skipped');
  assert.equal(view.progress(make([{is_completed:true},{is_completed:true}],2)).label,'2/2 completed');
  assert.equal(view.progress({total_stage_count:3,current_stage_index:2}).percent,null);
  assert.equal(view.progress({total_stage_count:3,is_mission_complete:true}).percent,100);
  assert.equal(view.progress({}).label,'—');
  assert.equal(view.progress(make([{is_completed:false},{is_completed:true}],0)).percent,50);
  assert.match(view.renderStage({index:0,title:'Not validated',is_completed:false},2),/uc-stage-pending/);
  assert.match(view.renderStage({index:0,title:'Zero',is_completed:false},0),/uc-stage-current/);
  assert.match(view.renderStage({index:0,title:'Skipped current',is_current:true,is_skipped:true},0),/uc-stage-skipped/);
});

test('Workspace resets and completion requests carry the page session identity', async () => {
  const calls=[];
  const p=page(agentHtml,'async function _syncConsoleWorkspace()', '\nfunction _refreshWorkspaceViews', {
    _commandSession:'page-session', _consoleChatMode:false, _acHide(){}, _acShow(){},
    apiFetch:async (url,options) => {calls.push({url,options});return {data:['inside only/'],completions:["cd 'inside only/'"]};},
  });
  const begin=agentHtml.indexOf('async function _acComplete()');
  vm.runInContext(agentHtml.slice(begin,agentHtml.indexOf('\nfunction handleCmdKeydown',begin)),p.context);
  await p.run('_syncConsoleWorkspace()');
  assert.deepEqual(JSON.parse(calls[0].options.body),{cmd:'chcwd .',session_id:'page-session'});
  p.elements['#runtime-cmd-input']={value:'cd ins'};
  await p.run('_acComplete()');
  const params=new URLSearchParams(calls[1].url.split('?')[1]);
  assert.equal(params.get('session_id'),'page-session');
  assert.equal(params.get('prefix'),'cd ins');
  assert.equal(p.elements['#runtime-cmd-input'].value,"cd 'inside only/' ");
});

test('Session creation works with UUID, random bytes, and no crypto object', () => {
  const begin=agentHtml.indexOf('const _commandSession =');
  const declaration=agentHtml.slice(begin,agentHtml.indexOf('let _consoleChatMode',begin));
  for (const crypto of [{randomUUID:()=> 'uuid-session'}, {getRandomValues:bytes=>bytes.fill(23)}, undefined]) {
    const context=vm.createContext({crypto,Uint8Array});
    vm.runInContext(declaration,context);
    assert(vm.runInContext('_commandSession.length > 10',context));
  }
});

test('Dashboard scripts parse and load the shared renderer before rendering', () => {
  for (const html of [agentHtml,masterHtml]) {
    assert(html.indexOf('src="/static/share/stage-view.js"') < html.indexOf('UCAgentStageView.'));
    for (const [,script] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) new vm.Script(script);
  }
});


for (const saved of [null, '[0,1,2,3]', '[]']) {
  test(`Stage collapse changes only the clicked entry across refreshes (saved: ${saved})`, async () => {
    const storage=new Map(saved === null ? [] : [['ucagent-collapsed-stages',saved]]);
    const missionStages=stages.map(stage=>({...stage, outcome:{changed_files:[`stage-${stage.index}.txt`]}}));
    // A stage without files must retain the default when files arrive later.
    missionStages[3].outcome.changed_files=[];
    const p=page(agentHtml,'const _STORAGE_KEYS=', '\nfunction _initMissionSettings()', {
      window:{}, _subWorkspace:'', _selectedStages:new Set(),
      localStorage:{getItem:key=>storage.get(key)??null, setItem:(key,value)=>storage.set(key,value)},
      apiFetch:async()=>({data:{mission_name:'Review',current_index:1,stages:missionStages}}),
      _setStageFeatureVisibility(){}, _pruneSelectedStages(){}, _updateStageSelectionUi(){},
      _renderOutcomeFiles(){return 'files';},
    });
    const begin=agentHtml.indexOf('async function fetchMission()');
    vm.runInContext(agentHtml.slice(begin,agentHtml.indexOf('\nfunction getOutcomeShowCount',begin)),p.context);
    const defaultCollapsed=saved !== '[]';
    const expected=[defaultCollapsed,defaultCollapsed,defaultCollapsed];

    /** Check rendered state and expose the same content/buttons to the click handler. */
    async function renderAndCheck() {
      await p.run('fetchMission()');
      const markup=p.elements['#mission-list'].innerHTML;
      expected.forEach((collapsed,index)=>{
        const display=collapsed?'none':'block', arrow=collapsed?'\u25b6':'\u25bc';
        assert(markup.includes(`id="stage-content-${index}" style="display:${display}"`),markup);
        assert(markup.includes(`onclick="_toggleStageCollapse(${index})">${arrow}</span>`),markup);
        p.elements[`#stage-content-${index}`]={style:{display}};
        p.elements[`#stage-collapse-btn-${index}`]={textContent:arrow};
      });
    }

    await renderAndCheck();
    p.run('_toggleStageCollapse(0)');
    expected[0]=!expected[0];
    expected.forEach((collapsed,index)=>{
      assert.equal(p.elements[`#stage-content-${index}`].style.display,collapsed?'none':'block');
      assert.equal(p.elements[`#stage-collapse-btn-${index}`].textContent,collapsed?'\u25b6':'\u25bc');
    });
    missionStages[1].is_completed=true;
    await renderAndCheck();
    missionStages[3].outcome.changed_files=['new-file.txt'];
    expected.push(defaultCollapsed);
    await renderAndCheck();
    p.run('_toggleStageCollapse(0)');
    expected[0]=!expected[0];
    await renderAndCheck();
  });
}

test('Global offers controls for the observed process, execution and acceptance state', () => {
  const tree=fs.readFileSync(path.join(server,'static/share/agents.js'),'utf8');
  const context=vm.createContext({});
  vm.runInContext(tree.slice(tree.indexOf('function taskActions('),tree.indexOf('function entry(')),context);
  const actions=(process_status,status,extra={})=>Array.from(context.taskActions({
    process_status,status,cmd_api:{status:'running'},...extra,
  }));
  assert.deepEqual(actions('waiting','queued'),['cancel']);
  assert.deepEqual(actions('preparing','preparing'),['cancel']);
  assert.deepEqual(actions('running','running'),['pause','cancel']);
  assert.deepEqual(actions('running','paused'),['continue','cancel']);
  assert.deepEqual(actions('running','waiting_human'),['cancel']);
  assert.deepEqual(actions('running','pausing'),['cancel']);
  assert.deepEqual(actions('stopping','stopping'),[]);
  assert.deepEqual(actions('failed','failed'),['continue']);
  assert.deepEqual(actions('stopped','cancelled',{continuation:{status:'pending'}}),[]);
  assert.deepEqual(actions('stopped','succeeded',{task_outcome:'succeeded',evidence_status:'accepted'}),[]);
});

test('Sub guidance keeps Tab navigation and cannot enter runtime chat mode', () => {
  const p=page(agentHtml,'function _consoleChatToggleAvailable()', 'function _setRuntimeBusy(', {
    _runtimeBusy:false, _acItems:[], setTimeout(){},
  });
  p.context.document.documentElement={dataset:{role:'sub'}};
  p.elements['#runtime-autocomplete']={style:{display:'none'}};
  assert.equal(p.run('_consoleChatToggleAvailable()'),false);
  p.run("handleCmdKeydown({key:'Tab'})");
  p.context.document.documentElement.dataset.role='single';
  assert.equal(p.run('_consoleChatToggleAvailable()'),true);
});

test('Open follows task execution state even without a current heartbeat', () => {
  const p = page(masterHtml, 'function openTarget(', '// ── Task/client warnings', {
    selfCmdApiAvailable: () => true, isOnlineAgent: agent => agent?.status === 'online',
  });
  const history='/task/history/?task=task-11&client=run';
  const progress='/agent/self/cmd/?sub_workspace=task-11%40DUT%40toffee-ut%40ut&task_id=task-11';
  const task = {task_id:'task-11',process_status:'stopped',actions:{progress,history}};
  const stale = {status:'online', cmd_api_tcp:'old', cmd_api_proxy:'/agent/old/cmd/'};
  for (const agent of [null, stale]) {
    assert.equal(p.context.openTarget(task, agent),progress);
    assert.equal(p.context.openTarget({...task, actions:{history}},agent),history);
  }
  const connect='/task/task-11/execution/run/cmd/';
  assert.equal(p.context.openTarget({actions:{connect}},null),connect);
  assert.equal(p.context.openTarget({actions:{}},stale),'');
  assert.equal(p.context.openTarget(null, stale), stale.cmd_api_proxy);
});

test('proxied recovery checks and resumes the same task through Master without rewinding', async () => {
  const requests = [], window = {location:{}};
  const mounted = agentHtml.replace(/(["'])\/api\//g, '$1/agent/self/cmd/api/');
  const p = page(mounted, 'function _relaunchQueryParams()', 'async function openRelaunchDialog()', {
    _subWorkspace: 'task-2@DUT@toffee-ut@ut', _relaunchTaskId: 'task-2',
    _selectedStageIndexes: () => [4], openModal(){}, _masterPath: path => path, window,
    masterFetch: async (url, options) => {
      requests.push([url, options]);
      return {status:'ok', task:{task_id:'task-2'}};
    }
  });
  const labels = {};
  for (const field of ['backend','config','stage','instruction']) {
    const label = labels[field] = {style:{}};
    p.elements['#relaunch-' + field] = {closest:() => label};
  }
  await p.run('_fetchRelaunchStatus()');
  const status = new URL(requests[0][0], 'http://localhost');
  assert.equal(status.pathname, '/api/relaunch/status');
  assert.equal(status.searchParams.get('task_id'), 'task-2');
  assert.equal(status.searchParams.get('sub_workspace'), p.context._subWorkspace);
  const data = {task_id:'task-2', workspace_id:'task-2', workspace:{workspace_dir:'/tmp/task-2'},
    task:{agent_role:'super', client_id:'previous', evidence_status:'missing'}};
  p.context._openRelaunchDialog(data);
  assert.equal(labels.stage.style.display, 'none');
  assert.equal(labels.backend.style.display, 'none');
  await p.run('submitRelaunch()');
  assert.equal(requests[1][0], '/api/relaunch');
  assert.equal(requests[1][1].method, 'POST');
  assert.deepEqual(JSON.parse(requests[1][1].body), {task_id:'task-2',workspace_id:'task-2',expected_client_id:'previous'});
  assert.equal(window.location.href, '/task/?task_id=task-2');
  data.task.evidence_status = 'accepted';
  p.context._openRelaunchDialog(data);
  assert.equal(p.elements['#relaunch-stage'].value, '4');
  assert.equal(labels.stage.style.display, '');
  data.task.agent_role = 'single';
  p.context._openRelaunchDialog(data);
  assert.equal(labels.backend.style.display, '');
  assert.equal(labels.instruction.style.display, 'none');
});
