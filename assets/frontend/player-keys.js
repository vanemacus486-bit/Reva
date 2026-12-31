(() => {
  'use strict';
  const player = document.getElementById('play');
  if (!player || !window.playerMarks || document.getElementById('playerKeys')) return;
  const host = [...document.querySelectorAll('#set h3')].find(h => h.textContent.trim() === '播放快捷键')?.parentElement;
  if (!host) return;

  const V1_DEFAULTS = ['a', 'b', 'c', 'd', 'p', 's', 'h', 'g', 'z', 'x'];
  const V2_DEFAULTS = ['q', 'b', 'c', 'e', 'p', 's', 'h', 'g', 'z', 'x'];
  const V1_ALLOWED = [...'abcdefghinpqstuvwxyz'];
  // A / D are fixed video seek keys and must not be reassigned.
  const V2_ALLOWED = V1_ALLOWED.filter(k => k !== 'a' && k !== 'd');
  const V1_KEY = 'bridge.playerKeys.v1';
  const V2_KEY = 'bridge.playerKeys.v2';

  const actions = [
    ['q', '循环起点', () => playerMarks.markA(), '已设 A 点'],
    ['b', '循环终点', () => playerMarks.markB(), 'AB 循环中'],
    ['c', '清除循环', () => playerMarks.clear(), '已清除循环'],
    ['e', '添加书签', () => playerMarks.add(), '已加书签'],
    ['p', '画中画', () => window.playerFrame?.pip()],
    ['s', '截取画面', () => window.playerFrame?.snapshot()],
    ['h', '后退 5 秒', () => jumpTime(-5)],
    ['g', '前进 5 秒', () => jumpTime(5)],
    ['z', '降低倍速', () => adjust(-1)],
    ['x', '提高倍速', () => adjust(1)]
  ];
  const defaults = V2_DEFAULTS.slice();

  function readStored(key, allowed){
    try {
      const stored = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(stored) && stored.length === defaults.length &&
          new Set(stored).size === stored.length &&
          stored.every(k => typeof k === 'string' && allowed.includes(k))) return stored;
    } catch (_) {}
    return null;
  }
  function migrateV1(v1){
    if (v1.length === V1_DEFAULTS.length && v1.every((k, i) => k === V1_DEFAULTS[i])) return V2_DEFAULTS.slice();
    const next = new Array(defaults.length).fill(null);
    const used = new Set();
    v1.forEach((k, i) => {
      if (V2_ALLOWED.includes(k)) { next[i] = k; used.add(k); }
    });
    const fallbackOrder = [...new Set([...V2_DEFAULTS, ...V2_ALLOWED])];
    for (let i = 0; i < next.length; i++) {
      if (next[i]) continue;
      const preferred = V2_DEFAULTS[i];
      let pick = !used.has(preferred) && V2_ALLOWED.includes(preferred)
        ? preferred : fallbackOrder.find(k => !used.has(k));
      if (!pick) pick = V2_DEFAULTS[i];
      next[i] = pick; used.add(pick);
    }
    return next;
  }
  let keys;
  const storedV2 = readStored(V2_KEY, V2_ALLOWED);
  if (storedV2) keys = storedV2;
  else {
    const storedV1 = readStored(V1_KEY, V1_ALLOWED);
    if (storedV1) {
      keys = migrateV1(storedV1);
      try { localStorage.setItem(V2_KEY, JSON.stringify(keys)); } catch (_) {}
    } else keys = defaults.slice();
  }

  const style = document.createElement('style');
  style.textContent = `#playerKeys summary {cursor:pointer;padding:8px 0;color:var(--dim)}
    #playerKeys .bindings {display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:8px 18px}
    #playerKeys label {display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:13px}
    #playerKeys select {color:inherit;background:transparent;border:1px solid var(--line);border-radius:7px;padding:4px 7px}
    #playerKeys option {color:CanvasText;background:Canvas}
    #playerKeys button {margin:10px 0 0}
    #playerKeyHint {position:absolute;z-index:15;left:50%;top:12%;transform:translateX(-50%);color:white;background:rgb(15 16 20 / .78);font:500 14px system-ui;padding:8px 16px;border-radius:24px;pointer-events:none;font-variant-numeric:tabular-nums}
    #playerKeyHint:empty {display:none}`;
  document.head.append(style);
  const details = document.createElement('details');
  details.id = 'playerKeys';
  details.innerHTML = '<summary>自定义播放快捷键</summary><div class="bindings"></div><button type="button" class="ghost">恢复默认键位</button><p role="status"></p>';
  // Replace the shortcut paragraph on pages generated from older shells.
  host.querySelector('h3 + p:has(kbd)')?.remove();
  host.insertAdjacentHTML('beforeend',
    '<div class="key-grid"><span>视频后退 / 前进 5 秒 <kbd>A / D</kbd></span><span>图集翻页 <kbd>A / D</kbd></span>' +
    '<span>显示或隐藏操作 <kbd>M / Ctrl</kbd></span><span>打开或收起评论 <kbd>双击 Ctrl</kbd></span>' +
    '<span>静音 <kbd>Shift + M</kbd></span><span>切换全屏 <kbd>F</kbd></span>' +
    '<span>顺序 / 循环 / 漫游 <kbd>J / K / L</kbd></span><span>返回列表 <kbd>Esc</kbd></span></div>' +
    '<p>按住画面临时加速至 2×。随便刷时，按 <kbd>L</kbd> 或双击视频表示喜欢。图集按 <kbd>S</kbd> 拼合双图。</p>');
  host.append(details);
  const fields = actions.map(([, name], i) => {
    const label = document.createElement('label');
    label.textContent = name;
    const select = document.createElement('select');
    for (const letter of V2_ALLOWED) select.add(new Option(letter.toUpperCase(), letter));
    select.value = keys[i];
    select.onchange = () => {
      const next = keys.slice(), other = keys.indexOf(select.value);
      if (other >= 0) next[other] = keys[i];
      next[i] = select.value;
      save(next, other >= 0 ? '已与「' + actions[other][1] + '」交换键位' : '已保存到本机');
    };
    label.append(select);
    details.querySelector('.bindings').append(label);
    return select;
  });
  function save(next, status){
    try { localStorage.setItem(V2_KEY, JSON.stringify(next)); keys = next; }
    catch (_) { status = '无法保存键位，请检查浏览器存储权限'; }
    fields.forEach((el, i) => el.value = keys[i]);
    details.querySelector('p').textContent = status;
  }
  details.querySelector('button').onclick = () => save(defaults.slice(), '已恢复默认键位');
  const hint = document.createElement('output');
  hint.id = 'playerKeyHint';
  player.append(hint);
  let timer;
  function tell(text){
    clearTimeout(timer);
    hint.textContent = text;
    if (text) timer = setTimeout(() => hint.textContent = '', 1050);
  }
  for (const name of ['bridge:playchange','bridge:playclose']) document.addEventListener(name, () => { tell(''); lastSeekAt = 0; });

  function topDialogOpen(){
    if (document.querySelector('dialog[open]')) return true;
    return ['modal','modal2','modal3','catrule','set','posPop'].some(id =>
      document.getElementById(id)?.classList.contains('on'));
  }
  function editableTarget(target){
    if (!(target instanceof Element)) return true;
    return target.isContentEditable ||
      !!target.closest('input,textarea,select,[role="textbox"],#plcomments,#commentsToggle,.clip-pick,#playerFramePreview');
  }
  function currentMainVideo(){
    if (!player.classList.contains('on') || player.dataset.media !== 'video') return null;
    const video = curVideo();
    if (!video || video.classList.contains('vplive') || video.dataset.aid !== String(playId)) return null;
    return video;
  }
  function seekable(video){
    return !!video && Number.isFinite(video.duration) && video.duration > 0 &&
      Number.isFinite(video.currentTime);
  }
  let lastSeekAt = 0;
  const SEEK_REPEAT_MS = 160;
  function allowSeekRepeat(){
    const now = performance.now();
    if (lastSeekAt && now - lastSeekAt < SEEK_REPEAT_MS) return false;
    lastSeekAt = now;
    return true;
  }
  function jumpTime(delta){
    const v = currentMainVideo();
    if (!seekable(v)) return false;
    const target = Math.max(0, Math.min(v.duration, v.currentTime + delta));
    if (window.playerMarks && typeof window.playerMarks.clearOutside === 'function') {
      window.playerMarks.clearOutside(target);
    }
    seekWithinVideo(v, target);
    tell(Math.floor(target / 60) + ':' + String(Math.floor(target % 60)).padStart(2, '0'));
    return true;
  }
  function adjust(delta){
    setPlaybackRate(PLAYBACK_RATES[Math.max(0, Math.min(PLAYBACK_RATES.length - 1, PLAYBACK_RATES.indexOf(playbackRate) + delta))]);
    tell(playbackRate + '×');
  }
  document.addEventListener('keydown', e => {
    if (!player.classList.contains('on') || e.defaultPrevented || e.isComposing || e.keyCode === 229 ||
        e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    if (topDialogOpen() || editableTarget(e.target)) return;
    if (player.dataset.media !== 'video') return;
    const video = currentMainVideo();
    if (!video) return;
    const key = e.key.toLowerCase();
    if (key === 'a' || key === 'd') {
      if (!seekable(video)) return;
      e.preventDefault();
      if (e.repeat && !allowSeekRepeat()) return;
      lastSeekAt = performance.now();
      jumpTime(key === 'a' ? -5 : 5);
      return;
    }
    const i = keys.indexOf(key);
    if (i < 0) return;
    if (!Number.isFinite(video.duration) || video.dataset.aid !== String(playId)) return;
    e.preventDefault();
    if (i === 6 || i === 7) {
      if (!seekable(video)) return;
      if (e.repeat && !allowSeekRepeat()) return;
      lastSeekAt = performance.now();
      const result = actions[i][2]();
      const feedback = actions[i][3];
      if (feedback && result) tell(feedback);
      return;
    }
    if (e.repeat) return;
    const [, , action, feedback] = actions[i];
    const result = action();
    if (feedback && result) tell(feedback);
    if (i === 1 && !result) tell('先设 A 点，再选更晚的 B 点');
  });
})();
