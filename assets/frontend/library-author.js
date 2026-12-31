(() => {
  'use strict';
  // Native dialog arrows bypass the host's grid/player navigation handler.
  const grid = document.getElementById('grid');
  if (!grid || document.getElementById('libraryAuthor')) return;

  const style = document.createElement('style');
  style.textContent = `
    #grid .meta.auth button[data-action="author"] {
      color:var(--dim);text-underline-offset:3px;justify-self:start;flex:0 1 auto;min-height:24px;cursor:pointer;
    }
    #grid .meta.auth button[data-action="author"]:is(:hover,:focus-visible) {color:var(--ink);text-decoration:underline}
    #libraryAuthor {
      position:fixed;inset:0;box-sizing:border-box;margin:0;width:100%;height:100%;
      max-width:none;max-height:none;border:0;padding:0;overflow:auto;overscroll-behavior:contain;
      color:var(--ink);background:var(--bg);font:inherit;text-align:start;
    }
    #libraryAuthor main {max-width:1160px;margin:auto;padding:0 clamp(16px,4vw,48px) 48px}
    #libraryAuthor [hidden] {display:none!important}
    #libraryAuthor header {display:flex;align-items:center;gap:16px;padding:30px 0 16px}
    #libraryAuthor .la-identity {flex:1;min-width:0}
    #libraryAuthor h1 {margin:0;font-size:clamp(19px,2.1vw,26px);text-overflow:ellipsis;white-space:nowrap;overflow:hidden}
    #libraryAuthor .la-avatar img {position:absolute;inset:0}
    #libraryAuthor .la-avatar {position:relative;display:grid;place-items:center;border-radius:50%;overflow:hidden;flex:none;
      width:58px;aspect-ratio:1;background:var(--s-4);color:var(--dim);font-size:22px}
    #libraryAuthor .la-bio {color:var(--dim);margin:5px 0 0;font-size:13px;line-height:1.6;overflow-wrap:anywhere;
      display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
    #libraryAuthor nav {display:flex;align-items:center;gap:clamp(12px,2vw,26px);height:54px;position:sticky;top:0;
      z-index:2;background:var(--bg);border-bottom:1px solid var(--line-3);margin-bottom:20px}
    #libraryAuthor nav button {font:500 14px var(--sans);color:var(--dim);height:100%;padding:0;border:0;background:none}
    #libraryAuthor nav button:hover,#libraryAuthor nav button[aria-pressed=true] {color:var(--ink)}
    #libraryAuthor nav button[aria-pressed=true] {box-shadow:inset 0 -2px var(--ink)}
    #libraryAuthor .la-month {margin-left:auto;max-width:36%;font-size:12px}
    #libraryAuthor .la-refresh {font-size:13px}
    #libraryAuthor .la-posts {display:grid;grid-template-columns:repeat(auto-fill,minmax(min(168px,44%),1fr));
      gap:24px 16px;margin:0;padding:0;list-style:none}
    #libraryAuthor .la-posts li {min-width:0;border:0;content-visibility:auto;contain-intrinsic-height:auto 300px}
    #libraryAuthor .la-post {width:100%;display:block;text-align:left;cursor:pointer;color:inherit;border-radius:9px}
    #libraryAuthor .la-cover {display:grid;place-items:center;position:relative;overflow:hidden;aspect-ratio:3/4;
      border-radius:9px;background:var(--s-4);color:var(--dim);font-size:12px}
    #libraryAuthor .la-cover img {position:absolute;inset:0;transition:transform .18s ease-out}
    @media(prefers-reduced-motion:no-preference){#libraryAuthor .la-post:hover img {transform:scale(1.035)}}
    #libraryAuthor .la-cover small {position:absolute;z-index:1;right:8px;bottom:8px;background:#000a;color:white;
      font:12px/1.5 var(--sans);padding:1px 6px;border-radius:5px;font-variant-numeric:tabular-nums}
    #libraryAuthor .la-cover .la-pin {left:8px;top:8px;right:auto;bottom:auto}
    #libraryAuthor .la-post .la-title {margin-top:9px;font:500 14px/1.5 var(--sans)}
    #libraryAuthor .la-post .la-meta {font:12px/1.4 var(--sans);font-variant-numeric:tabular-nums}
    #libraryAuthor .la-foot {display:flex;align-items:center;gap:14px;flex-wrap:wrap;justify-content:center;
      padding:30px 0 6px;color:var(--dim);font-size:13px}
    #libraryAuthor .la-public[aria-busy=true] .la-posts:empty {height:180px;border-radius:9px;
      background:repeating-linear-gradient(90deg,var(--s-2) 0 calc(20% - 12px),transparent calc(20% - 12px) 20%)}
    @media(max-width:600px){#libraryAuthor header{gap:10px;padding:16px 0 6px}
      #libraryAuthor .la-avatar {width:38px} #libraryAuthor .la-posts {gap:18px 10px}}
    #play #plprofile {display:flex;gap:10px;align-items:center;text-align:left;width:100%;padding:12px 0 4px;
      font:13px var(--sans);color:var(--dim)}
    #plprofile strong {flex:1;font-size:15px;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    #play #plprofile:hover,#play #playerAuthor:hover {color:var(--ink);text-decoration:underline;text-underline-offset:4px}
    #play #playerAuthor {text-shadow:inherit;color:#eee;padding:4px 0;cursor:pointer}
    #play #profileBack {position:absolute;top:18px;left:20px;background:#161618ce;border-radius:10px;padding:9px 14px;
      color:#fff;font:13px var(--sans);z-index:2}
    #play #profileBack[hidden] {display:none}
    #libraryAuthor .la-filters {display:flex;align-items:center;flex-wrap:wrap;gap:10px 16px;margin:18px 0}
    #libraryAuthor select,#libraryAuthor .ghost {color:inherit;background:var(--s-2);border:1px solid var(--line-3);
      border-radius:8px;font:inherit;padding:7px 10px}
    #libraryAuthor button:disabled {opacity:.55;cursor:default}
    #libraryAuthor button:focus-visible,#libraryAuthor select:focus-visible,
    #grid .meta.auth button[data-action="author"]:focus-visible {outline:2px solid var(--mark);outline-offset:2px}
    #libraryAuthor .la-summary,#libraryAuthor .la-meta {color:var(--dim);font-size:13px}
    #libraryAuthor :is(.la-summary,.la-empty) {margin:0}
    #libraryAuthor .la-rows {list-style:none;margin:0;padding:0}
    #libraryAuthor li {border-bottom:1px solid var(--line-3)}
    #libraryAuthor .la-work {display:grid;grid-template-columns:72px minmax(0,1fr);align-items:center;
      width:100%;padding:10px 6px;gap:12px;color:inherit;background:transparent;border:0;
      border-radius:6px;text-align:start;font:inherit;cursor:pointer}
    #libraryAuthor .la-work:hover {background:var(--hover)}
    #libraryAuthor .la-thumb {width:72px;height:54px;border-radius:5px;background:var(--s-4);overflow:hidden}
    #libraryAuthor img {display:block;width:100%;height:100%;object-fit:cover}
    #libraryAuthor .la-title {display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    #libraryAuthor .la-meta {display:block;margin-top:4px}
  `;
  document.head.append(style);

  const dialog = document.createElement('dialog');
  dialog.id = 'libraryAuthor';
  dialog.setAttribute('aria-labelledby', 'libraryAuthorName');
  dialog.innerHTML = `
    <main>
      <header>
        <button type="button" class="ghost la-back" autofocus>← 返回</button>
        <span class="la-avatar" aria-hidden="true"></span>
        <div class="la-identity"><h1 id="libraryAuthorName"></h1><p class="la-bio" hidden></p></div>
        <button type="button" class="ghost la-follow">关注</button>
      </header>
      <nav aria-label="作品范围">
        <button type="button" class="la-online">个人主页</button>
        <button type="button" class="la-local">我的库</button>
        <select class="la-month" aria-label="按发布月份筛选已加载作品" hidden></select>
        <button type="button" class="la-refresh" hidden>刷新</button>
      </nav>
      <section class="la-public" hidden>
        <ul class="la-posts" aria-label="公开作品"></ul>
        <div class="la-foot"><span role="status"></span><button type="button" class="ghost la-more" hidden></button></div>
      </section>
      <div class="la-filters">
        <label>来源 <select class="la-source"><option value="all">全部</option>
          <option value="fav">收藏</option><option value="like">喜欢</option></select></label>
        <label>排序 <select class="la-sort"><option value="new">最新发布</option>
          <option value="old">最早发布</option><option value="likes">点赞最多</option></select></label>
        <p class="la-summary" role="status"></p>
      </div>
      <ul class="la-rows" aria-label="本地作品"></ul>
      <p class="la-empty" hidden></p>
    </main>`;
  document.body.append(dialog);

  const back = dialog.querySelector('.la-back');
  const follow = dialog.querySelector('.la-follow');
  const name = dialog.querySelector('h1');
  const source = dialog.querySelector('.la-source');
  const sort = dialog.querySelector('.la-sort');
  const summary = dialog.querySelector('.la-summary');
  const list = dialog.querySelector('.la-rows');
  const empty = dialog.querySelector('.la-empty');
  const sources = [['fav', '收藏'], ['like', '喜欢']];
  let session = null;
  let escapeHeld = false;

  const $ = selector => dialog.querySelector(selector);
  const online = $('.la-online'), local = $('.la-local'), posts = $('.la-posts');
  const panel = $('.la-public'), month = $('.la-month'), more = $('.la-more');
  const reload = $('.la-refresh'), status = $('.la-foot span'), avatar = $('.la-avatar'), bio = $('.la-bio');
  const profile = document.createElement('button');
  profile.id = 'plprofile';
  profile.type = 'button';
  profile.innerHTML = '<strong></strong><span>个人主页 ›</span>';
  document.getElementById('plmeta').before(profile);
  const caption = document.createElement('button');
  caption.type = 'button';
  caption.id = 'playerAuthor';
  caption.title = '查看个人主页';
  document.getElementById('playerAuthor').replaceWith(caption);
  // Keep the transport as the first Tab stop when focus leaves the video.
  playerHud.append(caption.parentElement);
  const profileBack = document.createElement('button');
  profileBack.type = 'button';
  profileBack.id = 'profileBack';
  profileBack.textContent = '← 个人主页';
  profileBack.hidden = true;
  playerHud.append(profileBack);
  const messages = {
    cookie:'请先在 Reva 登录抖音，再重试', verification:'抖音要求安全验证，请稍后再试',
    mismatch:'博主身份不一致，已停止加载', unavailable:'这个主页暂时不可见', busy:'正在处理其他请求，请稍后重试',
    stale:'浏览已超时，请刷新主页', unauthorized:'播放服务已更新，请重新打开 Reva',
    input:'无法识别这条作品的作者', service:'本地播放服务尚未就绪，请稍后重试'
  };
  function accountId(){ return window.BRIDGE_ACCOUNT?.id || 'legacy'; }
  function picture(host, url){
    if (!url || !url.startsWith('https://')) return;
    const img = new Image();
    img.alt = ''; img.loading = 'lazy'; img.decoding = 'async'; img.referrerPolicy = 'no-referrer';
    img.onerror = () => img.remove();
    img.src = url;
    host.append(img);
  }
  function postNode(row){
    const li = document.createElement('li');
    li.innerHTML = '<button type="button" class="la-post"><span class="la-cover" aria-hidden="true">暂无封面<small></small></span><span class="la-title"></span><span class="la-meta"></span></button>';
    const btn = li.firstElementChild, cover = btn.firstElementChild;
    btn.dataset.id = row.aweme_id;
    btn.title = row.desc || '无标题';
    btn.querySelector('.la-title').textContent = splitDesc(row.desc).text || btn.title;
    btn.querySelector('.la-meta').textContent = (row.publish || '日期未知') + (session.works.has(row.aweme_id) ? ' · 已在库' : '');
    cover.querySelector('small').textContent = row.kind === 'video' ? (row.dur ? fmtDur(row.dur) : '视频') : '图文';
    if (row.pinned) cover.insertAdjacentHTML('beforeend','<small class="la-pin">置顶</small>');
    picture(cover, row.cover);
    return li;
  }
  function paintPosts(){
    const state = session, chosen = month.value;
    const rows = [...state.posts.values()].sort((a,b) => b.create_time - a.create_time);
    const months = new Set(rows.map(row => row.publish.slice(0,7)).filter(Boolean));
    month.replaceChildren(new Option('全部月份',''), ...Array.from(months, key => new Option(key.replace('-',' 年 ') + ' 月', key)));
    month.value = months.has(chosen) ? chosen : '';
    month.disabled = !months.size;
    state.visible = rows.filter(row => !month.value || row.publish.startsWith(month.value));
    posts.replaceChildren(...state.visible.map(row => {
      if (!state.nodes.has(row.aweme_id)) state.nodes.set(row.aweme_id, postNode(row));
      return state.nodes.get(row.aweme_id);
    }));
    panel.setAttribute('aria-busy', String(!!state.request));
    reload.disabled = !!state.request;
    status.textContent = state.request ? (rows.length ? '正在加载…' : '正在读取公开作品…') :
      state.error ? messages[state.error] || '作品加载失败，请检查网络后重试' :
      rows.length ? (month.value ? '本月已加载 ' + state.visible.length : '已加载 ' + rows.length) + ' 条' :
      state.more ? '本页暂无可见作品' : '暂无公开作品';
    more.hidden = !!state.request || !(state.error || state.more);
    more.textContent = state.error === 'stale' ? '刷新主页' : state.error ? '重试' : '加载更早作品';
  }
  async function fetchPosts(reset = false){
    const state = session;
    if (!current() || state.request) return;
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), 30000);
    state.request = request;
    state.error = '';
    paintPosts();
    const cursor = reset ? '0' : state.cursor;
    const valid = () => current() && state === session && state.request === request;
    try {
      await window.bridgeServicesReady?.();
      if (!valid()) return;
      const query = new URLSearchParams({id:state.id,cursor});
      if (/^\d+$/.test(state.uid)) query.set('uid',state.uid);
      if (state.author?.sec_uid) query.set('sec_uid',state.author.sec_uid);
      if (reset) query.set('fresh','1');
      const response = await bridgeFetch(RESOLVER + '/author-profile?' + query, {signal:request.signal,cache:'no-store'});
      const result = await response.json();
      if (!valid()) return;
      if (!response.ok || !result.ok) throw Error(result.err || 'service');
      const author = result.author;
      if (!author?.uid || (state.uid && state.uid !== author.uid) || (state.author && state.author.sec_uid !== author.sec_uid)) throw Error('mismatch');
      const page = [];
      for (const raw of result.items){
        if (raw.author_uid !== author.uid || raw.author_sec_uid !== author.sec_uid) continue;
        const row = discoverRow(raw);
        if (!row) continue;
        const kind = raw.kind || 'video';
        if (row.publish) row.publish = new Date((row.create_time + 28800) * 1000).toISOString().slice(0,10);
        if (kind !== 'video') row.url = row.url.replace('/video/','/note/');
        page.push({...row,kind,media_kind:kind,cover:raw.cover,pinned:!!raw.pinned});
      }
      if (reset){
        state.posts.clear(); state.nodes.clear(); state.cursors.clear();
        month.value = ''; dialog.scrollTop = 0;
      }
      if (!state.author || reset){
        state.author = author;
        name.textContent = author.name || state.name || '未知作者';
        avatar.textContent = Array.from(name.textContent)[0];
        picture(avatar, author.avatar);
        bio.textContent = author.bio || ''; bio.hidden = !author.bio;
      }
      state.cursors.add(cursor);
      state.cursor = String(result.cursor || '0');
      state.more = result.has_more && state.cursor !== '0' && !state.cursors.has(state.cursor);
      for (const row of page) if (!state.posts.has(row.aweme_id)) state.posts.set(row.aweme_id, row);
    } catch (error){
      if (valid()) state.error = error.message;
    } finally {
      clearTimeout(timer);
      if (valid()){ state.request = null; paintPosts(); }
      else if (state === session && !current()) leave();
    }
  }
  function changeTab(showOnline){
    if (!current()) return;
    session.online = showOnline;
    online.setAttribute('aria-pressed', String(showOnline));
    local.setAttribute('aria-pressed', String(!showOnline));
    panel.hidden = reload.hidden = month.hidden = !showOnline;
    $('.la-filters').hidden = list.hidden = showOnline;
    follow.hidden = showOnline;
    empty.hidden = showOnline || !!list.childElementCount;
    dialog.scrollTop = 0;
    if (showOnline && !session.author && !session.request) fetchPosts();
  }
  online.onclick = () => changeTab(true);
  local.onclick = () => changeTab(false);
  month.onchange = () => { paintPosts(); dialog.scrollTop = 0; };
  reload.onclick = () => fetchPosts(true);
  more.onclick = () => fetchPosts(session.error === 'stale');
  profile.onclick = caption.onclick = event => {
    if (!playId) return;
    if (session?.playing) {
      if (authorMode && !authorMode.profile) exitAuthorMode();
      if (!session.online) changeTab(true);
      returnFromProfile(); return;
    }
    enter(playId, itemOf(playId), event.currentTarget);
  };
  profileBack.onclick = () => returnFromProfile();
  function current(){ return session && session.account === accountId(); }
  function rowInView(id){ return IDX[viewKey()]?.[id] || itemOf(id); }
  function gridCard(id){ return id ? grid.querySelector('.card[data-id="' + CSS.escape(id) + '"]') : null; }
  function workButton(id){ return id ? list.querySelector('[data-id="' + CSS.escape(id) + '"]') : null; }
  function publication(row){ return String(row.publish || '').trim(); }
  function byDate(a, b, oldest = false){
    const first = publication(a), second = publication(b);
    if (!first || !second) return Number(!first) - Number(!second);
    return oldest ? first.localeCompare(second) : second.localeCompare(first);
  }
  function likes(row){ return row.digg != null && row.digg !== '' && Number.isFinite(+row.digg) ? +row.digg : -1; }

  function collect(){
    const works = new Map();
    const incomplete = [];
    for (const [key] of sources){
      for (const row of DATA[key] || []){
        const id = String(row.aweme_id || '');
        if (!id || row.dead) continue;
        const uid = authKey(row);
        if (session.uid ? uid !== session.uid : id !== session.id){
          if (session.uid && !uid) incomplete.push({id, key, row});
          continue;
        }
        const work = works.get(id) || {id, rows:new Map()};
        work.rows.set(key, row);
        works.set(id, work);
      }
    }
    // An exact work ID links source copies even if one copy lacks author metadata.
    for (const {id, key, row} of incomplete){
      const work = works.get(id);
      if (work && !work.rows.has(key)) work.rows.set(key, row);
    }
    for (const work of works.values()){
      const copies = [...work.rows.values()];
      const verified = session.uid ? copies.filter(row => authKey(row) === session.uid) : copies;
      work.row = verified.sort((a, b) => byDate(a, b) || likes(b) - likes(a))[0];
    }
    session.works = works;
    session.fav = DATA.fav;
    session.like = DATA.like;
    session.build = dataBuild;
  }

  function paintFollow(){
    const on = !!session.uid && following.has(session.uid);
    follow.disabled = !session.uid || !personalEditAllowed();
    follow.textContent = on ? '取消关注' : '关注';
    follow.title = session.uid ? '仅保存在 Reva 本地' : '缺少作者 UID';
  }

  function paintWorks(keepPosition){
    const activeId = document.activeElement?.closest('.la-work')?.dataset.id;
    const y = dialog.scrollTop;
    const headerBottom = dialog.querySelector('header').getBoundingClientRect().bottom;
    const anchor = keepPosition && dialog.open && Array.from(list.children).find(el => el.getBoundingClientRect().bottom > headerBottom);
    const spot = anchor && {id:anchor.firstElementChild.dataset.id, top:anchor.getBoundingClientRect().top};
    const all = [...session.works.values()];
    const newest = all.slice().sort((a, b) => byDate(a.row, b.row)).find(work => work.row.author);
    name.textContent = String(session.author?.name || newest?.row.author || session.name || '未知作者').replace(/^@+\s*/, '') || '未知作者';
    const visible = all.filter(work => source.value === 'all' || work.rows.has(source.value));
    visible.sort((a, b) => (sort.value === 'likes' ? likes(b.row) - likes(a.row) : 0)
      || byDate(a.row, b.row, sort.value === 'old') || a.id.localeCompare(b.id));
    const frag = document.createDocumentFragment();
    for (const {id, row, rows} of visible){
      const li = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'la-work';
      button.dataset.id = id;
      button.innerHTML = '<span class="la-thumb" aria-hidden="true"></span><span><span class="la-title"></span><span class="la-meta"></span></span>';
      const img = document.createElement('img');
      img.alt = '';
      img.loading = 'lazy';
      img.decoding = 'async';
      img.addEventListener('error', () => img.remove(), {once:true});
      img.src = './covers/' + encodeURIComponent(id) + '.jpg';
      button.firstElementChild.append(img);
      const title = splitDesc(row.desc).text || '无标题';
      button.querySelector('.la-title').textContent = title;
      const meta = sources.filter(([key]) => rows.has(key)).map(([, label]) => label);
      const date = publication(row).slice(0, 10);
      if (date) meta.push('发布 ' + date);
      if (likes(row) >= 0) meta.push('♥ ' + likes(row));
      button.querySelector('.la-meta').textContent = meta.join(' · ');
      li.append(button);
      frag.append(li);
    }
    list.replaceChildren(frag);
    summary.textContent = visible.length + ' 条本地作品';
    empty.hidden = session.online || visible.length > 0;
    empty.textContent = source.value === 'all' ? '库内暂无作品' : '此来源暂无作品';
    if (activeId) (workButton(activeId) || source).focus({preventScroll:true});
    const next = spot && workButton(spot.id)?.parentElement;
    if (keepPosition && dialog.open){
      dialog.scrollTop = next ? dialog.scrollTop + next.getBoundingClientRect().top - spot.top : y;
    }
  }

  function refresh(){
    if (!session) return;
    if (!current()){ leave(); return; }
    if (session.fav !== DATA.fav || session.like !== DATA.like || session.build !== dataBuild){
      collect();
      paintWorks(true);
    }
    paintFollow();
  }
  // The host repaints its counts after payload swaps and following changes, even at equal counts.
  const counts = new MutationObserver(refresh);

  function leave(){
    if (!session) return;
    const origin = session;
    session = null;
    origin.request?.abort();
    counts.disconnect();
    if (dialog.open) dialog.close();
    profileBack.hidden = true;
    posts.replaceChildren(); list.replaceChildren();
    document.body.append(dialog);
    if (origin.account !== accountId() || origin.view !== viewKey()) return;
    if (origin.trigger){
      if (!playId) return;
      if (origin.switched){
        dropAuthorMode();
        if (origin.previousMode){ authorMode = origin.previousMode; renderAuthorPanel(); }
        openPlay(origin.id);
        const token = playToken;
        const restore = event => {
          const el = event.target;
          if (token !== playToken || el !== curVideo() && el !== imgMusicEl()) return;
          if (Number.isFinite(el.duration) && origin.time < el.duration) el.currentTime = origin.time;
          if (origin.paused){ el.pause(); screenBox().querySelector('video.vplive')?.pause(); }
          clear();
        };
        const clear = () => {
          screenBox().removeEventListener('playing',restore,true);
          document.removeEventListener('bridge:playchange',clear);
          document.removeEventListener('bridge:playclose',clear);
        };
        screenBox().addEventListener('playing',restore,true);
        document.addEventListener('bridge:playchange',clear);
        document.addEventListener('bridge:playclose',clear);
      } else if (!origin.paused && playId === origin.id){
        for (const media of origin.resume) if (media.isConnected) startPlay(media, playId);
      }
      setPlayerHud(true);
      setPlayerMore(origin.trigger === profile);
      focusPlayer();
      return;
    }
    const anchor = origin.anchor;
    const batch = BATCHES[origin.view]?.findIndex(b => b.items.some(row => String(row.aweme_id) === origin.batchId));
    if (origin.played && batch >= 0 && ST[tab].batch !== batch && !searching()) setBatch(batch, false);
    if (anchor && gridCard(anchor.id)) restoreAnchor(anchor);
    focusContext(gridCard(origin.id) || gridCard(captureAnchor()?.id) || grid);
  }

  function pauseMedia(){
    const active = [...screenBox().querySelectorAll('video,audio')].filter(el => !el.paused && !el.ended);
    active.forEach(el => el.pause());
    return active;
  }
  // A resolver may finish after the profile has already opened.
  screenBox().addEventListener('play', e => {
    if (!dialog.open || !session?.trigger) return;
    e.target.pause();
    if (!session.switched){ session.resume.push(e.target); session.paused = false; }
  }, true);
  function enter(id, row, trigger = null){
    if (!row) return;
    const view = viewKey();
    const batch = BATCHES[view]?.[ST[tab].batch];
    const batchId = batch?.items.find(item => String(item.aweme_id) === id)?.aweme_id ?? batch?.items[0]?.aweme_id;
    session = {id, uid:authKey(row), name:row.author, view, batchId:String(batchId || ''),
               account:accountId(), anchor:captureAnchor(), trigger, posts:new Map(), nodes:new Map(),
               cursors:new Set(), cursor:'0', previousMode:authorMode};
    if (trigger){
      session.time = (curVideo() || imgMusicEl())?.currentTime || 0;
      session.resume = pauseMedia(); session.paused = !session.resume.length;
      playBox.append(dialog);
    }
    posts.replaceChildren();
    avatar.textContent = Array.from(row.author || '博')[0];
    bio.hidden = true; bio.textContent = '';
    source.value = 'all';
    sort.value = 'new';
    collect();
    paintWorks(false);
    paintFollow();
    counts.observe(document.getElementById('sub'), {childList:true});
    dialog.showModal();
    month.value = '';
    changeTab(!!trigger);
  }

  grid.addEventListener('click', event => {
    const control = event.target.closest('button[data-action="author"]');
    const card = control?.closest('.card');
    if (!card || card.classList.contains('dead') || !card.dataset.id) return;
    const row = rowInView(card.dataset.id);
    if (!row) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    enter(card.dataset.id, row);
  }, true);

  back.addEventListener('click', leave);
  follow.addEventListener('click', () => {
    if (!current()){ leave(); return; }
    toggleFollowing(session.uid);
    paintFollow();
  });
  for (const select of [source, sort]) select.addEventListener('change', () => {
    if (!current()){ leave(); return; }
    paintWorks(false);
    dialog.scrollTop = 0;
  });
  function playSelection(event){
    const button = event.target.closest('.la-work,.la-post');
    if (!button || !current()) return;
    const rows = session.online ? session.visible :
      Array.from(list.querySelectorAll('.la-work'), el => session.works.get(el.dataset.id).row);
    const pool = new Map(rows.map(row => [row.aweme_id, row]));
    const id = button.dataset.id;
    if (!pool.has(id)) return;
    session.played = true;
    session.playing = id;
    session.playScroll = dialog.scrollTop;
    dialog.close();
    profileBack.hidden = false;
    if (session.trigger){
      if (session.switched) dropAuthorMode();
      session.switched = true;
      setPlayerHud(false);
      openAuthorMode(pool, id, session.online);
    } else {
      openLibraryQueue(id,rows,session.online ? '个人主页' : '作者作品',session.online ? pool : null);
    }
  }
  list.addEventListener('click', playSelection);
  posts.addEventListener('click', playSelection);
  function showAgain(){
    if (!current()){ leave(); return; }
    refresh();
    const state = session;
    const target = state.online ? state.nodes.get(state.playing) : workButton(state.playing)?.parentElement;
    state.playing = null;
    profileBack.hidden = true;
    dialog.showModal();
    focusContext(target || (state.online ? posts : list));
    dialog.scrollTop = state.playScroll;
  }
  document.addEventListener('bridge:profileback', event => {
    if (!session) return;
    if (dialog.open){ event.preventDefault(); leave(); return; }
    if (!session.playing || (authorMode && !authorMode.profile)) return;
    event.preventDefault();
    if (session.trigger){ pauseMedia(); showAgain(); }
    else closePlay();
  });
  document.addEventListener('bridge:playclose', () => {
    const returning = session;
    if (!returning) return;
    if (returning.trigger){ leave(); return; }
    // closePlay dispatches before its own focus and media cleanup.
    if (returning.playing) queueMicrotask(() => { if (session === returning) showAgain(); });
  });
  document.addEventListener('bridge:playchange', () => {
    if (!session?.playing || (authorMode && !authorMode.profile)) return;
    session.playing = playId;
  });

  dialog.addEventListener('cancel', event => { event.preventDefault(); leave(); });
  function ownKeys(event){
    if (event.key === 'Escape' && escapeHeld){
      if (event.type === 'keyup') escapeHeld = false;
      event.stopImmediatePropagation();
      event.preventDefault();
      return;
    }
    if (!dialog.open) return;
    // Native select menus, Tab and button activation keep their default actions.
    event.stopImmediatePropagation();
    if (event.type === 'keydown' && event.key === 'Escape' && !event.isComposing && event.keyCode !== 229
        && !event.ctrlKey && !event.altKey && !event.metaKey){
      event.preventDefault();
      escapeHeld = true;
      leave();
    }
  }
  window.addEventListener('keydown', ownKeys, true);
  window.addEventListener('keyup', ownKeys, true);
  window.addEventListener('blur', () => { escapeHeld = false; });
})();
