(() => {
  'use strict';
  const host = document.getElementById('shortcutSettings');
  if (!host) return;

  const storageKey = 'bridge.shortcuts.v1';
  const browse = 1, video = 2, gallery = 4, other = 8, discover = 16;
  const media = video | gallery | other;
  const player = media | discover;
  const modes = media | discover;
  const actions = [];
  function add(id, name, scope, keys, run, {enabled = () => true, repeat = 0} = {}) {
    actions.push({id, name, scope, defaults: keys.split(' ').filter(Boolean), run, enabled, repeat});
  }
  const videoReady = () => {
    const v = curVideo();
    return playBox.dataset.media === 'video' && v && !v.classList.contains('vplive') &&
      v.dataset.aid === String(playId) && Number.isFinite(v.duration) && v.duration > 0;
  };
  const showMarks = (operation, success, failure = '') => {
    const result = window.playerMarks?.[operation]();
    tell(result ? success : failure);
  };
  const isDiscovery = () => !!discoverFeed && !authorMode;
  const local = () => !searchScopes?.online;
  const canJump = () => local() && !searching();
  const canSearchPage = () => local() && searching();
  const mode = value => { if (playMode !== value) setMode(value); };
  add('controls', '显示或隐藏控件', player, 'm', () => playerHud ? togglePlayerControls() : toggleMute());
  add('comments', '打开或收起评论', player, '', togglePlayerComments);
  add('mute', '切换静音', player, 'Shift+m', toggleMute);
  add('fullscreen', '切换全屏', player, 'f', toggleBig);
  add('previous', '上一条', player, 'ArrowLeft', () => stepPlay(-1));
  add('next', '下一条', player, 'ArrowRight', () => stepPlay(1));
  add('louder', '增大音量', player, 'ArrowUp', () => setVolume(volLevel + .05), {repeat: 100});
  add('quieter', '降低音量', player, 'ArrowDown', () => setVolume(volLevel - .05), {repeat: 100});
  add('seq', '顺序播放', modes, 'j', () => mode('seq'));
  add('loop', '单条循环', modes, 'k', () => mode('loop'));
  add('roam', '漫游', media, 'l', () => mode('roam'));
  add('discoverLike', '随便刷 · 喜欢', discover, 'l', () => document.getElementById('discoverLike').click());
  add('playerOriginal', '打开抖音原页', player, 'Shift+o', () => openDouyin(playId), {enabled: () => !!playId});
  add('rotate', '旋转画面', player, 'r', cycleRot);
  add('seekBack', '视频后退 5 秒', video, 'a', () => jumpTime(-5), {enabled: videoReady, repeat: 160});
  add('seekForward', '视频前进 5 秒', video, 'd', () => jumpTime(5), {enabled: videoReady, repeat: 160});
  add('previousImage', '上一张图', gallery, 'a', () => imgStep(-1), {repeat: 120});
  add('nextImage', '下一张图', gallery, 'd', () => imgStep(1), {repeat: 120});
  add('spread', '拼合双图', gallery, 's', toggleImageSpread);
  // Discovery can also show videos and galleries. The like action spans both.
  add('markA', '循环起点', video, 'q', () => showMarks('markA', '已设 A 点'), {enabled: videoReady});
  add('markB', '循环终点', video, 'b', () => showMarks('markB', 'AB 循环中', '先设 A 点，再选更晚的 B 点'), {enabled: videoReady});
  add('clearLoop', '清除循环', video, 'c', () => showMarks('clear', '已清除循环'), {enabled: videoReady});
  add('bookmark', '添加书签', video, 'e', () => showMarks('add', '已加书签'), {enabled: videoReady});
  add('pip', '画中画', video, 'p', () => window.playerFrame?.pip(), {enabled: videoReady});
  add('snapshot', '截取画面', video, 's', () => window.playerFrame?.snapshot(), {enabled: videoReady});
  add('jumpBack', '视频后退 5 秒（备用）', video, 'h', () => jumpTime(-5), {enabled: videoReady, repeat: 160});
  add('jumpForward', '视频前进 5 秒（备用）', video, 'g', () => jumpTime(5), {enabled: videoReady, repeat: 160});
  add('slower', '降低倍速', video, 'z', () => adjust(-1), {enabled: videoReady});
  add('faster', '提高倍速', video, 'x', () => adjust(1), {enabled: videoReady});

  add('open', '播放焦点作品', browse, 'o', () => openVideo(ST[tab].focus), {enabled: () => !!ST[tab].focus});
  add('original', '打开焦点作品原页', browse, 'Shift+o', () => openDouyin(ST[tab].focus), {enabled: () => !!ST[tab].focus});
  add('exclude', '移出分类', browse, 'x', () => excCard(ST[tab].focus), {enabled: () => tab === 'hot' && !!ST[tab].focus});
  add('search', '聚焦搜索', browse, '/', openSearchLine);
  add('settings', '打开设置', browse, ', ?', openSet);
  add('previousBatch', '上批', browse, '[ ArrowUp', () => jump(-1), {enabled: canJump, repeat: 120});
  add('nextBatch', '下批', browse, '] ArrowDown', () => jump(1), {enabled: canJump, repeat: 120});
  add('previousQuarter', '上一季度', browse, '{ ArrowLeft', () => jumpQuarter(-1), {enabled: canJump, repeat: 120});
  add('nextQuarter', '下一季度', browse, '} ArrowRight', () => jumpQuarter(1), {enabled: canJump, repeat: 120});
  add('previousResults', '上页搜索结果', browse, 'PageUp', () => pageResults(-1), {enabled: canSearchPage, repeat: 120});
  add('nextResults', '下页搜索结果', browse, 'PageDown', () => pageResults(1), {enabled: canSearchPage, repeat: 120});
  for (const [i, [id, label]] of [['fav','收藏'], ['hot','分类'], ['like','喜欢'], ['bin','回收站'],
    ['follow','关注'], ['recent','最近播放'], ['clips','收藏夹']].entries()) {
    add(id, '切换到' + label, browse, String(i + 1), () => setTab(id));
  }

  add('localLikes', '切换到本地点赞', browse, '', () => setTab('localLikes'));
  add('downloads', '切换到下载', browse, '', () => setTab('downloads'));
  add('download', '下载当前作品', player, '', () => libraryDownloads?.add([itemOf(playId)]),
    {enabled: () => !!playId && tab !== 'downloads' && tab !== 'bin'});

  // Expand media scopes into their discovery counterparts so conflict checks
  // can distinguish discovery from normal playback and video from galleries.
  function contextMask(action) {
    let mask = action.scope;
    if (action.id === 'roam') return media;
    if (action.scope === discover) return media << 4;
    const mediaMask = action.scope & media;
    return mask & ~discover | mediaMask << 4;
  }
  for (const action of actions) action.mask = contextMask(action);
  const defaults = Object.fromEntries(actions.map(action => [action.id, action.defaults]));
  const legacyIds = ['markA','markB','clearLoop','bookmark','pip','snapshot','jumpBack','jumpForward','slower','faster'];
  const legacyV1 = 'abcdefghinpqstuvwxyz';
  const legacyV2 = legacyV1.replace(/[ad]/g, '');
  const legacyDefaults = legacyIds.map(id => defaults[id][0]);
  const navigationKeys = ['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','PageUp','PageDown'];
  function validKey(key) {
    return typeof key === 'string' && (/^[!-~]$/.test(key) && !/[A-Z]/.test(key) ||
      navigationKeys.includes(key.replace(/^Shift\+/, '')) || /^Shift\+[a-z]$/.test(key));
  }
  function conflict(bindings, action, keys) {
    return actions.find(other => other !== action && (other.mask & action.mask) &&
      keys.some(key => bindings[other.id]?.includes(key)));
  }
  function fromStorage(key) {
    try { return JSON.parse(localStorage.getItem(key)); } catch (_) { return null; }
  }
  function legacyBindings() {
    const next = {...defaults};
    const read = (version, allowed) => {
      const keys = fromStorage('bridge.playerKeys.' + version);
      return Array.isArray(keys) && keys.length === legacyIds.length && new Set(keys).size === keys.length &&
        keys.every(key => typeof key === 'string' && key.length === 1 && allowed.includes(key)) ? keys : null;
    };
    const previous = read('v2', legacyV2) || read('v1', legacyV1);
    if (!previous) return next;
    const used = new Set(previous);
    previous.forEach((key, i) => {
      if (key === 'a' || key === 'd') {
        key = [legacyDefaults[i], ...legacyDefaults, ...legacyV2].find(candidate => !used.has(candidate));
        used.add(key);
      }
      next[legacyIds[i]] = [key];
    });
    return next;
  }
  function loadBindings() {
    const legacy = legacyBindings();
    const stored = fromStorage(storageKey);
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return legacy;
    const next = {...legacy};
    for (const action of actions) {
      const keys = stored[action.id];
      if (Array.isArray(keys) && keys.length <= 2 && keys.every(validKey) &&
          new Set(keys).size === keys.length) next[action.id] = keys;
    }
    return actions.some(action => conflict(next, action, next[action.id])) ? legacy : next;
  }
  let bindings = loadBindings();

  const displayKeys = {ArrowLeft:'←', ArrowRight:'→', ArrowUp:'↑', ArrowDown:'↓', PageUp:'Page Up', PageDown:'Page Down'};
  const labelKey = key => key.split(/\+(?=.)/).map(part => displayKeys[part] || (/^[a-z]$/.test(part) ? part.toUpperCase() : part)).join(' + ');
  const labels = id => bindings[id].map(labelKey).join(' / ');
  const ariaKeys = id => bindings[id].map(key => key === '+' ? 'Plus' : key.replace(/[a-z]$/, letter => key.endsWith('Down') || key.endsWith('Up') || key.startsWith('Arrow') ? letter : letter.toUpperCase())).join(' ');
  function tip(id, text, prefix = '') {
    const keys = [prefix, labels(id)].filter(Boolean).join(' / ');
    return keys ? `${text}（${keys}）` : text;
  }
  function decorate(el, id, text, prefix) {
    if (!el) return;
    el.title = tip(id, text, prefix);
    const value = ariaKeys(id);
    if (value) el.setAttribute('aria-keyshortcuts', value);
    else el.removeAttribute('aria-keyshortcuts');
  }
  function paintDiscoveryKeys() {
    const roam = document.querySelector('#iMode [data-mode="roam"]');
    if (roam && isDiscovery()) {
      roam.title = MODE_TIP.roam;
      roam.removeAttribute('aria-keyshortcuts');
    } else decorate(roam, 'roam', '播完怎么办：' + MODE_TIP.roam);
    const heart = document.getElementById('discoverLike');
    if (heart) {
      decorate(heart, 'discoverLike', heart.getAttribute('aria-pressed') === 'true' ? '取消本地点赞' : '本地点赞', '双击视频');
      heart.setAttribute('aria-label', heart.title);
    }
  }
  function paintBatchKeys(filtering) {
    for (const [id, action, text] of [['newer', 'previousBatch', '更新的一批'], ['older', 'nextBatch', '更早的一批']]) {
      const button = document.getElementById(id);
      decorate(button, action, text);
      if (filtering) {
        button.title = '清除搜索和时长筛选后可换批';
        button.removeAttribute('aria-keyshortcuts');
      }
    }
  }
  window.revaShortcuts = {tip, paintBatchKeys, paintDiscoveryKeys};

  const editor = document.createElement('details');
  editor.id = 'playerKeys';
  editor.innerHTML = '<summary>自定义键位</summary><p>选择键位后按键。支持字母、数字、符号、方向键及 Shift 组合。Esc 取消录制。</p>' +
    '<p>空格播放或暂停，Esc 返回，Ctrl 显示或隐藏控件，双击 Ctrl 打开或收起评论。</p>' +
    '<div class="shortcut-groups"></div><div class="shortcut-footer"><button type="button" class="ghost">恢复默认键位</button><p role="status"></p></div>';
  host.append(editor);
  const fields = new Map();
  const status = editor.querySelector('[role="status"]');
  for (const [title, list] of [
    ['播放', actions.filter(action => action.scope !== browse && action.scope !== video && action.scope !== gallery)],
    ['视频', actions.filter(action => action.scope === video)],
    ['图集', actions.filter(action => action.scope === gallery)],
    ['浏览', actions.filter(action => action.scope === browse)]
  ]) {
    const group = document.createElement('fieldset');
    const legend = document.createElement('legend');
    legend.textContent = title;
    group.append(legend);
    for (const action of list) {
      const row = document.createElement('div');
      const name = document.createElement('span');
      name.textContent = action.name;
      const button = document.createElement('button');
      button.className = 'ghost shortcut-key';
      button.type = 'button';
      button.onclick = () => {
        if (recording === action) { stopRecording('已取消录制'); return; }
        recording = action;
        paintFields();
        status.textContent = '正在录制「' + action.name + '」';
      };
      button.onblur = () => { if (recording === action) stopRecording(''); };
      fields.set(action.id, button);
      row.append(name, button);
      group.append(row);
    }
    editor.querySelector('.shortcut-groups').append(group);
  }
  let recording = null;
  function paintFields() {
    for (const [id, button] of fields) {
      const active = recording?.id === id;
      const keys = active ? '请按键…' : labels(id) || '未设置';
      button.textContent = keys;
      button.setAttribute('aria-label', actions.find(action => action.id === id).name + ' · ' + keys);
      button.toggleAttribute('data-recording', active);
    }
  }
  function stopRecording(message) {
    recording = null;
    paintFields();
    status.textContent = message;
  }
  function save(next, message) {
    try { localStorage.setItem(storageKey, JSON.stringify(next)); }
    catch (_) { stopRecording('无法保存键位，请检查浏览器存储权限'); return; }
    bindings = next;
    stopRecording(message);
    paintHints();
  }
  editor.querySelector('.shortcut-footer button').onclick = () => save({...defaults}, '已恢复默认键位');
  editor.ontoggle = () => { if (!editor.open && recording) stopRecording(''); };

  function paintHints() {
    const decorated = [
      ['#setopen,#setopen2', 'settings', '打开设置'], ['#search', 'search', '聚焦搜索'],
      ['#sprev', 'previousResults', '上一页命中'], ['#snext', 'nextResults', '下一页命中'],
      ['#plhide', 'controls', '收起控件', 'Ctrl'], ['#plprev', 'previous', '上一条'], ['#plnext', 'next', '下一条'],
      ['#plrot', 'rotate', '旋转画面'], ['#plopen', 'playerOriginal', '打开抖音原页'],
      ['#commentsToggle', 'comments', '打开或收起评论', '双击 Ctrl'],
      ['#pldownload', 'download', '下载当前作品'],
      ['#plpip', 'pip', '画中画'], ['#plsnapshot', 'snapshot', '截图 PNG'],
      ['#iMode [data-mode="seq"]', 'seq', '播完怎么办：' + MODE_TIP.seq],
      ['#iMode [data-mode="loop"]', 'loop', '播完怎么办：' + MODE_TIP.loop],
      ['[data-action="exclude"]', 'exclude', '移出分类']
    ];
    for (const [selector, id, text, prefix] of decorated) {
      document.querySelectorAll(selector).forEach(el => decorate(el, id, text, prefix));
    }
    for (const id of ['fav','hot','like','bin','follow','recent','clips','localLikes','downloads']) {
      const action = actions.find(action => action.id === id);
      decorate(document.querySelector(`.tab[data-tab="${id}"]`), id, action.name);
    }
    decorate(document.getElementById('plmute'), 'mute', volMuted ? '取消静音' : '静音');
    const playerKeys = ['Control', 'Space', 'Escape', ...['controls', 'mute', 'fullscreen'].map(ariaKeys)];
    playBox.setAttribute('aria-keyshortcuts', playerKeys.filter(Boolean).join(' '));
    paintBatchKeys(searching());
    paintDiscoveryKeys();
    const searchHint = document.querySelector('#search + #sclr + kbd');
    if (searchHint) {
      searchHint.textContent = labels('search');
      searchHint.title = tip('search', '聚焦搜索');
    }
    const footer = document.getElementById('setopen2')?.parentElement;
    if (footer) {
      const settings = document.getElementById('setopen2');
      const hints = [['播放', ['open']], ['移出分类', ['exclude']], ['搜索', ['search']],
        ['换批', ['previousBatch','nextBatch']], ['切标签', ['fav','hot','like','bin','follow','recent','clips']]];
      const fragment = document.createDocumentFragment();
      for (const [name, ids] of hints) {
        const kbd = document.createElement('kbd');
        kbd.textContent = ids.map(id => ids.length > 1 ? labelKey(bindings[id][0] || '') : labels(id)).filter(Boolean).join(' / ');
        if (kbd.textContent) fragment.append(kbd, ' ' + name + ' · ');
      }
      footer.replaceChildren(fragment, settings);
    }
    for (const heading of document.querySelectorAll('#set h3')) {
      const id = heading.textContent.startsWith('分类（') ? 'hot' : heading.textContent.startsWith('回收站（') ? 'bin' : null;
      if (id && heading.querySelector('kbd')) heading.querySelector('kbd').textContent = labels(id);
    }
    // Previously generated pages keep their original markup during upgrades.
    const legacyExclude = document.getElementById('excsum')?.closest('.sec')?.querySelector('kbd');
    if (legacyExclude) legacyExclude.dataset.shortcut = 'exclude';
    for (const element of document.querySelectorAll('#set [data-shortcut]')) {
      const ids = element.dataset.shortcut.split(' ');
      element.textContent = ids.map(labels).filter(Boolean).join(' / ');
    }
  }

  const hint = document.createElement('output');
  hint.id = 'playerKeyHint';
  playBox.append(hint);
  let hintTimer;
  function tell(text) {
    clearTimeout(hintTimer);
    hint.textContent = text;
    if (text) hintTimer = setTimeout(() => { hint.textContent = ''; }, 1050);
  }
  for (const name of ['bridge:playchange','bridge:playclose']) document.addEventListener(name, () => tell(''));
  function jumpTime(delta) {
    const v = curVideo();
    if (!Number.isFinite(v.currentTime)) return;
    const target = Math.max(0, Math.min(v.duration, v.currentTime + delta));
    window.playerMarks?.clearOutside(target);
    seekWithinVideo(v, target);
    tell(Math.floor(target / 60) + ':' + String(Math.floor(target % 60)).padStart(2, '0'));
  }
  function adjust(delta) {
    const index = PLAYBACK_RATES.indexOf(playbackRate) + delta;
    setPlaybackRate(PLAYBACK_RATES[Math.max(0, Math.min(PLAYBACK_RATES.length - 1, index))]);
    tell(playbackRate + '×');
  }
  function pageResults(delta) {
    const next = ST[tab].spage + delta;
    if (next < 0 || next * SEARCH_CAP >= hitAll(ST[tab].q).length) return;
    ST[tab].spage = next;
    focusFirst(); render(); window.scrollTo({top:0});
  }

  let composing = false;
  const captured = new Set();
  const pressed = new Map();
  const physicalKey = e => e.code && e.code !== 'Unidentified' ? e.code : e.key;
  const composingEvent = e => composing || e.isComposing || e.keyCode === 229;
  function eventKey(e) {
    const key = e.key.toLowerCase();
    if (/^[a-z]$/.test(key)) return e.shiftKey ? 'Shift+' + key : key;
    return e.shiftKey && navigationKeys.includes(e.key) ? 'Shift+' + e.key : e.key;
  }
  function blockedTarget(e) {
    return e.composedPath().some(el => el instanceof Element && (el.isContentEditable || el.matches(
      'input,textarea,select,#plspeed:open,[role="textbox"],[role="slider"],#commentsPreview,.clip-pick,#playerFramePreview,#captionPreview,#discoverPending,#account-guide,[role="dialog"]:not(#play)'
    )));
  }
  document.addEventListener('compositionstart', () => { composing = true; pressed.clear(); }, true);
  document.addEventListener('compositionend', () => { composing = false; }, true);
  window.addEventListener('blur', () => {
    composing = false;
    captured.clear();
    pressed.clear();
    if (recording) stopRecording('');
  });
  window.addEventListener('keyup', e => {
    const physical = physicalKey(e);
    const owned = pressed.delete(physical);
    if (captured.delete(physical) || owned) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }, true);
  window.addEventListener('keydown', e => {
    if (captured.has(physicalKey(e)) && e.repeat) {
      e.preventDefault();
      e.stopImmediatePropagation();
      return;
    }
    if (!recording || composingEvent(e) || document.activeElement !== fields.get(recording.id) ||
        !document.getElementById('set').classList.contains('on') || !editor.open) return;
    if (e.key === 'Tab' || ['Shift','Control','Alt','Meta'].includes(e.key)) return;
    if (e.ctrlKey || e.metaKey || e.altKey || /^F\d+$/.test(e.key)) {
      status.textContent = '此键用于系统或浏览器，请换一个键';
      return;
    }
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.repeat) return;
    captured.add(physicalKey(e));
    if (e.key === 'Escape') { stopRecording('已取消录制'); return; }
    const key = eventKey(e);
    if (!validKey(key)) { status.textContent = '此键保留给系统或控件，请换一个键'; return; }
    const other = conflict(bindings, recording, [key]);
    if (other) { status.textContent = labelKey(key) + ' 已用于「' + other.name + '」，请换一个键'; return; }
    save({...bindings, [recording.id]: [key]}, '已保存「' + recording.name + '」');
  }, true);

  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || composingEvent(e) || e.ctrlKey || e.metaKey || e.altKey) return;
    const physical = physicalKey(e);
    const previous = pressed.get(physical);
    const key = eventKey(e);
    if (key === 'F9' && !e.shiftKey) {
      e.preventDefault();
      if (!e.repeat) toggleDiag();
      return;
    }
    if (e.repeat && previous) e.preventDefault();
    if (topDialogOpen() || blockedTarget(e)) return;
    const playing = playBox.classList.contains('on');
    if (playing && (key === 'ArrowUp' || key === 'ArrowDown') && ctrlExpandedHud && playerHudVisible() &&
        ctrlComments?.getAttribute('aria-expanded') === 'true' && !e.target.closest?.('#playerMore')) {
      const panel = document.getElementById('plcomments');
      panel.scrollTop += (key === 'ArrowUp' ? -1 : 1) * Math.min(100, panel.clientHeight / 2);
      e.preventDefault();
      return;
    }
    if (e.target.closest?.('#plcomments,#commentsToggle[aria-expanded="true"],#playerMore,#librarySearchPanel') &&
        !(searchScopes?.online && !playing && bindings.search.includes(key))) return;
    const kind = imgState ? gallery : playBox.dataset.media === 'video' ? video : other;
    const scope = playing ? (isDiscovery() ? kind << 4 : kind) : browse;
    const action = actions.find(entry => (entry.mask & scope) && bindings[entry.id].includes(key));
    if (!action || (!playing && !local() && action.id !== 'search') || !action.enabled()) return;
    if (e.repeat && !previous) return;
    e.preventDefault();
    const now = performance.now();
    if (e.repeat && (!action.repeat || previous?.action !== action || previous.scope !== scope ||
        playing && previous.token !== playToken || now - previous.time < action.repeat)) return;
    pressed.set(physical, {action, scope, token: playToken, time: now});
    action.run();
  });
  paintFields();
  paintHints();
})();
