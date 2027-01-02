// Browse the union of the two sources without changing either source ledger.
(() => {
  'use strict';
  const bar = document.getElementById('sortBar');
  if (!bar || document.getElementById('libraryOrganize')) return;
  const trigger = document.createElement('button');
  trigger.id = 'libraryOrganize';
  trigger.type = 'button';
  trigger.textContent = '整理';
  trigger.title = '跨库去重与批量收藏';
  trigger.setAttribute('aria-haspopup','dialog');
  bar.insertBefore(trigger, bar.querySelector(':scope > .where'));
  const css = document.createElement('style');
  css.textContent = `
    #libraryOrganize{font-size:13px;color:var(--ink);padding:5px 10px;border:1px solid var(--line-3);border-radius:var(--r-3);pointer-events:auto;cursor:pointer}
    #libraryOrganize:hover,#organizeDialog button:hover:not(:disabled){background:var(--hover)}
    #organizeDialog{position:fixed;inset:0;margin:auto;padding:0;width:min(720px,94vw);max-width:94vw;height:min(740px,90dvh);max-height:90dvh;border:1px solid var(--line-3);border-radius:16px;color:var(--ink);background:var(--paper);box-shadow:var(--sh-3);font:13px/1.5 var(--sans)}
    #organizeDialog::backdrop{background:#0008} body:has(#organizeDialog[open]){overflow:hidden}
    #organizeDialog[open]{display:flex;flex-direction:column;overflow:hidden}
    #organizeDialog .org-line{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 18px;flex:none}
    #organizeDialog h2{font-size:17px;font-weight:600;margin:0 auto 0 0}
    #organizeDialog :is(button,select,input[type=search]){padding:6px 10px;font:inherit;color:inherit;border-radius:8px;min-width:0}
    #organizeDialog :is(button,select){cursor:pointer} #organizeDialog :disabled{opacity:.4;cursor:default}
    #organizeDialog :is(select,input[type=search]){border:1px solid var(--line-3);background:var(--s-1)}
    #organizeDialog input[type=search]{flex:1 1 170px} #organizeDialog input[type=checkbox]{accent-color:var(--ink);height:15px;width:15px;cursor:pointer;flex:none}
    #organizeDialog label{display:flex;align-items:center;gap:7px;cursor:pointer}
    #organizeDialog .org-list{flex:1;overflow:auto;overscroll-behavior:contain;padding:0 12px;min-height:70px;border-block:1px solid var(--line)}
    #organizeDialog .org-row{display:flex;gap:8px;align-items:center;padding:3px 6px;border-radius:8px}
    #organizeDialog .org-row:has(:checked){background:var(--mark-bg)}
    #organizeDialog .org-row button{display:flex;align-items:center;text-align:left;gap:12px;flex:1}
    #organizeDialog img{width:68px;height:44px;border-radius:5px;background:var(--hover);object-fit:cover}
    #organizeDialog .org-copy{flex:1;min-width:0} #organizeDialog .org-copy span{display:block;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
    #organizeDialog small{font-size:12px;color:var(--dim)} #organizeDialog .org-count{margin-right:auto;color:var(--dim);font-variant-numeric:tabular-nums}
    #organizeDialog .org-foot{justify-content:flex-end} #organizeDialog .org-foot output{flex:1;min-width:100px}
    #organizeDialog .org-primary{background:var(--btn-1);color:var(--btn-ink);font-weight:550} #organizeDialog .org-primary:hover:not(:disabled){background:var(--btn-2)}
    #organizeDialog .org-empty{text-align:center;color:var(--dim);padding:36px 0}
    @media(max-width:530px){#organizeDialog .org-line{padding:6px 10px;gap:4px} #organizeDialog .org-row{gap:3px} #organizeDialog img{width:44px} #organizeDialog .org-foot output{flex-basis:100%}}
  `;
  document.head.append(css);
  const dialog = document.createElement('dialog');
  dialog.id = 'organizeDialog';
  dialog.setAttribute('aria-labelledby','orgTitle');
  dialog.innerHTML = `<div class="org-line"><h2 id="orgTitle">整理作品</h2><button id="orgClose" aria-label="关闭整理">关闭</button></div>
    <div class="org-line"><select id="orgScope" aria-label="作品范围"><option value="current">当前结果</option><option value="all">收藏与喜欢 · 合并去重</option><option value="both">同时收藏和喜欢</option><option value="fav">仅在收藏</option><option value="like">仅在喜欢</option></select>
    <input id="orgSearch" type="search" placeholder="搜索标题、作者或作品 ID" aria-label="在整理结果中搜索" autofocus></div>
    <div class="org-line"><label><input type="checkbox" id="orgAll">全选本页</label><span id="orgCount" class="org-count"></span><button id="orgPrev" aria-label="上一页">‹</button><span id="orgPage"></span><button id="orgNext" aria-label="下一页">›</button></div>
    <div class="org-list"></div><div class="org-line org-foot"><output aria-live="polite"></output><button id="orgClear">取消选择</button><button id="orgRemove">移出收藏夹</button><button id="orgDownload">下载所选</button><button class="org-primary" id="orgAdd">加入一条收藏夹</button></div>`;
  document.body.append(dialog);
  const $ = id => dialog.querySelector('#org' + id);
  const list = dialog.querySelector('.org-list'), status = dialog.querySelector('output');
  const pageSize = 50;
  let index, results = [], page = 0, selected = new Set(), savedPlayer, confirming = false, saving = false;
  const source = ['','收藏','喜欢','收藏 · 喜欢'];
  function buildIndex(){
    index = new Map();
    for (const [rows, flag] of [[DATA.fav,1],[DATA.like,2]]) for (const d of rows || []) {
      if (!d.aweme_id || d.dead) continue;
      const key = String(d.aweme_id), entry = index.get(key);
      if (entry) entry.flag |= flag;
      else index.set(key, {d,flag});
    }
  }
  const slice = () => results.slice(page*pageSize,(page+1)*pageSize);
  function filter(reset = true){
    if (reset){page = 0; selected.clear();}
    const scope = $('Scope').value, words = $('Search').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const seen = new Set();
    const rows = scope === 'current' ? (searching() ? hitAll(ST[tab].q) : stackActive() ? stackList(ST[tab].sort) : DATA[viewKey()] || []) : null;
    results = [];
    const accept = id => {
      const entry = index.get(id);
      if (!entry || seen.has(id)) return;
      if (scope === 'both' && entry.flag !== 3 || scope === 'fav' && entry.flag !== 1 || scope === 'like' && entry.flag !== 2) return;
      if (words.length && !words.every(w => id.includes(w) || searchText(entry.d).some(t => t.includes(w)))) return;
      seen.add(id); results.push(entry.d);
    };
    if (rows) {for (const d of rows) accept(String(d.aweme_id));}
    else for (const id of index.keys()) accept(id);
    for (const id of selected) if (!seen.has(id)) selected.delete(id);
    page = Math.min(page, Math.max(0, Math.ceil(results.length / pageSize)-1));
    draw();
  }
  function update(message){
    confirming = false;
    const here = slice(), checked = here.filter(d => selected.has(String(d.aweme_id))).length;
    $('All').indeterminate = checked > 0 && checked < here.length;
    $('All').checked = !!here.length && checked === here.length;
    $('All').disabled = !here.length;
    const present = new Set(clips.items.map(i => i.vid));
    let inClip = 0;
    for (const id of selected) if (present.has(id)) inClip++;
    $('Add').disabled = saving || selected.size === inClip;
    $('Remove').disabled = saving || !inClip;
    $('Clear').disabled = !selected.size;
    $('Download').disabled = saving || !selected.size;
    $('Remove').textContent = '移出收藏夹';
    status.textContent = message || (selected.size ? `已选 ${selected.size} 条 · 夹内 ${inClip} 条` : '按作品 ID 去重，保留原收藏和喜欢');
  }
  function draw(message){
    const pages = Math.max(1,Math.ceil(results.length/pageSize));
    $('Count').textContent = results.length.toLocaleString() + ' 条';
    $('Page').textContent = `${page+1} / ${pages}`;
    $('Next').disabled = page+1 >= pages; $('Prev').disabled = !page;
    const frag = document.createDocumentFragment(), present = new Set(clips.items.map(i => i.vid));
    for (const d of slice()){
      const id = String(d.aweme_id), row = document.createElement('div');
      row.className = 'org-row'; row.dataset.id = id;
      row.innerHTML = '<input type="checkbox"><button type="button"><img alt="" loading="lazy"><span class="org-copy"><span></span><small></small></span></button>';
      const checkbox = row.querySelector('input'), img = row.querySelector('img');
      const title = d.desc || '无标题';
      checkbox.checked = selected.has(id); checkbox.setAttribute('aria-label', '选择 ' + title.slice(0,60));
      img.onerror = () => { img.style.visibility = 'hidden'; };
      img.src = './covers/' + encodeURIComponent(id) + '.jpg';
      row.querySelector('.org-copy span').textContent = title;
      row.querySelector('small').textContent = [d.author || '未知作者', source[index.get(id).flag], present.has(id) ? '已入夹' : '', d.dur ? fmtDur(d.dur) : ''].filter(Boolean).join(' · ');
      frag.append(row);
    }
    if (!results.length){
      const empty = document.createElement('div'); empty.className = 'org-empty';
      empty.textContent = $('Search').value ? '没有匹配的作品' : '这个范围暂无可整理的作品'; frag.append(empty);
    }
    list.replaceChildren(frag); list.scrollTop = 0; update(message);
  }
  function open(resume){
    buildIndex();
    if (!resume){
      $('Search').value = '';
      $('Scope').value = tab === 'bin' ? 'all' : searching() || !['fav','like'].includes(tab) ? 'current' : 'all';
    }
    filter(!resume);
    dialog.showModal();
  }
  async function batch(add){
    if (saving || !selected.size) return;
    if (!personalEditAllowed()){ update('请先在设置中检查个人数据状态'); return; }
    if (!add && !confirming){
      confirming = true; $('Remove').textContent = '确认移出'; status.textContent = '只移出一条收藏夹，保留原始来源'; return;
    }
    const ids = new Set([...selected].filter(id => index.has(id) && (IDX.fav[id] || IDX.like[id])));
    const now = Math.floor(Date.now()/1000);
    const change = value => {
      const next = normalizeClips(value);
      if (!add) next.items = next.items.filter(i => !ids.has(i.vid));
      else {
        const seen = new Set(next.items.map(i => i.vid));
        const fresh = [...ids].filter(id => !seen.has(id)).map(vid => ({vid,folderId:CLIP_ID,addedAt:now}));
        next.items = fresh.concat(next.items);
      }
      return next;
    };
    const next = change(clips), count = Math.abs(next.items.length-clips.items.length);
    if (!count){update('没有需要更改的作品');return;}
    saving = true; update('正在保存…');
    try {
      if (personalAccount) changePersonalField('clips',change);
      else if (!saveClips(next)){update('无法保存收藏夹');return;}
      rebuildClips(); paintCounts(); paintClipState();
      if (tab === 'clips') render();
      const ok = !personalAccount || await flushPersonal();
      if (!dialog.open) return;
      selected.clear();
      const scroll = list.scrollTop;
      filter(false); list.scrollTop = scroll;
      update(ok ? `${add ? '已加入' : '已移出'} ${count} 条` : '尚未保存，请在设置中重试');
    } finally {saving = false; if (dialog.open) update(status.textContent);}
  }
  trigger.onclick = () => open(false);
  $('Close').onclick = () => dialog.close();
  $('Scope').onchange = $('Search').oninput = () => filter();
  $('Prev').onclick = () => {page--;draw();}; $('Next').onclick = () => {page++;draw();};
  $('All').onchange = () => {
    for (const d of slice()) selected[$('All').checked ? 'add' : 'delete'](String(d.aweme_id));
    draw();
  };
  $('Clear').onclick = () => {selected.clear();draw();};
  $('Add').onclick = () => batch(true); $('Remove').onclick = () => batch(false);
  $('Download').onclick = async () => {
    if (saving || !selected.size) return;
    const rows = [...selected].map(id => index.get(id)?.d).filter(Boolean);
    saving = true; update('正在提交下载…');
    const message = await libraryDownloads.add(rows);
    saving = false;
    if (dialog.open) update(message);
  };
  list.onchange = e => {
    const row = e.target.closest('.org-row'); if (!row) return;
    selected[e.target.checked ? 'add' : 'delete'](row.dataset.id); update();
  };
  list.onclick = e => {
    const button = e.target.closest('button'); if (!button || saving) return;
    const id = button.closest('.org-row').dataset.id;
    savedPlayer = {scroll:list.scrollTop,id};
    dialog.close(); openLibraryQueue(id,results,'整理');
  };
  document.addEventListener('bridge:playclose', () => {
    if (!savedPlayer) return;
    const old = savedPlayer; savedPlayer = null;
    requestAnimationFrame(() => {
      if (playId || dialog.open) return;
      open(true); list.scrollTop = old.scroll;
      [...list.children].find(row => row.dataset.id === old.id)?.querySelector('button')?.focus({preventScroll:true});
    });
  });
  dialog.onkeydown = event => event.stopPropagation();
  dialog.addEventListener('close', () => {
    if (!savedPlayer && !dialog.open){index = null; results = []; selected.clear(); list.replaceChildren();}
  });
  for (const event of ['bridge:library-updated','bridge:personal-loaded']) document.addEventListener(event, () => {
    if (dialog.open){buildIndex();filter(false);}
  });
})();

// Account-scoped snapshots from the download service. The library payload never owns these rows.
libraryDownloads = (() => {
  const account = window.BRIDGE_ACCOUNT?.id || 'legacy';
  const token = window.BRIDGE_AUTH;
  const accountError = '页面账号已变化，请重新进入资料库。';
  const states = {queued:'排队中', downloading:'下载中', ready:'已下载', failed:'下载失败'};
  const encoder = new TextEncoder();
  let rows = [], folder = '', message = '', pending = null, poll = 0;

  const panel = document.createElement('section');
  panel.id = 'downloadsControls';
  panel.hidden = true;
  panel.setAttribute('aria-label', '下载目录和进度');
  panel.innerHTML = '<div id="downloadsDirectory" hidden>下载目录 <span id="downloadsFolder"></span></div>' +
    '<button type="button" id="downloadsRefresh" class="download-action">刷新</button>' +
    '<div id="downloadsStatus" role="status"></div>';
  document.getElementById('wrap').prepend(panel);
  const folderText = panel.querySelector('#downloadsFolder');
  const status = panel.querySelector('#downloadsStatus');
  const refreshButton = panel.querySelector('#downloadsRefresh');
  refreshButton.onclick = refresh;

  const playerButton = document.createElement('button');
  playerButton.id = 'pldownload';
  playerButton.type = 'button';
  playerButton.className = 'wide';
  playerButton.textContent = '下载';
  playerButton.onclick = () => add([itemOf(playId)]);
  document.getElementById('plclips').before(playerButton);

  function owner(){
    const current = window.BRIDGE_ACCOUNT;
    return !!token && token === window.BRIDGE_AUTH && account === (current?.id || 'legacy') &&
      RESOLVER === 'http://127.0.0.1:' + (current?.port || 9021) &&
      (personalAccount ? personalOwner() : !current?.managed);
  }
  function restoreRows(){
    DATA.downloads = owner() ? rows : [];
    IDX.downloads = Object.fromEntries(DATA.downloads.map(row => [row.aweme_id, row]));
    BATCHES.downloads = DATA.downloads.length ? [{name:'本地', count:rows.length, items:rows}] : [];
    delete ROAMB.downloads;
  }
  function publish(){
    const previous = IDX.downloads;
    restoreRows();
    if (tab === 'downloads'){
      syncFocusForView();
      render();
    } else if (tab === 'bin' && [...document.querySelectorAll('#grid .card[data-id]')].some(card => {
      const id = card.dataset.id;
      return !!previous?.[id]?.media !== !!media(id);
    })) {
      render();
    } else paint();
  }
  function verifyOwner(){
    if (owner()) return true;
    clearTimeout(poll);
    const changed = rows.length || folder;
    rows = []; folder = ''; message = token ? accountError : '本地下载服务未授权，请重新进入资料库。';
    if (tab === 'downloads' && playId) closePlay();
    if (changed) publish();
    else paint();
    return false;
  }
  function paint(){
    panel.hidden = tab !== 'downloads';
    const owned = owner();
    folderText.textContent = owned ? folder : '';
    folderText.parentElement.hidden = !folderText.textContent;
    refreshButton.setAttribute('aria-disabled', String(!!pending));
    const active = owned ? rows.filter(row => row.downloadState === 'queued' || row.downloadState === 'downloading').length : 0;
    const text = [message, active ? `${active} 个下载任务进行中` : ''].filter(Boolean).join(' · ');
    if (status.textContent !== text) status.textContent = text;
    setCount('n-downloads', owned ? rows.length : 0);
  }
  function paintPlayer(d){
    playerButton.hidden = tab === 'downloads' || tab === 'bin' || !d || !!d.dead;
    playerButton.title = window.revaShortcuts?.tip('download', '下载当前作品') || '下载当前作品';
  }
  function localURL(value){
    try {
      const url = new URL(value);
      return url.origin === RESOLVER && /^\/downloads\/media\/[A-Za-z0-9_-]{43}$/.test(url.pathname) &&
        !url.username && !url.password && !url.search && !url.hash ? value : '';
    } catch (_) { return ''; }
  }
  function localMedia(value){
    if (!value || typeof value !== 'object') return value;
    if (Array.isArray(value)) return value.map(localMedia);
    const media = {...value};
    for (const [key, part] of Object.entries(value)){
      if (key === 'url') media[key] = localURL(part);
      else if (key === 'urls') media[key] = Array.isArray(part) ? part.map(localURL).filter(Boolean) : [];
      else media[key] = localMedia(part);
    }
    return media;
  }
  function accept(result){
    const next = new Map();
    for (const raw of result.items){
      if (!raw || !/^\d{6,24}$/.test(raw.aweme_id) || !Object.hasOwn(states, raw.state)) continue;
      const item = metadata(raw), state = raw.state;
      const media = state === 'ready' ? localMedia(raw.media) : null;
      const prior = IDX.downloads[item.aweme_id];
      const row = {...item, dur:item.duration_ms / 1000, kind:item.media_kind,
        cover:localURL(raw.cover), downloadState:state, downloadError:String(raw.error || ''),
        bytes:Math.max(0, Number(raw.bytes) || 0), created:Number(raw.created) || 0,
        source:raw.source === 'sync' ? 'sync' : 'manual', media};
      next.set(item.aweme_id, prior && JSON.stringify(prior) === JSON.stringify(row) ? prior : row);
    }
    rows = [...next.values()];
    folder = typeof result.folder === 'string' ? result.folder : '';
    publish();
  }
  function metadata(d){
    const rawKind = String(d.media_kind || d.kind || d.media_type || '').toLowerCase();
    const kind = ['album','image','live','video'].includes(rawKind) ? rawKind : '';
    const duration = Number(d.duration_ms ?? Number(d.dur || 0) * 1000);
    return {aweme_id:String(d.aweme_id), desc:String(d.desc || ''), author:String(d.author || ''),
      author_uid:String(d.author_uid || ''), media_kind:kind || (duration > 0 ? 'video' : 'image'),
      duration_ms:Number.isFinite(duration) && duration > 0 ? Math.round(duration) : 0, publish:String(d.publish || '')};
  }
  const body = (action, items) => JSON.stringify(items ? {account, action, items} : {account, action});
  function chunks(items){
    const limit = 64 * 1024, overhead = encoder.encode(body('add', [])).length;
    const groups = [];
    let group = [], size = overhead;
    for (const item of items){
      const bytes = encoder.encode(JSON.stringify(item)).length;
      if (bytes + overhead > limit) throw new Error('有作品资料过长，无法提交下载。');
      if (group.length === 100 || size + bytes + (group.length ? 1 : 0) > limit){
        groups.push(group); group = []; size = overhead;
      }
      size += bytes + (group.length ? 1 : 0);
      group.push(item);
    }
    if (group.length) groups.push(group);
    return groups;
  }
  async function request(action, items){
    if (!owner()) throw new Error(accountError);
    await window.bridgeServicesReady?.();
    if (!owner()) throw new Error(accountError);
    let result;
    try {
      const response = await bridgeFetch(RESOLVER + '/downloads', {method:'POST', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:body(action, items), signal:AbortSignal.timeout(15000)});
      result = await response.json();
      if (!response.ok && result?.ok) throw new Error();
    } catch (_) { throw new Error('无法连接本地下载服务，请重试。'); }
    if (!owner()) throw new Error(accountError);
    if (!result?.ok || !Array.isArray(result.items)) throw new Error(result?.error || '下载服务返回异常，请重试。');
    accept(result);
  }
  function schedule(){
    clearTimeout(poll);
    if ((tab === 'downloads' || tab === 'bin') && !document.hidden && owner() && rows.some(row => ['queued','downloading'].includes(row.downloadState)))
      poll = setTimeout(refreshSnapshot, 1500);
  }
  function refreshSnapshot(){
    if (!verifyOwner()) return;
    if (pending) return pending;
    clearTimeout(poll);
    message = '正在读取下载…';
    pending = request('list').then(() => { message = ''; }, error => {
      if (verifyOwner()) message = error.message;
    }).finally(() => { pending = null; paint(); schedule(); });
    paint();
    return pending;
  }
  function refresh(){
    if (tab === 'downloads') return refreshSnapshot();
  }
  async function refreshForBin(){
    await refreshSnapshot();
  }
  async function add(selection){
    if (!verifyOwner()) { toast(message); return message; }
    // Let an in-flight list finish before a mutation so a stale snapshot cannot overwrite it.
    if (pending){
      const feedback = '下载服务正在处理，请稍后重试。';
      toast(feedback);
      return feedback;
    }
    const unique = new Map();
    for (const d of selection) if (d && !d.dead && /^\d{6,24}$/.test(d.aweme_id)) unique.set(d.aweme_id, metadata(d));
    let sent = 0, feedback;
    const task = async () => {
      try {
        if (!unique.size) return '没有可下载的作品';
        for (const group of chunks(unique.values())){
          await request('add', group);
          sent += group.length;
        }
        return `已提交 ${sent} 条下载`;
      } catch (error) {
        if (!verifyOwner()) return message;
        return sent ? `已提交 ${sent} 条，剩余作品提交失败 · ${error.message}` : error.message;
      }
    };
    message = '正在提交下载…';
    clearTimeout(poll);
    pending = task();
    paint();
    try { feedback = await pending; }
    finally { pending = null; }
    if (verifyOwner()){
      message = feedback;
      paint(); schedule(); toast(feedback);
    }
    return feedback;
  }
  function onTab(){
    clearTimeout(poll);
    if (tab === 'downloads') refresh();
    else if (tab === 'bin') refreshForBin();
  }
  function row(id){ return owner() ? IDX.downloads[id] : undefined; }
  function media(id){
    const result = row(id)?.media;
    return result?.ok && result.url ? result : null;
  }
  function card(d, id, title, q){
    const ready = !!media(d.aweme_id);
    const cover = ready ? '<img loading="lazy" decoding="async" alt="" src="' + esc(d.cover || './covers/' + id + '.jpg') + '">' :
      '<span class="thumbfail">' + states[d.downloadState] + '</span>';
    const shot = ready ? '<button type="button" class="shot-play" data-action="play" aria-label="' + esc('本地播放：' + title) + '">' + cover + '</button>' : cover;
    const caption = ready ? '<button type="button" class="desc" data-action="play"><span>' + hi(title, q) + '</span></button>' :
      '<div class="desc"><span>' + hi(title, q) + '</span></div>';
    const size = d.bytes ? ' · ' + (d.bytes / (1024 * 1024)).toLocaleString(undefined, {maximumFractionDigits:2, minimumFractionDigits:2}) + ' MB' : '';
    const retry = d.downloadState === 'failed' ? '<button type="button" class="download-action" data-action="download">重试下载</button>' : '';
    const state = d.downloadState === 'ready' && !ready ? '本地文件不可用' : states[d.downloadState];
    const sourceLabel = d.source === 'sync' ? '同步缓存' : '主动下载';
    return '<div class="card download-card" data-id="' + id + '"><div class="shot">' + shot + '</div><div class="body">' +
      caption + '<div class="meta">' + esc(d.author || '未知作者') + (d.publish ? ' · ' + esc(d.publish.slice(0,10)) : '') + '</div>' +
      '<div class="download-state" data-state="' + d.downloadState + '">' + sourceLabel + ' · ' + state + size + '</div>' +
      (d.downloadError ? '<div class="download-error">' + esc(d.downloadError) + '</div>' : '') + retry + '</div></div>';
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(poll);
    else onTab();
  });
  window.addEventListener('focus', () => { if (tab === 'downloads') verifyOwner(); });
  return {add, card, media, onTab, paint, paintPlayer, refresh, refreshForBin, restoreRows, row};
})();
if (tab === 'downloads' || tab === 'bin') libraryDownloads.onTab();
