// Account UI shares the existing settings panes and button styles.
(function accountMarkup(){
  // General desktop smoke tests audit commands and must never operate real accounts.
  if(window.__bridgeReadOnlySmoke && window.BRIDGE_ACCOUNT)window.BRIDGE_ACCOUNT.managed=false;
  const nav=document.getElementById('setnav'), panes=document.querySelector('#set .spane');
  const item=document.createElement('button'); item.className='snavitem'; item.dataset.pane='accounts'; item.textContent='账号';
  nav.insertBefore(item,nav.querySelector('.snone'));
  const pane=document.createElement('div');pane.id='account-panel';pane.className='pane';pane.dataset.pane='accounts';pane.setAttribute('role','tabpanel');
  pane.innerHTML=`<div class="sec first">
    <div class="account-heading"><h3>账号</h3><button id="account-add" hidden>添加账号</button></div>
    <p id="account-current">正在连接账号服务…</p>
    <div id="account-onboarding" hidden>
      <ol class="account-steps"><li>打开抖音官方登录窗口</li><li>用手机抖音扫码并确认</li><li>自动同步喜欢与收藏，完成后进入本地库</li></ol>
    </div>
    <div id="account-list"></div>
    <div class="ctl account-actions" data-search="同步 更新 重扫 收藏 喜欢 增量 全量同步收藏 首次导入全部">
      <button id="account-update" hidden>增量更新</button>
      <button class="ghost" id="account-sync" hidden>全量同步收藏</button>

    </div>
    <p class="account-sync-info" hidden>日常增量更新。全量同步收藏时，喜欢只补新增。</p>
    <div class="account-task">
      <p id="account-login-result" hidden></p>
      <p id="account-status" role="status" aria-live="polite" aria-atomic="true"></p>
      <div class="ctl account-task-actions">
        <button class="ghost" id="account-progress" hidden>查看进度</button>
        <button class="ghost" id="account-cancel" hidden disabled>取消任务</button>
        <button class="ghost" id="account-reconnect" hidden>重新连接</button>
      </div>
      <p id="account-notice"></p>
    </div>
  </div>`;
  panes.appendChild(pane);
  const guide=document.createElement('div');guide.id='account-guide';guide.setAttribute('role','dialog');guide.setAttribute('aria-modal','true');guide.setAttribute('aria-labelledby','account-guide-title');guide.hidden=true;
  guide.innerHTML=`<div class="sheet" tabindex="-1">
    <h2 id="account-guide-title">欢迎使用 Reva</h2>
    <p class="account-intro">首次登录会把收藏和喜欢全部导入本地。抖音里的内容保持不变。</p>
    <ol class="account-steps"><li>在手机上打开抖音，扫描官方窗口里的二维码。</li><li>在手机上确认登录。如需安全验证，在官方窗口完成。</li><li>Reva 会自动同步，完成后就能看视频。</li></ol>
    <p id="account-guide-meta" hidden></p>
    <p id="account-guide-login-result" hidden></p>
    <p id="account-guide-status" role="status" aria-live="polite" aria-atomic="true"></p>
    <p id="account-guide-notice"></p>
    <p id="account-guide-hint" role="status" hidden></p>
    <div class="row">
      <button id="account-guide-login">扫码登录</button>
      <button id="account-guide-verify" class="ghost" hidden>重试验证</button>
      <button id="account-guide-help" class="ghost" hidden>获取登录建议</button>
      <button id="account-guide-add" class="ghost" hidden>添加账号</button>
      <button id="account-guide-retry" hidden>继续同步 / 重试</button>
      <button id="account-guide-reconnect" hidden>重新连接</button>
      <button id="account-guide-enter" hidden>进入本地库</button>
      <button id="account-guide-later" class="ghost">稍后再说</button>
      <button id="account-guide-cancel" class="ghost" hidden disabled>取消任务</button>
    </div>
  </div>`;
  document.body.appendChild(guide);

  // This file loads before the library registers its window capture shortcuts.
  let closing=false;
  function guideKey(event){
    const escape=event.key==='Escape';
    if(guide.hidden&&!(escape&&closing))return;
    event.stopImmediatePropagation();
    if(event.type==='keyup'){
      if(escape)closing=false;
      return;
    }
    if(event.isComposing||event.keyCode===229)return;
    if(escape){
      event.preventDefault();closing=true;
      if(!guide.hidden)document.getElementById('account-guide-later').click();
    }else if(event.key==='Tab'){
      event.preventDefault();
      const buttons=Array.from(guide.querySelectorAll('button:not([hidden]):enabled'));
      const i=buttons.indexOf(document.activeElement);
      const next=event.shiftKey?(i<=0?buttons.length-1:i-1):(i+1)%buttons.length;
      buttons[next]?.focus();
    }else if(event.repeat&&(event.key==='Enter'||event.key===' '))event.preventDefault();
  }
  window.addEventListener('keydown',guideKey,true);
  window.addEventListener('keyup',guideKey,true);
  window.addEventListener('blur',()=>{closing=false;});
})();

async function bridgeAccountCommand(action){
  const config=window.BRIDGE_ACCOUNT;
  if(!config||!config.managed)return Promise.reject(new Error('本页没有账号配置'));
  const key=viewKey();
  if(window.bridgeServicesReady)await window.bridgeServicesReady();
  const response=await fetch('http://127.0.0.1:'+(config.managerPort||9022)+'/accounts/'+action,{
    method:'POST',headers:{'X-Bridge-Token':config.managerToken,'Content-Type':'application/json'},
    body:JSON.stringify({id:config.id})
  });
  const result=await response.json();
  if(!response.ok||!result.ok)throw new Error(result.message||'本地账号任务失败');
  rememberLibraryUpdate(result.task,action,key);
  return result;
}

// Installed by the progress module when the desktop account service is available.
let onAccountTask = () => {};
function initAccounts(){
  initAccounts.dispose?.();
  const config=window.BRIDGE_ACCOUNT;
  const get=id=>document.getElementById(id);
  const guide=get('account-guide'),panel=get('account-panel');
  const notice='隐藏、删除或私密作品可能无法获取，数量可能少于抖音显示。网络或登录失败会单独提示。';
  get('account-notice').textContent=notice;get('account-guide-notice').textContent=notice;
  if(!config || !config.managed){get('account-current').textContent='请从 Reva 桌面入口管理账号。';return;}
  const pageId=config.id;
  let snapshot=null,pending='',polling=false,disposed=false,offline=false,errorMessage='';
  let opener=null,setup=false,revision=0,helpTask='',lastStatus='',requestedSync=null;
  const help=get('account-update-help');
  if(help){
    help.querySelector('h3').textContent='更新喜欢与收藏';
    const texts=['增量更新只添加新作品。全量同步收藏会扫描全部收藏，喜欢只补新增。两个库都为空时，首次导入会读取全部收藏和喜欢。各模式均保留本地已有作品。','可随时取消；「继续同步 / 重试」保留原模式并从断点继续。新任务从第一页开始。','首次同步需验证账号。添加新账号会建立独立库，不改变旧库归属。'];
    help.querySelectorAll('p').forEach((p,i)=>{if(texts[i])p.textContent=texts[i];});
  }
  const needsImport=()=>!DATA.fav?.length && !DATA.like?.some(row=>!row.localLike);
  function syncChoices(){
    const first=needsImport();
    const label=first?'首次导入全部':'全量同步收藏';
    const hint=first?'导入全部收藏与喜欢':'喜欢只补新增';
    const fullLabel=updFullBtn.querySelector('.sidebar-update-copy strong');
    if(fullLabel){text(fullLabel,label);text(updFullBtn.querySelector('small'),hint);}
    else text(updFullBtn,label);
    updBtn.hidden=first;
    updFullBtn.title=label+' · '+hint;
    updFullBtn.setAttribute('aria-label',label);
    return first;
  }
  syncChoices();
  document.addEventListener('bridge:library-updated',syncChoices);
  const endpoint='http://127.0.0.1:'+(config.managerPort||9022);
  async function api(path,body){
    if(window.bridgeServicesReady)await window.bridgeServicesReady();
    if(disposed||!config.managed||config.id!==pageId)throw new Error('本页账号已变更，请重新打开本地库。');
    const response=await fetch(endpoint+path,{method:body?'POST':'GET',headers:{'X-Bridge-Token':config.managerToken,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{}),signal:AbortSignal.timeout(body?30000:8000)});
    const result=await response.json();
    if(!response.ok||!result.ok)throw new Error(result.message||'本地账号服务连接失败，请重试');
    return result;
  }
  function text(node,value){if(node.textContent!==value)node.textContent=value;}
  function button(id,visible,label,disabled=false){
    const node=get(id);
    node.hidden=!visible;node.disabled=disabled||!visible;
    if(label)text(node,label);
    return node;
  }
  function message(id,value,kind){
    const status=get(id);
    if(status.dataset.state!==kind)status.dataset.state=kind;
    if(status.lastMessage===value)return;
    status.lastMessage=value;
    const lines=value?value.split('\n'):[];
    status.replaceChildren(...lines.map((line,i)=>{
      const part=document.createElement('span');
      part.className=line.startsWith('任务账号：')?'account-owner':(i&&!lines[i-1].startsWith('任务账号：')?'account-detail':'account-message');
      part.textContent=line;return part;
    }));
  }
  function statusDot(state,title){
    if(lastStatus===state+title)return;
    lastStatus=state+title;setSyncStatus(state,title);
  }
  function openGuide(){
    if(!guide.hidden)return;
    opener=document.activeElement;
    get('account-status').setAttribute('aria-live','off');
    guide.hidden=false;
    const initial=pending?get('account-guide-later'):guide.querySelector('button:not([hidden]):enabled');
    initial?.focus();
  }
  function closeGuide(){
    guide.hidden=true;setup=false;requestedSync=null;
    get('account-status').setAttribute('aria-live','polite');
    const back=[opener,get('account-progress'),get('account-reconnect'),get('syncToggle'),get('setopen')]
      .find(el=>el?.isConnected&&!el.disabled&&el.getClientRects().length);
    back?.focus({preventScroll:true});opener=null;
  }
  function loginBody(account,force=false){
    if(!account)return {};
    return force&&account.verified?{id:account.id,force_qr:true}:{id:account.id};
  }
  function navigate(){if(window.chrome&&chrome.webview)chrome.webview.postMessage({bridgeAccounts:'reload'});else location.reload();}
  const running=task=>task?.state==='running'||task?.state==='cancelling';
  const find=id=>snapshot?.accounts?.find(a=>a.id===id);
  const pendingText={login:'正在请求打开抖音官方登录窗口…',verify:'正在核验原有登录状态…',check:'正在检查登录状态…',sync:'正在启动同步…',rebuild:'正在生成本地库…',cancel:'正在取消任务…',switch:'正在进入本地库…'};
  async function act(action,body={},show=false){
    const task=snapshot?.task;
    if(disposed||!snapshot||pending||offline||(action==='cancel'?task?.state!=='running':running(task)))return;
    const switching=action==='switch'&&typeof personalAccount!=='undefined'&&personalAccount;
    if(switching&&personalAction){toast('请等待个人数据操作完成。');return;}
    const watchExpiry=action==='sync'&&body.id===pageId&&!show&&guide.hidden&&body.mode!=='resume';
    const key=viewKey();
    revision++;setup=false;errorMessage='';requestedSync=null;
    pending=action==='login'&&body.id&&!body.force_qr?'verify':action;
    if(show)openGuide();
    paint();
    try{
      if(switching){
        saveWatchProgress(true);
        personalAction='switch';paintPersonalStatus();
        if(!await flushPersonal())throw new Error('个人数据还有更改待保存，请在设置中重试后切换账号。');
      }
      // The manager cancels globally. Never send a stale cancel for a replacement task.
      if(action==='cancel'){
        const latest=await api('/accounts');
        if(disposed)return;
        snapshot=latest;
        const now=latest.task;
        if(!task.id||now?.id!==task.id||now.account!==task.account||now.kind!==task.kind||now.state!=='running')return;
      }
      const result=await api('/accounts/'+action,body);
      if(disposed)return;
      rememberLibraryUpdate(result.task,action,key);
      if(watchExpiry&&result.task?.id!==task?.id)requestedSync=result.task?.id;
      snapshot=result;
      if(action==='switch')navigate();
    }catch(error){
      if(disposed)return;
      offline=error instanceof TypeError||error.name==='TimeoutError';
      errorMessage=offline?'':error.message;
      if(guide.hidden&&typeof toast==='function')toast(errorMessage||'账号服务连接中断，请在设置中重新连接。',{ms:10000});
    }finally{
      if(switching){personalAction='';paintPersonalStatus();}
      pending='';if(!disposed)paint();
    }
  }
  function lastSync(account){
    const time=new Date(account.last_sync_at*1000);
    return account.last_sync_at>0&&Number.isFinite(time.getTime())
      ?'上次同步 '+time.toLocaleString('zh-CN',{year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})
      :'暂无同步完成记录';
  }
  // Keep controls attached across progress updates and session checks.
  function paintRows(accounts,task,recovery,locked){
    const list=get('account-list');
    const rows=new Map(Array.from(list.children,row=>[row.dataset.account,row]));
    accounts.forEach((account,i)=>{
      const id=account.id,current=id===pageId;
      let row=rows.get(id);
      if(!row){
        row=document.createElement('div');row.className='account-row';row.dataset.account=id;
        row.innerHTML=`<span class="account-summary"><span class="account-label"></span><small class="account-last-sync"></small></span>
          <button class="ghost account-check">检查登录状态</button>
          <button class="ghost account-recovery" hidden>查看恢复选项</button>
          <button class="ghost account-verify"></button>`;
        row.querySelector('.account-check').onclick=()=>act('check',{id});
        row.querySelector('.account-recovery').onclick=showTask;
        if(!current){
          const choose=document.createElement('button');choose.textContent='切换';
          choose.onclick=()=>act('switch',{id});row.appendChild(choose);
        }
      }
      rows.delete(id);
      if(list.children[i]!==row)list.insertBefore(row,list.children[i]||null);
      row.dataset.current=String(current);
      const failed=task.kind==='login'&&task.state==='failed'&&task.account===id;
      const session=account.session||{};
      const label=failed?'本次登录未成功':({logged_in:'当前登录已验证',expired:'登录已失效',logged_out:'尚未登录'}[session.state]||'当前登录未确认');
      const name=row.querySelector('.account-label');
      text(name,account.name+(current?' · 本页':'')+(!account.verified?' · 待验证身份':'')+' · '+label);
      name.title=failed?task.message||'请查看恢复选项':session.message||'';
      text(row.querySelector('.account-last-sync'),lastSync(account));
      row.querySelector('.account-recovery').hidden=!(recovery&&task.account===id);
      const verify=row.querySelector('.account-verify');
      const legacyFailed=id==='legacy'&&!account.verified&&task.account===id&&['failed','cancelled'].includes(task.state);
      text(verify,legacyFailed?'添加新账号':account.verified?'重新扫码验证':'验证原有账号');
      verify.onclick=()=>act('login',legacyFailed?{}:loginBody(account,true),true);
      row.querySelectorAll('button').forEach(b=>{b.disabled=locked;});
    });
    rows.forEach(row=>row.remove());
  }
  const phases={
    precheck:['正在核验原有登录状态','请等待官方身份响应。'],
    opening:['正在打开登录窗口','正在打开抖音官方登录窗口…'],
    panel_ready:['登录窗口已打开','正在准备官方二维码…'],
    qr_loading:['正在加载二维码','请稍候，二维码加载后再扫码。'],
    qr_ready:['请用手机扫码确认','二维码已就绪，请用本人手机扫码确认。'],
    waiting_scan:['请用手机扫码确认','在手机抖音中打开扫一扫，扫描官方窗口的二维码并确认登录。'],
    security_check:['请完成抖音安全验证','请在官方窗口手动完成安全验证，完成后将继续核验。'],
    confirming_identity:['正在核验账号','正在等待官方身份确认，请保留登录窗口，无需重复扫码。'],
    success:['身份核验成功','正在保存账号资料，随后自动同步。'],
    cancelled:['登录已停止','正在结束登录任务…'],
    failed:['登录未完成','正在获取失败原因…']
  };
  const failures={
    session_expired:['请重新登录抖音','请重新扫码并在手机上确认。'],
    security_check:['安全验证未完成','请重新扫码，在官方窗口手动完成安全验证。'],
    network_error:['暂时无法连接抖音','请检查网络，若访问受限请稍后再试。'],
    identity_mismatch:['登录账号不匹配','请用原账号扫码。使用其他账号请从设置中添加账号。'],
    identity_error:['暂时无法确认登录状态','请稍后重试验证，或重新扫码。'],
    login_timeout:['登录等待超时','请重新打开扫码窗口，及时扫码并在手机上确认。']
  };
  function describe(task,loginRequired,legacyFailed){
    const p=task.progress||{},kind=task.kind,state=task.state;
    if(offline)return ['账号服务连接中断','请重新连接以确认任务状态。本地库仍可浏览。','offline'];
    if(pending)return ['正在处理请求',pendingText[pending],pending];
    if(errorMessage&&!running(task))return ['操作未完成',errorMessage,'failed'];
    if(state==='cancelling')return ['正在取消任务','请等待任务停止。',state];
    if(state==='duplicate')return ['账号已存在','账号已存在，请切换到该账号。',state];
    if(task.code==='page_failed')return ['本地库页面生成失败',task.message||'登录成功，请重试生成本地库。','failed'];
    if(loginRequired)return ['抖音登录已失效','请重新扫码登录后再更新。本地库仍可浏览。','failed'];
    if(kind==='sync'){
      const mode=p.mode||task.mode;
      const title=mode==='incremental'?'增量同步':mode==='full'?'全量同步收藏':mode==='initial'?'首次导入':'同步';
      if(state==='running'){
        let detail='正在准备同步…';
        if(p.state!=='complete'&&p.state!=='failed'){
          if(p.kind==='verify')detail='正在验证任务账号…';
          if(p.kind==='build')detail='正在生成本地库…';
          if(['likes','favorites'].includes(p.kind))detail='正在同步'+(p.kind==='likes'?'喜欢':'收藏')+' · '+(p.pages||0)+' 页 / 收到 '+(p.received||0)+' 条（未去重）';
        }
        return ['正在'+title,detail,'sync'];
      }
      if(state==='complete'){
        const c=p.counts;
        const counts=c&&Number.isFinite(c.favorites)&&Number.isFinite(c.likes)
          ? '。'+(mode==='incremental'?'新增':'获取')+'收藏 '+c.favorites+' 条，'+(mode==='initial'?'获取':'新增')+'喜欢 '+c.likes+' 条。':'';
        return ['同步完成','同步完成 · '+title+counts,'complete'];
      }
      if(state==='cancelled')return ['同步已暂停','已取消同步。本地库保留，可从断点继续。',state];
      return ['同步未完成','同步失败：'+(task.message||'请稍后重试')+'\n本地库保留，可继续同步 / 重试。','failed'];
    }
    if(kind==='login'){
      if(state==='running'){
        // The worker writes a string to progress.state. Also accept structured snapshots.
        const phase=p.phase||p.state?.phase||p.state;
        const [title,detail]=phases[phase]||phases.opening;
        return [title,phase==='precheck'&&p.message||detail,phase||'opening'];
      }
      if(state==='complete')return ['登录成功','正在准备自动同步喜欢与收藏…','success'];
      const cancelled=state==='cancelled';
      const [title,tip]=failures[task.code]||['暂时无法确认登录状态','请稍后重新扫码。'];
      let detail=cancelled?'已取消登录。原账号与本地库保留，可重新扫码。':task.message||title;
      if(legacyFailed)detail+='\n尚未确认原账号身份。可添加新账号建立独立库，原有本地库保留。';
      else if(!cancelled)detail+='\n'+tip;
      return [cancelled?'已取消登录':title,detail,state];
    }
    if(state==='cancelled')return ['任务已取消','任务已取消，本地库保留。',state];
    if(kind==='check')return ['登录状态检查',task.message||'正在检查登录状态…',state];
    if(kind==='rebuild')return [running(task)?'正在生成本地库':state==='complete'?'本地库已生成':'本地库生成失败',task.message||'正在生成本地库…',state];
    return ['欢迎使用 Reva','','idle'];
  }
  function paint(){
    const focused=document.activeElement;
    const accounts=snapshot?.accounts||[],task=snapshot?.task||{};
    if(!pending)onAccountTask(task,offline);
    const displayed=find(pageId),selected=find(snapshot?.active),owner=find(task.account);
    const target=task.state==='duplicate'?find(task.existing):owner;
    const busy=running(task),locked=!!pending||busy||offline;
    const recoverable=['failed','cancelled'].includes(task.state);
    const loginRequired=task.kind==='sync'&&task.state==='failed'&&task.code==='session_expired'&&owner?.session?.state==='expired';
    const recovery=owner?.verified&&(loginRequired||(task.kind==='login'&&recoverable));
    const legacyFailed=owner?.id==='legacy'&&!owner.verified&&recoverable;
    const login=task.login_result;
    const loginSucceeded=login?.state==='success'&&login.account===owner?.id&&!!owner&&!loginRequired;
    const pageFailed=loginSucceeded&&task.code==='page_failed';
    const retryBuild=pageFailed||(task.kind==='rebuild'&&recoverable&&!!owner);
    const retrySync=task.kind==='sync'&&recoverable&&owner?.verified&&!loginRequired;
    const session=displayed?.session?.state;
    const otherTask=displayed?.verified&&task.account&&task.account!==pageId;
    const completed=task.kind==='sync'&&task.state==='complete';
    const failed=task.state==='failed'||pageFailed;
    const syncState=offline||errorMessage?'error':otherTask||busy||pending?'warning':failed?'error'
      :session==='expired'||session==='logged_out'||task.state==='cancelled'?'warning'
      :completed||displayed?.verified&&session==='logged_in'?'ready':'warning';
    statusDot(syncState,offline?'账号服务连接中断':otherTask?'其他账号任务待处理':pending||busy?'正在处理账号任务'
      :syncState==='error'?'同步或账号任务失败':syncState==='warning'?'同步已暂停或登录待确认':'就绪');
    let current=displayed?'本页账号：'+displayed.name:'本页尚未登录账号';
    if(selected&&selected.id!==pageId)current+=' · 待进入账号：'+selected.name;
    text(get('account-current'),snapshot?current:'暂时无法读取账号');
    if(displayed)paintRows([displayed,...accounts.filter(a=>a!==displayed)],task,recovery,locked);
    else paintRows(accounts,task,recovery,locked);
    const first=!!snapshot&&!accounts.length;
    get('account-onboarding').hidden=!first;
    panel.dataset.first=String(first);
    get('account-current').hidden=!!displayed&&accounts.length===1&&(!selected||selected.id===pageId);
    get('account-notice').hidden=first&&!task.kind;
    const add=get('account-add');
    const addHost=panel.querySelector(first?'.account-actions':'.account-heading');
    if(add.parentNode!==addHost)addHost.append(add);
    panel.querySelector('.account-sync-info').hidden=!displayed;
    button('account-add',!!snapshot,first?'扫码登录':'添加账号',locked).classList.toggle('ghost',!first);
    const needsLogin=!!displayed&&(!displayed.verified||session==='expired'||session==='logged_out'||recovery&&owner.id===pageId);
    const verifyCurrent=panel.querySelector('[data-current="true"] .account-verify');
    if(verifyCurrent)verifyCurrent.classList.toggle('ghost',!needsLogin);
    const initial=needsImport();
    button('account-update',!!displayed&&!needsLogin&&!initial,'增量更新',locked);
    button('account-sync',!!displayed&&!needsLogin,initial?'首次导入全部':'全量同步收藏',locked);
    text(panel.querySelector('.account-sync-info'),needsLogin
      ? '验证后会自动同步喜欢和收藏。你也可以继续浏览本地库。'
      : initial?'首次导入会读取全部收藏与喜欢，中断后可继续。':'日常增量更新。全量同步收藏时，喜欢只补新增。');
    button('account-progress',!!task.kind&&!offline&&!errorMessage&&!recovery,busy?'查看进度':recoverable||pageFailed?'查看恢复选项':'查看结果',!!pending);
    const cancel=!!task.id&&task.state==='running'&&!pending&&!offline;
    for(const prefix of ['account','account-guide']){
      button(prefix+'-cancel',busy&&!offline,task.state==='cancelling'||pending==='cancel'?'正在取消…':'取消任务',!cancel);
      button(prefix+'-reconnect',offline,'重新连接');
      const result=get(prefix+'-login-result');
      result.hidden=!loginSucceeded||!!pending||offline;
      text(result,loginSucceeded?'登录成功 · '+owner.name:'');
    }
    const [title,detail,stage]=describe(task,loginRequired,legacyFailed);
    const showOwner=target&&!pending&&!offline&&!errorMessage;
    const value=(showOwner?'任务账号：'+target.name+'\n':'')+detail;
    const state=offline||errorMessage||pageFailed?'failed':pending?'running':task.state||'idle';
    message('account-status',value,state);
    // A rejected command leaves the previous task in the snapshot. Its actions
    // belong to the previous owner and must not appear as retries for this error.
    const rejected=!!errorMessage&&!busy&&!offline;
    const canAct=!locked&&!rejected;
    const onboarding=setup&&canAct&&!displayed?.verified;
    const welcome=(onboarding||!task.kind)&&!locked&&first&&!rejected;
    guide.dataset.phase=welcome?'login':!onboarding&&task.kind==='sync'&&!loginRequired?'sync':'account';
    guide.dataset.stage=onboarding?'setup':stage;
    guide.querySelector('.account-intro').hidden=!welcome;
    guide.querySelector('.account-steps').hidden=!welcome;
    get('account-guide-notice').hidden=!welcome&&guide.dataset.phase!=='sync';
    text(get('account-guide-title'),onboarding?(first?'欢迎使用 Reva':'验证本页账号'):title);
    const meta=get('account-guide-meta');
    meta.hidden=!recovery||!canAct||onboarding;
    if(!meta.hidden)text(meta,(owner.id===pageId?'当前账号 ':'任务账号 ')+owner.name+' · '+lastSync(owner));
    get('account-guide-status').toggleAttribute('data-recovery',!meta.hidden);
    message('account-guide-status',onboarding?(first?'':'请先验证本页账号，或添加新账号建立独立库。旧库归属不变，扫码确认后自动同步。'):value,onboarding?'info':state);
    const loginAllowed=onboarding||!task.kind||loginRequired||task.kind==='login'&&recoverable;
    button('account-guide-login',canAct&&loginAllowed,onboarding&&displayed?'验证原有账号':recovery?'重新扫码登录':legacyFailed?'添加新账号':'扫码登录');
    button('account-guide-add',canAct&&(onboarding||!task.kind)&&!!displayed);
    button('account-guide-verify',canAct&&!onboarding&&!!recovery&&!loginRequired);
    button('account-guide-retry',canAct&&!onboarding&&(retryBuild||retrySync||task.kind==='check'&&recoverable&&!!owner),retryBuild?'重试生成本地库':task.kind==='check'?'重新检查':'继续同步 / 重试');
    const local=offline||recoverable&&target?.id===pageId;
    button('account-guide-enter',!rejected&&!pending&&!onboarding&&(offline||!busy&&!!target&&task.kind!=='check'&&(recoverable||completed||task.state==='duplicate'||task.kind==='rebuild'||pageFailed)),
      local?'返回本地库':task.state==='duplicate'?'进入已存在账号':'进入本地库').classList.toggle('ghost',!!recoverable||pageFailed);
    text(get('account-guide-later'),busy||pending?'收起进度':welcome?'稍后再说':'关闭');
    const canHelp=canAct&&!onboarding&&snapshot?.login_help_available===true&&task.kind==='login'&&task.state==='failed'&&!!task.id;
    button('account-guide-help',canHelp,null,helpTask===task.id);
    const hint=get('account-guide-hint');
    if(!canHelp||hint.dataset.task!==task.id){hint.hidden=true;text(hint,'');}
    if(!guide.hidden&&guide.contains(focused)&&(focused.hidden||focused.disabled))get('account-guide-later').focus({preventScroll:true});
    if(guide.hidden&&focused===get('account-reconnect')&&!offline)get('account-add').focus({preventScroll:true});
    // A historical failure, a task on another account or an ordinary network
    // failure must never turn into a surprise sign-in dialog on startup.
    if(requestedSync&&!pending&&!offline&&(task.id!==requestedSync||!busy)){
      const ours=task.id===requestedSync&&task.account===pageId&&task.kind==='sync';
      requestedSync=null;
      if(ours&&loginRequired&&guide.hidden)openGuide();
      else if(ours&&failed&&guide.hidden)toast('同步未完成：'+(task.message||'请在设置中重试'),{ms:10000});
    }
  }
  function showTask(){setup=false;errorMessage='';paint();openGuide();}
  function scan(mode,showProgress=false){
    if(!snapshot||offline){toast('账号服务暂不可用，请在设置中重新连接。',{ms:5000});return;}
    if(pending||running(snapshot.task)){showTask();return;}
    if(!find(pageId)?.verified){setup=true;paint();openGuide();return;}
    act('sync',{id:pageId,mode:needsImport()?'initial':mode},showProgress);
  }
  get('account-progress').onclick=showTask;
  get('account-add').onclick=()=>act('login',{},true);
  get('account-update').onclick=()=>scan('incremental',true);
  get('account-sync').onclick=()=>scan('full',true);
  get('account-guide-add').onclick=()=>act('login');
  get('account-guide-login').onclick=()=>{
    const task=snapshot.task||{};
    const account=setup||!task.kind?find(pageId):find(task.account);
    const failedLegacy=!setup&&account?.id==='legacy'&&!account.verified&&['failed','cancelled'].includes(task.state);
    act('login',failedLegacy?{}:loginBody(account,true));
  };
  get('account-guide-verify').onclick=()=>{
    const account=find(snapshot.task.account);
    if(account?.verified)act('login',loginBody(account));
  };
  get('account-guide-help').onclick=async()=>{
    const button=get('account-guide-help'),hint=get('account-guide-hint'),id=snapshot.task.id;
    if(button.hidden||button.disabled)return;
    helpTask=id;button.disabled=true;hint.dataset.task=id;hint.hidden=false;text(hint,'正在获取建议…');
    try{
      const result=await api('/accounts/login-help',{task_id:id});
      if(!disposed&&snapshot.task.id===id)text(hint,result.hint);
    }catch{
      if(!disposed&&snapshot.task.id===id)text(hint,'暂时无法获取建议，仍可手动重试。');
    }finally{if(helpTask===id)helpTask='';if(!disposed)paint();}
  };
  get('account-guide-retry').onclick=()=>{
    const task=snapshot.task,id=task.account;
    if(!find(id))return;
    if(task.code==='page_failed'||task.kind==='rebuild')act('rebuild',{id});
    else if(task.kind==='check')act('check',{id});
    else if(task.kind==='sync'&&find(id).verified)act('sync',{id,mode:'resume'});
  };
  get('account-cancel').onclick=get('account-guide-cancel').onclick=()=>act('cancel');
  get('account-guide-later').onclick=closeGuide;
  get('account-guide-enter').onclick=()=>{
    const task=snapshot?.task||{},id=task.state==='duplicate'?task.existing:task.account;
    if(offline||id===pageId&&['failed','cancelled'].includes(task.state)){
      closeGuide();if(typeof closeSet==='function')closeSet();return;
    }
    if(find(id))act('switch',{id});
  };
  updBtn.onclick=()=>scan('incremental');
  updFullBtn.onclick=()=>scan('full');
  // A GET that predates a command must never replace its result. Polls only read
  // local state, including after reconnect and when a dismissed task finishes.
  async function poll(){
    if(disposed||pending||polling)return;
    const version=revision;
    polling=true;
    try{
      const state=await api('/accounts');
      if(disposed||version!==revision)return;
      if(snapshot?.task?.id!==state.task?.id||running(state.task))errorMessage='';
      snapshot=state;offline=false;
      if(running(state.task)||find(pageId)?.verified)setup=false;
    }catch{
      if(!disposed&&version===revision)offline=true;
    }finally{
      polling=false;
      if(!disposed&&version===revision)paint();
    }
  }
  get('account-reconnect').onclick=get('account-guide-reconnect').onclick=poll;
  const timer=setInterval(poll,1500);
  initAccounts.dispose=()=>{disposed=true;clearInterval(timer);document.removeEventListener('bridge:library-updated',syncChoices);};
  poll();
}
queueMicrotask(initAccounts);
