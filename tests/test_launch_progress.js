/** Drive the real Launch scheduler with an explicit clock and controlled HTTP replies. */
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../ucagent/interfaces/server/static/share/launch-progress.js'), 'utf8');
const create = vm.runInNewContext(source + '\ncreateLaunchProgress', {AbortController, URLSearchParams});

function fixture(get, saved=new Map()){
  const timers=new Map(), requests=[], events={};
  const node=()=>({children:[], append(...items){this.children.push(...items);},
    replaceChildren(){this.children=[];},textContent:''});
  const content=node(), note=node();
  const panel={querySelector:name=>name==='[data-rows]'?content:note};
  const page={hidden:false,createElement:node,addEventListener:(name,handler)=>events[name]=handler};
  const tracker=create({panel,document:page,linkFor:t=>t.task_id+'/'+t.client_id,
    storage:{getItem:key=>saved.get(key),setItem:(key,value)=>saved.set(key,value)},
    schedule:(callback,ms)=>{timers.set(callback,ms);return callback;},unschedule:callback=>timers.delete(callback),
    get:(path,options)=>{assert.equal(options.method,undefined);assert.equal(options.cache,'no-store');
      requests.push(path);return get(path,options);}});
  return {tracker,requests,timers,saved,note,content,
    show(visible){page.hidden=!visible;events.visibilitychange();},
    text(){return content.children.map(row=>row.children.filter(s=>typeof s==='string').join('')).join('\n');},
    async tick(){
      assert.equal(timers.size,1);
      const callback=timers.keys().next().value;
      timers.delete(callback);
      await callback();
    }};
}
const task=(id,client,state,terminal=false)=>({task_id:id,client_id:client,management_root:'/root',
  process_status:'running',progress:{state,terminal},env:{API_KEY:'do-not-store'}});

test('refresh keeps only confirmed identities and follows the precise historical execution',async()=>{
  const f=fixture(()=>assert.fail('no request before timer'));
  f.tracker.restore('/root');
  f.tracker.track(task('t1','first','preparing'));
  assert.deepEqual(JSON.parse([...f.saved.values()][0]),{root:'/root',receipts:[['t1','first']]});
  const other=fixture(()=>assert.fail(),f.saved);
  other.tracker.restore('/other');
  assert.equal(other.timers.size,0);
  const tab=fixture(path=>({task:path.includes('/execution/')?task('t1','first','verification_failed',true):
    task('t1','next','accepted',true)}),f.saved);
  tab.tracker.restore('/root');
  await tab.tick();
  assert.deepEqual(tab.requests,['/api/task/t1?include_logs=false','/api/task/t1/execution/first']);
  assert.match(tab.text(),/Verification failed.*Earlier execution/);
  assert.doesNotMatch(tab.text(),/Verified/);
  assert.equal(tab.content.children[0].children[0].href,'/task/history/?task=t1&client=first');
  assert.equal(tab.timers.size,0);
});

test('one timer, offline backoff, failed authentication, visibility and late replies',async()=>{
  let resolve;
  const f=fixture(async path=>{
    if(f.requests.length===1)return new Promise(done=>{resolve=done;});
    if(f.requests.length===2)throw Error('offline');
    throw Object.assign(Error('denied'),{status:401});
  });
  f.tracker.restore('/root');
  f.tracker.track(task('t','run','preparing'));
  const pending=f.tick();
  await f.tracker.refresh();
  assert.equal(f.requests.length,1);
  f.show(false);
  resolve({task:task('t','run','accepted',true)});
  await pending;
  assert.match(f.text(),/Preparing/);
  assert.equal(f.timers.size,0);
  f.show(true);
  await f.tick();
  assert.match(f.note.textContent,/offline/);
  assert.equal([...f.timers.values()][0],7000);
  await f.tick();
  assert.match(f.note.textContent,/Sign in/);
  assert.equal(f.timers.size,0);
  f.tracker.clear();
  assert.equal(f.content.children.length,0);
});

test('batch takes a watermark, bounded snapshots and ordered changes through final verification',async()=>{
  const f=fixture(path=>{
    if(path==='/api/tasks?limit=1')return {watermark:7};
    if(path.includes('changes')){
      const after=Number(path.split('=')[1]);
      assert.ok([7,8,9].includes(after));
      const updated=task('t1','c',after<9?'verifying':'accepted',after===9);
      return {changes:[{task_id:'t1',task:updated}],has_more:after===7,cursor:after+1};
    }
    return {task:task(path.split('/')[3].split('?')[0],'c','running')};
  });
  f.tracker.restore('/root');
  for(let i=1;i<=12;i++)f.tracker.track(task('t'+i,'c','queued'),true);
  await f.tick();
  assert.equal(f.requests[0],'/api/tasks?limit=1');
  assert.equal(f.requests.filter(path=>path.includes('include_logs=false')).length,8);
  assert.deepEqual(f.requests.slice(-2),['/api/task-changes?after=7','/api/task-changes?after=8']);
  assert.match(f.text(),/awaiting verification/);
  assert.doesNotMatch(f.text(),/Verified/);
  await f.tick();
  assert.match(f.text(),/Verified/);
  assert.equal(f.requests.filter(path=>path.includes('include_logs=false')).length,12);
  f.tracker.clear(true);
  assert.equal(f.timers.size,0);
});
