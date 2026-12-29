/** Drive the real Launch scheduler with an explicit clock and controlled HTTP replies. */
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../ucagent/interfaces/server/static/share/launch-progress.js'), 'utf8');
const create = vm.runInNewContext(source + '\ncreateLaunchProgress', {AbortController, URLSearchParams});

function fixture(get, saved=new Map()){
  const timers=new Map(), requests=[], events={}, details=[];
  const node=()=>({children:[], append(...items){this.children.push(...items);},
    replaceChildren(){this.children=[];},textContent:''});
  const content=node(), note=node();
  const panel={querySelector:name=>name==='[data-rows]'?content:note};
  const page={hidden:false,createElement:node,addEventListener:(name,handler)=>events[name]=handler};
  const tracker=create({panel,document:page,linkFor:t=>t.task_id+'/'+t.client_id,
    onFocus:(row,status,href)=>details.push([row.id,row.client,status,href]),
    storage:{getItem:key=>saved.get(key),setItem:(key,value)=>saved.set(key,value)},
    schedule:(callback,ms)=>{timers.set(callback,ms);return callback;},unschedule:callback=>timers.delete(callback),
    get:(path,options)=>{assert.equal(options.method,undefined);assert.equal(options.cache,'no-store');
      requests.push(path);return get(path,options);}});
  return {tracker,panel,details,requests,timers,saved,note,content,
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

test('task details persist only the selected execution and reopen its history after resume',async()=>{
  const first=fixture(()=>assert.fail());
  first.tracker.restore('/root');
  first.tracker.track({...task('t1','first','queued'),launch_summary:{files:[{name:'private.v'}]},
    resolved_command:['ucagent','run']},false,true);
  assert.equal(first.panel.hidden,true);
  assert.deepEqual(first.details.at(-1),['t1','first','Queued','t1/first']);
  assert.deepEqual(JSON.parse(first.saved.get('ucagent.launch.receipts')),
    {root:'/root',focus:['t1','first'],receipts:[['t1','first']]});

  const other=fixture(()=>assert.fail(),first.saved);
  other.tracker.restore('/other');
  assert.equal(other.details.length,0);
  assert.equal(other.timers.size,0);
  const restored=fixture(path=>({task:path.includes('/execution/')?
    task('t1','first','failed',true):task('t1','next','accepted',true)}),first.saved);
  restored.tracker.restore('/root');
  await restored.tick();
  assert.deepEqual(restored.requests,[
    '/api/task/t1?include_logs=false&include_launch=true','/api/task/t1/execution/first']);
  assert.deepEqual(restored.details.at(-1),['t1','first','Failed','/task/history/?task=t1&client=first']);
  assert.equal(restored.timers.size,0);
});

test('dismiss keeps the open receipt polling until the operator creates another task',async()=>{
  const f=fixture(()=>({task:task('t1','c','accepted',true)}));
  f.tracker.restore('/root');
  f.tracker.track(task('t1','c','queued'),false,true);
  f.tracker.track(task('t2','b','queued'),true);
  f.tracker.track(task('t3','r','running'));
  assert.equal(f.panel.hidden,false);
  f.tracker.clear(true);
  assert.equal(f.content.children.length,2);
  f.tracker.clear();
  assert.equal(f.panel.hidden,true);
  assert.deepEqual(JSON.parse(f.saved.get('ucagent.launch.receipts')),
    {root:'/root',focus:['t1','c'],receipts:[['t1','c']]});
  f.tracker.unfocus();
  assert.equal(f.panel.hidden,false);
  assert.deepEqual(JSON.parse(f.saved.get('ucagent.launch.receipts')),
    {root:'/root',receipts:[['t1','c']]});
  const count=f.details.length;
  await f.tick();
  assert.equal(f.details.length,count);
  assert.deepEqual(f.requests,['/api/task/t1?include_logs=false']);
  assert.match(f.text(),/Verified/);
  assert.equal(f.timers.size,0);
});
