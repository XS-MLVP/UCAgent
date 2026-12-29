/* Shared theme preferences and page chrome for UCAgent's web pages. */
(function(){
  var STORAGE_KEY = 'ucagent.theme';
  var META_REFRESH_MS = 30000;
  var listeners = [];
  var metaState = {
    version: 'unknown',
    startedAt: null,
    uptimeS: null,
    product: 'UCAgent'
  };
  var THEMES = {
    dark: {
      '--bg': '#0f1117',
      '--surface': '#1a1d26',
      '--surface2': '#22263a',
      '--surface3': '#171a21',
      '--bg2': '#1a1d25',
      '--bg3': '#22262f',
      '--bg4': '#2a2e3a',
      '--border': '#2e3248',
      '--text': '#e2e8f0',
      '--text-dim': '#8892a4',
      '--text-bright': '#f8fafc',
      '--accent': '#6366f1',
      '--accent-hover': '#818cf8',
      '--accent2': '#4f46e5',
      '--online': '#22c55e',
      '--offline': '#ef4444',
      '--ok': '#22c55e',
      '--err': '#ef4444',
      '--warn': '#f59e0b',
      '--green': '#36d399',
      '--red': '#f87272',
      '--yellow': '#fbbd23',
      '--orange': '#f97316',
      '--terminal-bg': '#0f1117',
      '--terminal-fg': '#c8cdd6',
      '--terminal-cursor': '#4f8ef7',
      '--terminal-selection': 'rgba(79,142,247,0.30)',
      '--theme-color': '#0f1117'
    },
    light: {
      '--bg': '#f4f7fb',
      '--surface': '#ffffff',
      '--surface2': '#eef3f9',
      '--surface3': '#e8eef6',
      '--bg2': '#ffffff',
      '--bg3': '#eef3f9',
      '--bg4': '#dde7f2',
      '--border': '#ccd7e6',
      '--text': '#182432',
      '--text-dim': '#5f738a',
      '--text-bright': '#0f172a',
      '--accent': '#2563eb',
      '--accent-hover': '#1d4ed8',
      '--accent2': '#1d4ed8',
      '--online': '#15803d',
      '--offline': '#dc2626',
      '--ok': '#16a34a',
      '--err': '#dc2626',
      '--warn': '#d97706',
      '--green': '#16a34a',
      '--red': '#dc2626',
      '--yellow': '#d97706',
      '--orange': '#ea580c',
      '--terminal-bg': '#f6f8fc',
      '--terminal-fg': '#1f2937',
      '--terminal-cursor': '#2563eb',
      '--terminal-selection': 'rgba(37,99,235,0.18)',
      '--theme-color': '#f4f7fb'
    },
    graphite: {
      '--bg': '#151a20',
      '--surface': '#202730',
      '--surface2': '#293341',
      '--surface3': '#1b222b',
      '--bg2': '#202730',
      '--bg3': '#293341',
      '--bg4': '#344154',
      '--border': '#3a4658',
      '--text': '#d7dee8',
      '--text-dim': '#95a4b8',
      '--text-bright': '#f3f6fb',
      '--accent': '#38bdf8',
      '--accent-hover': '#7dd3fc',
      '--accent2': '#0284c7',
      '--online': '#34d399',
      '--offline': '#f87171',
      '--ok': '#34d399',
      '--err': '#f87171',
      '--warn': '#fbbf24',
      '--green': '#34d399',
      '--red': '#f87171',
      '--yellow': '#fbbf24',
      '--orange': '#fb923c',
      '--terminal-bg': '#151a20',
      '--terminal-fg': '#d6dce5',
      '--terminal-cursor': '#38bdf8',
      '--terminal-selection': 'rgba(56,189,248,0.24)',
      '--theme-color': '#151a20'
    }
  };

  function themeNames(){
    return Object.keys(THEMES);
  }

  function getStoredTheme(){
    try {
      var stored = localStorage.getItem(STORAGE_KEY);
      if (Object.hasOwn(THEMES, stored)) return stored;
    } catch (err) {}
    return 'dark';
  }

  function ensureThemeMeta(){
    var meta = document.querySelector('meta[name="theme-color"]');
    if (!meta) {
      meta = document.createElement('meta');
      meta.name = 'theme-color';
      document.head.appendChild(meta);
    }
    return meta;
  }

  function ensureFavicon(){
    var link = document.querySelector('link[rel="icon"]');
    if (link) return;
    link = document.createElement('link');
    link.rel = 'icon';
    link.type = 'image/svg+xml';
    link.href = '/static/share/ucagent-favicon.svg';
    document.head.appendChild(link);
  }

  function applyTheme(name, persist){
    if (!Object.hasOwn(THEMES, name)) name = 'dark';
    var theme = THEMES[name];
    var root = document.documentElement;
    Object.keys(theme).forEach(function(key){
      root.style.setProperty(key, theme[key]);
    });
    root.dataset.theme = name;
    ensureThemeMeta().setAttribute('content', theme['--theme-color'] || theme['--bg']);
    ensureFavicon();
    if (persist !== false) {
      try { localStorage.setItem(STORAGE_KEY, root.dataset.theme); } catch (err) {}
    }
    listeners.slice().forEach(function(listener){
      try { listener(root.dataset.theme, theme); } catch (err) {}
    });
    updateThemeToggleUI();
    return root.dataset.theme;
  }

  /** Apply the browser's saved theme on load and when another tab changes it. */
  function initTheme(){
    applyTheme(getStoredTheme(), false);
    window.addEventListener('storage', syncStoredTheme);
  }

  /** Ignore unrelated storage updates and handle a cleared theme preference. */
  function syncStoredTheme(event){
    if (event.storageArea === localStorage && (event.key === STORAGE_KEY || event.key === null)) {
      applyTheme(getStoredTheme(), false);
    }
  }

  function getTheme(){
    return document.documentElement.dataset.theme || getStoredTheme();
  }

  function onThemeChange(listener){
    if (typeof listener === 'function') listeners.push(listener);
  }

  function formatDuration(seconds){
    if (seconds == null || !isFinite(seconds) || seconds < 0) return 'unavailable';
    seconds = Math.max(0, Math.floor(seconds));
    var days = Math.floor(seconds / 86400);
    var hours = Math.floor((seconds % 86400) / 3600);
    var minutes = Math.floor((seconds % 3600) / 60);
    var secs = seconds % 60;
    if (days > 0) return days + 'd ' + String(hours).padStart(2, '0') + 'h ' + String(minutes).padStart(2, '0') + 'm';
    if (hours > 0) return hours + 'h ' + String(minutes).padStart(2, '0') + 'm ' + String(secs).padStart(2, '0') + 's';
    return minutes + 'm ' + String(secs).padStart(2, '0') + 's';
  }

  function renderFooterText(){
    var footer = document.getElementById('uc-shell-footer');
    if (!footer) return;
    var uptimeText = metaState.startedAt
      ? formatDuration((Date.now() / 1000) - metaState.startedAt)
      : formatDuration(metaState.uptimeS);
    footer.innerHTML =
      '<strong>' + escapeHtml(metaState.product || 'UCAgent') + '</strong>' +
      ' <span>v' + escapeHtml(metaState.version || 'unknown') + '</span>' +
      ' <span>|</span> <span>Uptime ' + escapeHtml(uptimeText) + '</span>';
  }

  function escapeHtml(value){
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function createThemeToggle(){
    var wrap = document.createElement('div');
    wrap.className = 'uc-theme-toggle';
    wrap.setAttribute('role', 'group');
    wrap.setAttribute('aria-label', 'Theme switcher');
    themeNames().forEach(function(name){
      var button = document.createElement('button');
      button.type = 'button';
      button.dataset.theme = name;
      button.textContent = name.charAt(0).toUpperCase() + name.slice(1);
      button.addEventListener('click', function(){
        applyTheme(name, true);
      });
      wrap.appendChild(button);
    });
    return wrap;
  }

  function updateThemeToggleUI(){
    var current = getTheme();
    document.querySelectorAll('.uc-theme-toggle button').forEach(function(button){
      var active = button.dataset.theme === current;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  /** Add the shared theme buttons to a page header. */
  function mountThemeToggle(selector){
    if (!selector) return;
    var host = typeof selector === 'string' ? document.querySelector(selector) : selector;
    if (!host) return;
    host.classList.add('uc-shell-actions');
    if (host.querySelector('.uc-theme-toggle')) return;
    host.appendChild(createThemeToggle());
    updateThemeToggleUI();
  }

  /** Refresh footer metadata while its page is active. */
  function fetchMeta(url, signal){
    if (!url || signal?.aborted) return;
    fetch(url, { credentials: 'same-origin', signal: signal })
      .then(function(resp){
        if (!resp.ok) throw new Error('meta fetch failed');
        return resp.json();
      })
      .then(function(payload){
        if (signal?.aborted) return;
        var data = payload && payload.data ? payload.data : payload || {};
        metaState.product = data.product || 'UCAgent';
        metaState.version = data.version || 'unknown';
        metaState.startedAt = typeof data.started_at === 'number' ? data.started_at : metaState.startedAt;
        metaState.uptimeS = typeof data.uptime_s === 'number' ? data.uptime_s : metaState.uptimeS;
        renderFooterText();
      })
      .catch(function(){
        if (!signal?.aborted) renderFooterText();
      });
  }

  /** Set up page chrome and tie polling to the supplied page lifetime. */
  function init(options){
    options = options || {};
    var signal = options.signal;
    if (signal?.aborted) return;
    document.body.classList.add('uc-shell-page');
    if (options.fixedFooter) document.body.classList.add('uc-shell-fixed-footer');
    initTheme();
    mountThemeToggle(options.actionsSelector);
    renderFooterText();
    var metaUrl = options.metaUrl || '/api/ui-meta';
    fetchMeta(metaUrl, signal);
    var footerTimer = setInterval(renderFooterText, 1000);
    var metaTimer = setInterval(function(){
      fetchMeta(metaUrl, signal);
    }, options.metaRefreshMs || META_REFRESH_MS);
    signal?.addEventListener('abort', function(){
      clearInterval(footerTimer);
      clearInterval(metaTimer);
    }, {once:true});
  }

  function taskSummary(task) {
    if (!task) return '';
    const facts = [
      [task.submission_source, task.agent_mode, task.auxiliary_workflow || task.workflow],
      [task.queue_position ? 'Queue #' + task.queue_position : '',
       task.resources?.length ? 'Resources ' + task.resources.join(', ') : '', task.preparation_progress],
      [task.awaiting_finalization ? 'Stages complete · awaiting finalization for verification' : task.progress?.state || task.task_outcome,
       task.evidence_status ? 'Evidence ' + task.evidence_status : ''],
      [task.failure?.phase, task.failure?.client_id, task.error || task.recovery?.issue?.summary,
       task.failure?.next_action || task.preparation_failure?.next_action],
      [task.evidence_error !== task.error ? task.evidence_error : '']
    ];
    return facts.map(line => line.filter(Boolean).join(' · ')).filter(Boolean).join('\n');
  }

  // A button always carries the exact execution that was rendered, even after a refresh.
  function taskButtons(task, showDestructive) {
    const actions = task.actions || {};
    const labels = {pause:'Pause', continue:'Continue', stop:'Stop', cancel:'Cancel', delete:'Delete Task'};
    return Object.keys(labels).filter(action => actions[action] &&
      (showDestructive || action === 'pause' || action === 'continue')).map(action => {
      const danger = ['stop', 'cancel', 'delete'].includes(action);
      return '<button type="button" class="btn btn-sm ' + (danger ? 'btn-danger' : 'btn-secondary') +
        '" data-action="' + action + '" data-task="' + escapeHtml(task.task_id) +
        '" data-client="' + escapeHtml(task.client_id) + '" data-workspace="' + escapeHtml(task.workspace_dir) +
        '" onclick="runTaskAction(this)">' + labels[action] + '</button>';
    }).join(' ');
  }

  async function runTaskAction(button, request) {
    const {task, client, workspace, action} = button.dataset;
    const prompts = {
      delete: 'Permanently delete ' + task + ' and all its executions?\n' + workspace +
        '\nThis removes the workspace, results, history and logs. This cannot be undone.',
      stop: 'Stop ' + task + '? Its workspace and progress will be kept.',
      cancel: 'Withdraw queued submission for ' + task + '? Existing progress will be kept.'
    };
    if (prompts[action] && !window.confirm(prompts[action])) return false;
    const id = encodeURIComponent(task);
    const query = '?expected_client_id=' + encodeURIComponent(client);
    const endpoint = '/api/task/' + id;
    button.disabled = true;
    try {
      if (action === 'delete') {
        await request(endpoint + query + '&permanent=true', {method:'DELETE'});
      } else {
        let url = endpoint + '/' + action;
        let body = {expected_client_id:client};
        if (action === 'pause' || action === 'continue') {
          url = '/task/' + id + '/execution/' + encodeURIComponent(client) + '/cmd/api/' +
            (action === 'pause' ? 'runtime/pause' : 'cmd') + query;
          if (action === 'continue') body = {cmd:'continue'};
        }
        const result = await request(url, {method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify(body)});
        if (['failed', 'cancelled'].includes(result.data?.state)) {
          throw new Error(result.data.error?.message || 'Command rejected');
        }
      }
      return true;
    } finally {
      button.disabled = false;
    }
  }

  window.UCAgentShell = {
    taskButtons: taskButtons,
    runTaskAction: runTaskAction,
    taskSummary: taskSummary,
    init: init,
    initTheme: initTheme,
    mountThemeToggle: mountThemeToggle,
    applyTheme: applyTheme,
    getTheme: getTheme,
    onThemeChange: onThemeChange,
    themes: THEMES
  };
})();
