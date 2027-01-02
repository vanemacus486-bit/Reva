// Account-scoped structured progress. The PNG channel remains the offline fallback.
(function bridgeOperations(){
  'use strict';
  const config = window.BRIDGE_ACCOUNT;
  if (!config || !config.managed || window.__bridgeReadOnlySmoke) return;
  let timer = null, stopped = false, busy = false, failures = 0, structuredAt = 0;
  let watched = false, lastTerminal = '', accountTaskId = '', disconnected = false;
  let finishedId = '';
  const noticeKey = 'bridge.notifications.' + String(config.id || 'legacy');
  let savedNotices = [];
  try { savedNotices = JSON.parse(localStorage.getItem(noticeKey) || '[]'); } catch (_) {}
  const seen = new Set(Array.isArray(savedNotices) ? savedNotices.slice(-200).map(String) : []);
  const legacyProgress = typeof lookProgress === 'function' ? lookProgress : null;
  if (legacyProgress) lookProgress = function(){
    if (!disconnected && Date.now() - structuredAt > 20000) return legacyProgress.apply(this, arguments);
  };
  async function request(path){
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4500);
    try {
      const response = await fetch('http://127.0.0.1:' + (config.managerPort || 9022) + path, {
        headers:{'X-Bridge-Token':config.managerToken}, signal:controller.signal, cache:'no-store'
      });
      if (!response.ok) throw new Error('service');
      return await response.json();
    } finally { clearTimeout(timeout); }
  }
  function resetUpdateUi(){
    if (typeof updRunning !== 'undefined') updRunning = false;
    if (typeof updStage !== 'undefined') updStage = 0;
    updT.textContent = '';
    updLbl.textContent = '';
    updLbl.removeAttribute('title');
    if (typeof setBusy === 'function') setBusy(false);
    if (typeof hideUpd === 'function') hideUpd(0);
  }
  // /accounts drives the status dot. Consume its terminal snapshot immediately,
  // even when /progress is delayed, unavailable or still serving the last phase.
  onAccountTask = (task, offline) => {
    const reconnect = disconnected && !offline;
    disconnected = offline;
    if (offline || (task.account && task.account !== config.id)) {
      progressProbe++;
      if (watched || updRunning) resetUpdateUi();
      watched = false;
      return;
    }
    if (!task.kind && task.state !== 'idle') return;
    const changed = accountTaskId !== (task.id || '');
    accountTaskId = task.id || '';
    if (task.kind) structuredAt = Date.now();
    if (task.state === 'running' || task.state === 'cancelling') {
      if (changed || reconnect) {
        if (watched || updRunning) resetUpdateUi();
        watched = false;
        if (!busy && !stopped) { clearTimeout(timer); timer = setTimeout(poll, 0); }
      }
      return;
    }
    paint({task});
  };
  function paint(result){
    if (disconnected || !result || result.ok === false) return;
    const task = result.task || {}, progress = result.progress || {};
    if (accountTaskId && task.id && task.id !== accountTaskId) return;
    if ([result.account, task.account, progress.account].some(id => id && id !== config.id)) return;
    if (!task.kind){
      // 服务重启后可能只返回 idle。仅收掉由本轮账号任务开启的进度，保留独立构建的 PNG 通道。
      if (watched && task.state === 'idle'){
        watched = false;
        resetUpdateUi();
        checkFresh();
      }
      return;
    }
    // 文件中的阶段可晚于任务状态到达，任务管理器才知道进程是否已经退出。
    const state = Object.assign({}, task, progress, {state:task.state || progress.state});
    if (!state.state && !state.stage && !state.message) return;
    structuredAt = Date.now();
    // 忽略账号服务响应之前发起、之后才返回的旧 PNG 读取。
    if (typeof progressProbe !== 'undefined') progressProbe++;
    const active = ['running','pending','starting','cancelling'].includes(state.state);
    const failed = ['failed','error'].includes(state.state);
    const complete = state.state === 'complete';
    const syncLike = task.kind === 'sync' || task.kind === 'rebuild';
    const idKey = String(task.id || '') + '|' + task.kind;
    if (active) {
      if (task.id && task.id === finishedId) return;
      lastTerminal = '';
      if (!syncLike) {
        const visible = typeof updBox !== 'undefined' && updBox.classList.contains('on');
        if (watched || visible || (typeof updRunning !== 'undefined' && updRunning)) resetUpdateUi();
        watched = false;
        return;
      }
      watched = true;
      if (typeof updRunning !== 'undefined' && !updRunning) {
        if (typeof started !== 'undefined') started = Date.now() - Math.max(0, Number(state.elapsed_seconds) || 0) * 1000;
        updRunning = true;
      }
      if (typeof updStage !== 'undefined') updStage = 0;
      if (typeof setBusy === 'function') setBusy(true);
      if (typeof showUpd === 'function') showUpd();
      const label = document.querySelector('#updbar .lbl') ||
        (typeof updLbl !== 'undefined' ? updLbl : null);
      const elapsed = typeof updT !== 'undefined' ? updT : null;
      if (label) {
        label.classList.toggle('bad', failed);
        const count = Number(state.count == null ? state.processed : state.count);
        const fallback = task.kind === 'rebuild' ? '正在生成本地库…' : '正在同步';
        label.textContent = String(state.message || state.stage_label || state.error || fallback).slice(0, 240)
          + (Number.isFinite(count) && count > 0 ? ' · 已处理 ' + count : '');
        label.title = label.textContent;
      }
      const seconds = Number(state.elapsed_seconds == null ? state.elapsed : state.elapsed_seconds);
      if (elapsed && Number.isFinite(seconds) && seconds >= 0) {
        elapsed.textContent = Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2,'0');
      }
      return;
    }
    if (syncLike && task.id) finishedId = task.id;
    const latest = syncLike ? takeLibraryUpdate(task) : null;
    const terminalKey = idKey + '|' + String(state.state || 'idle');
    if (terminalKey === lastTerminal && !watched && !updRunning && !latest) return;
    lastTerminal = terminalKey;
    const shouldFinish = latest || watched || (typeof updRunning !== 'undefined' && updRunning);
    watched = false;
    if (syncLike && shouldFinish && (complete || failed)) {
      if (typeof updStage !== 'undefined') updStage = failed ? 5 : 0;
      if (failed && typeof updRunning !== 'undefined' && !updRunning) {
        if (typeof started !== 'undefined') started = Date.now();
        updRunning = true;
      }
      if (failed && typeof showUpd === 'function') showUpd();
      if (typeof finishUpdate === 'function') finishUpdate(latest);
      else resetUpdateUi();
      if (failed && task.kind === 'rebuild') updLbl.textContent = '重建失败，可重试';
      if (failed && task.code === 'session_expired') updLbl.textContent = '登录已过期，请重新登录';
      return;
    }
    resetUpdateUi();
  }
  function notify(value){
    const items = Array.isArray(value) ? value : (value && (value.notifications || value.items)) || [];
    for (const item of items) {
      const id = String(item.id || '');
      if (!id || seen.has(id)) continue;
      seen.add(id);
      if (seen.size > 200) seen.delete(seen.values().next().value);
      try { localStorage.setItem(noticeKey, JSON.stringify([...seen])); } catch (_) {}
      const text = String(item.message || '本地库有新内容').slice(0,240);
      if (window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage({bridgeNotification:text});
      } else {
        const target = document.getElementById('account-status');
        if (target) target.textContent = text;
      }
    }
  }
  async function poll(){
    if (stopped || busy) return;
    busy = true;
    try {
      const result = await request('/progress?account=' + encodeURIComponent(config.id || 'legacy'));
      paint(result);
      try { notify(await request('/maintenance/notifications?account=' + encodeURIComponent(config.id || 'legacy'))); }
      catch (_) { /* Older manager can still provide structured progress. */ }
      failures = 0;
    } catch (_) { failures = Math.min(4, failures + 1); }
    finally {
      busy = false;
      const interval = watched && !failures ? 1200 : Math.min(60000, 6000 * Math.pow(2, failures));
      if (!stopped) timer = setTimeout(poll, document.hidden ? 30000 : interval);
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !busy && !stopped) { clearTimeout(timer); poll(); }
  });
  window.addEventListener('pagehide', () => { stopped = true; clearTimeout(timer); });
  timer = setTimeout(poll, 1800);
})();

(function bridgeRecycleCheck(){
  'use strict';
  if (window.__bridgeReadOnlySmoke) return;
  const sortBar = document.getElementById('sortBar');
  if (!sortBar) return;
  const account = window.BRIDGE_ACCOUNT?.id || 'legacy';
  const port = window.BRIDGE_ACCOUNT?.port || 9021;
  const token = window.BRIDGE_AUTH;
  let stopped = false, running = false, job = null, historyLoad = 0, offset = 0;
  let stopProbe = null, refreshedJob = null;
  const ownScope = () => !stopped && token === window.BRIDGE_AUTH &&
    account === (window.BRIDGE_ACCOUNT?.id || 'legacy') && port === (window.BRIDGE_ACCOUNT?.port || 9021);
  const active = () => !!token && ownScope();
  function button(id, label){
    const node = document.createElement('button');
    node.type = 'button'; node.className = 'ctool'; node.id = id; node.textContent = label;
    return node;
  }
  const controls = document.createElement('div');
  controls.id = 'recycleCheckTools';
  const check = button('recycleCheck', '检查恢复');
  const history = button('recycleCheckHistory', '检查记录');
  history.setAttribute('aria-haspopup', 'dialog');
  history.setAttribute('aria-controls', 'recycleCheckLog');
  const progress = document.createElement('span');
  progress.id = 'recycleCheckProgress';
  progress.setAttribute('role', 'status');
  controls.append(check, history, progress);
  sortBar.after(controls);

  const dialog = document.createElement('dialog');
  dialog.id = 'recycleCheckLog';
  dialog.setAttribute('aria-labelledby', 'recycleCheckLogTitle');
  const head = document.createElement('header');
  const title = document.createElement('h2');
  title.id = 'recycleCheckLogTitle'; title.textContent = '检查记录';
  const close = button('recycleCheckLogClose', '关闭');
  close.autofocus = true;
  head.append(title, close);
  const logStatus = document.createElement('p'); logStatus.setAttribute('role', 'status');
  const records = document.createElement('ol');
  const more = button('recycleCheckLogMore', '查看更多'); more.hidden = true;
  dialog.append(head, logStatus, records, more);
  document.body.append(dialog);
  close.onclick = () => dialog.close();
  dialog.addEventListener('close', () => {
    // Ignore a queued close event if the dialog was already reopened.
    if (dialog.open) return;
    historyLoad++;
    records.replaceChildren();
    if (!controls.hidden && active()) history.focus();
  });
  for (const region of [controls, dialog]){
    region.addEventListener('keydown', e => e.stopPropagation());
    region.addEventListener('keyup', e => e.stopPropagation());
  }

  function paintControls(){
    check.disabled = running || !active();
    history.disabled = !active();
    check.textContent = job?.state === 'refresh_failed' ? '重试刷新' : '检查恢复';
  }
  window.bridgeRecycleView = visible => {
    controls.hidden = !visible;
    if (!ownScope()) {
      stopProbe?.();
      progress.textContent = '';
    }
    if ((controls.hidden || !active()) && dialog.open) dialog.close();
    paintControls();
    if (visible) followCheck(false);
  };

  async function request(action, args = {}){
    if (!active()) throw new Error('scope');
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 7000);
    try {
      const response = await bridgeFetch(RESOLVER + '/recycle/check', {
        method:'POST', cache:'no-store', signal:controller.signal,
        headers:{'Content-Type':'application/json'}, body:JSON.stringify({account, action, ...args})
      });
      const result = await response.json();
      if (!active() || result.account !== account || !response.ok || !result.ok) throw new Error('recycle');
      return result;
    } finally { clearTimeout(timer); }
  }

  function decode(url){
    return new Promise(resolve => {
      const video = document.createElement('video');
      if (typeof video.requestVideoFrameCallback !== 'function') return resolve(false);
      video.muted = video.defaultMuted = video.playsInline = true;
      video.volume = 0;
      video.preload = 'auto';
      let finished = false;
      const finish = success => {
        if (finished) return;
        finished = true;
        clearTimeout(timer);
        stopProbe = video.onerror = video.onloadedmetadata = null;
        video.cancelVideoFrameCallback(frame);
        video.pause();
        video.removeAttribute('src');
        video.load();
        resolve(success);
      };
      const timer = setTimeout(() => finish(false), 10000);
      const frame = video.requestVideoFrameCallback((_, metadata) => {
        finish(active() && metadata.presentedFrames > 0 && metadata.width > 0 && metadata.height > 0);
      });
      stopProbe = () => finish(false);
      video.onloadedmetadata = () => { if (!video.videoWidth || !video.videoHeight) finish(false); };
      video.onerror = () => finish(false);
      video.src = url;
      video.play().catch(() => finish(false));
    });
  }

  function paintJob(){
    const {state, checked, total, restored, audit_warning: warning} = job;
    const messages = {
      running: total ? `已检查 ${checked} / ${total}` : '正在读取回收站…',
      rebuilding: warning ? '正在刷新本地库…' : `已恢复 ${restored} 条，正在刷新本地库…`,
      complete: warning ? '本地库已刷新' : total ? `检查 ${total} 条，恢复 ${restored} 条` +
        (restored ? ' · 可回原列表继续观看，已恢复作品见「检查记录」' : '') : '回收站为空',
      failed: '检查失败，可重试',
      refresh_failed: warning ? '本地库刷新失败' : `已恢复 ${restored} 条，刷新失败`
    };
    const text = (messages[state] || '') + (warning ? ' · 部分记录待确认' : '');
    if (progress.textContent !== text) progress.textContent = text;
  }

  const inProgress = state => state === 'running' || state === 'rebuilding';
  async function followCheck(interactive){
    if (running || !active()) return;
    const wasRunning = inProgress(job?.state);
    running = true;
    paintControls();
    if (interactive) progress.textContent = '正在连接播放服务…';
    try {
      const connected = await (interactive ? ensureCats() : pingResolver(1200));
      if (!connected || !active()) throw new Error('resolver');
      job = await request('status');
      if (interactive && !inProgress(job.state)) {
        if (job.state === 'refresh_failed') job = await request('refresh', {id:job.id});
        else if (!wasRunning || job.state === 'idle') job = await request('start');
      }
      while (active()) {
        paintJob();
        if (!inProgress(job.state)) break;
        const candidate = job.candidate;
        if (candidate) {
          const decoded = await decode(candidate.url);
          job = await request('confirm', {id:job.id, ticket:candidate.ticket, decoded});
        } else {
          await new Promise(resolve => setTimeout(resolve, 750));
          job = await request('status');
        }
      }
      if (active() && job.state === 'complete' && (job.restored || job.audit_warning) && refreshedJob !== job.id) {
        refreshedJob = job.id;
        checkFresh();
      }
      if (active() && dialog.open) loadHistory(true);
    } catch (_) {
      if (interactive && active()) progress.textContent = '连接中断，可重试或查看检查记录';
    } finally {
      running = false;
      paintControls();
    }
  }
  check.onclick = () => followCheck(true);

  const results = {
    restored:'已恢复，检查时确认可播放', still_gone:'仍不可用', manual:'手动移入，保留', invalid:'条目或原来源异常，保留',
    login:'登录无法确认', network:'网络请求失败', unconfirmed:'可播放状态未确认', unsupported:'作品类型未验证',
    check_failed:'解析失败', frame_failed:'播放器未能播放', frame_timeout:'未收到播放确认',
    changed:'检查期间条目或来源已变化', write_failed:'回收站写入失败', commit_unknown:'恢复记录未确认'
  };
  const destinations = {fav:'收藏', like:'喜欢'};
  function appendRecord(row){
    const item = document.createElement('li');
    const name = document.createElement('strong');
    const detail = document.createElement('span');
    const when = new Date(row.at);
    name.textContent = row.title ? `${row.title}（${row.id}）` : String(row.id);
    const to = row.after === 'original' ? row.sources.map(key => destinations[key]).filter(Boolean).join('、') :
      row.after === 'bin' ? '回收站' : '待确认';
    detail.textContent = `${Number.isNaN(when.getTime()) ? '时间未知' : when.toLocaleString()} · 回收站 → ${to} · ${results[row.result] || '结果未确认'}`;
    item.append(name, detail);
    records.append(item);
  }
  async function loadHistory(reset){
    const generation = ++historyLoad;
    const current = () => generation === historyLoad && active() && dialog.open;
    if (reset) { offset = 0; records.replaceChildren(); }
    more.hidden = true;
    logStatus.textContent = '正在读取检查记录…';
    try {
      if (!await ensureCats()) throw new Error('resolver');
      if (!current()) return;
      const result = await request('history', {offset});
      if (!current()) return;
      for (const row of result.records) appendRecord(row);
      offset += result.records.length;
      more.hidden = !result.more;
      logStatus.textContent = offset ? '' : '还没有检查记录';
    } catch (_) {
      if (current()) {
        logStatus.textContent = '读取失败';
        more.hidden = false;
      }
    }
    more.textContent = logStatus.textContent === '读取失败' ? '重试读取' : '查看更多';
  }
  history.onclick = () => {
    if (!active() || dialog.open) return;
    dialog.showModal();
    loadHistory(true);
  };
  more.onclick = () => loadHistory(false);
  window.addEventListener('pagehide', () => { stopped = true; stopProbe?.(); });
  window.addEventListener('pageshow', event => {
    if (!event.persisted) return;
    stopped = false;
    window.bridgeRecycleView(document.body.dataset.tab === 'bin');
  });
  window.bridgeRecycleView(document.body.dataset.tab === 'bin');
})();
