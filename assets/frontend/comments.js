/* On-demand, read-only comments. Install dynamically for retained legacy shells. */
(function initComments(){
  'use strict';
  const body = document.querySelector('#play .pbody');
  if (!body || document.getElementById('plcomments')) return;
  const quick = document.getElementById('commentsToggle');
  const section = document.createElement('section');
  section.id = 'plcomments'; section.className = quick ? 'player-panel comments' : 'psec comments';
  const toggle = quick || document.createElement('button');
  if (!quick) {
    toggle.type = 'button'; toggle.id = 'commentsToggle'; toggle.textContent = '评论区';
    section.append(toggle);
  } else {
    section.hidden = true;
    section.setAttribute('aria-label', '评论');
    quick.setAttribute('aria-controls', section.id);
  }
  toggle.setAttribute('aria-expanded', 'false');
  if (!quick) toggle.setAttribute('aria-controls', 'commentsPanel');
  const panel = document.createElement('div');
  panel.id = 'commentsPanel'; panel.hidden = true; panel.tabIndex = 0;
  panel.setAttribute('aria-label', '作品评论');
  const status = document.createElement('p');
  status.className = 'comments-status'; status.setAttribute('role', 'status');
  const list = document.createElement('div'); list.className = 'comments-list';
  const more = document.createElement('button'); more.type = 'button'; more.hidden = true;
  panel.append(status, list, more); section.append(panel);
  if (quick) quick.closest('.player-hud').append(section);
  else body.append(section);
  function accountScope(){
    const account = window.BRIDGE_ACCOUNT || {};
    return [account.managed, account.id || '', account.port || 9021, window.BRIDGE_AUTH || ''].join('|');
  }
  let current = '', generation = 0, root = null, sessionScope = accountScope();
  const pending = new Set();
  let mediaObserver = null, observerGeneration = -1;
  let preview = null, previewTrigger = null;
  const MEDIA_HOSTS = ['douyinpic.com', 'byteimg.com'];
  const MEDIA_TYPES = new Set(['image', 'animated', 'sticker']);

  function mediaUrl(value){
    if (typeof value !== 'string' || !value || value.length > 4096) return '';
    if (value !== value.trim() || /[\s\u0000-\u001f\u007f\\]/.test(value)) return '';
    let url;
    try { url = new URL(value); } catch (_) { return ''; }
    if (url.protocol !== 'https:' || url.username || url.password || url.hash) return '';
    if (url.port && url.port !== '443') return '';
    const host = url.hostname.toLowerCase();
    if (!host || host.startsWith('.') || host.endsWith('.') || host.includes('..')) return '';
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host) || host.startsWith('[') || host.includes(':')) return '';
    if (!/^[a-z0-9.-]+$/.test(host)) return '';
    if (!MEDIA_HOSTS.some(suffix => host === suffix || host.endsWith('.' + suffix))) return '';
    return value;
  }

  function readMedia(value){
    if (!Array.isArray(value)) return [];
    const media = [];
    for (const item of value){
      if (!item || typeof item !== 'object' || !MEDIA_TYPES.has(item.type)) continue;
      const thumbnail = mediaUrl(item.thumbnail);
      const url = mediaUrl(item.url) || thumbnail;
      if (!url) continue;
      const width = Number.isInteger(item.width) && item.width > 0 && item.width <= 10000 ? item.width : 0;
      const height = Number.isInteger(item.height) && item.height > 0 && item.height <= 10000 ? item.height : 0;
      media.push({type: item.type, url, thumbnail: thumbnail || url, width, height,
                  animated: item.animated === true || item.type === 'animated'});
      if (media.length >= 9) break;
    }
    return media;
  }

  function readSegments(comment){
    if (!Array.isArray(comment.segments)) return null;
    const segments = [];
    for (const segment of comment.segments.slice(0, 64)){
      if (!segment || typeof segment !== 'object') continue;
      if (typeof segment.text !== 'string') continue;
      if (segment.type === 'emoji'){
        const fallback = mediaUrl(segment.fallback);
        const url = mediaUrl(segment.url) || fallback;
        segments.push({type: url ? 'emoji' : 'text', text: segment.text.slice(0, 40), url, fallback});
      } else {
        segments.push({type: 'text', text: segment.text.slice(0, 4000)});
      }
    }
    return segments;
  }

  function closePreview(restore){
    if (!preview || preview.hidden) return;
    preview.hidden = true;
    section.classList.remove('preview-open');
    const image = preview.querySelector('img');
    if (image) image.removeAttribute('src');
    const trigger = previewTrigger;
    previewTrigger = null;
    if (restore !== false && trigger?.isConnected) panel.focus({preventScroll: true});
  }

  function ensurePreview(){
    if (preview) return preview;
    preview = document.createElement('div');
    preview.id = 'commentsPreview'; preview.className = 'comment-preview'; preview.hidden = true;
    preview.setAttribute('role', 'dialog'); preview.setAttribute('aria-modal', 'true');
    preview.setAttribute('aria-label', '图片预览');
    const frame = document.createElement('div'); frame.className = 'comment-preview-frame';
    const image = document.createElement('img'); image.alt = '评论图片'; image.decoding = 'async';
    image.referrerPolicy = 'no-referrer'; image.draggable = false;
    const failure = line('p', 'comment-preview-error', '图片加载失败');
    failure.hidden = true;
    image.addEventListener('error', () => {
      if (!image.getAttribute('src')) return;
      if (retryImage(image, image.dataset.fallback)) return;
      image.hidden = true;
      failure.hidden = false;
    });
    frame.append(image, failure);
    const close = document.createElement('button'); close.type = 'button';
    close.className = 'comment-preview-close'; close.setAttribute('aria-label', '关闭预览');
    close.textContent = '×';
    preview.append(frame, close);
    preview.addEventListener('click', event => {
      if (event.target === preview || event.target === frame) closePreview();
    });
    close.addEventListener('click', () => closePreview());
    section.append(preview);
    return preview;
  }

  function openPreview(item, trigger){
    if (accountScope() !== sessionScope){
      reset(''); status.textContent = '账号已变化，请重新打开播放页'; return;
    }
    const url = mediaUrl(item && item.url);
    if (!url) return;
    const box = ensurePreview();
    const image = box.querySelector('img');
    previewTrigger = trigger;
    image.alt = item.type === 'sticker' ? '表情' : '评论图片';
    image.dataset.fallback = item.thumbnail;
    image.hidden = false;
    box.querySelector('.comment-preview-error').hidden = true;
    image.src = url;
    box.hidden = false;
    section.classList.add('preview-open');
    box.querySelector('.comment-preview-close').focus({preventScroll: true});
  }

  function retryImage(img, fallback){
    if (!fallback || fallback === img.getAttribute('src')) return false;
    img.src = fallback;
    return true;
  }

  function activateMedia(img){
    if (!img || !img.isConnected || img.getAttribute('src')) return;
    img.src = img.dataset.src;
  }

  function observeMedia(container){
    if (!('IntersectionObserver' in window)){
      container.querySelectorAll('img[data-src]').forEach(activateMedia);
      return;
    }
    if (!mediaObserver){
      observerGeneration = generation;
      mediaObserver = new IntersectionObserver(entries => {
        if (observerGeneration !== generation) return;
        if (accountScope() !== sessionScope){
          reset(''); status.textContent = '账号已变化，请重新打开播放页'; return;
        }
        for (const entry of entries){
          const img = entry.target.querySelector('img[data-src]');
          if (!img || !img.isConnected) continue;
          if (entry.isIntersecting) activateMedia(img);
          else if (img.dataset.animated === '1') img.removeAttribute('src');
        }
      }, {root: null, rootMargin: '200px 0px'});
    }
    container.querySelectorAll('.comment-media-open').forEach(el => mediaObserver.observe(el));
  }

  function reset(id){
    const restoreFocus = section.contains(document.activeElement);
    closePreview(false);
    if (mediaObserver){ mediaObserver.disconnect(); mediaObserver = null; }
    observerGeneration = -1;
    generation++; current = id || ''; sessionScope = accountScope();
    pending.forEach(controller => controller.abort()); pending.clear();
    list.replaceChildren(); status.textContent = ''; more.hidden = true;
    root = {cursor:'0', busy:false, loaded:false, seen:new Set()};
    if (restoreFocus && current && playBox.classList.contains('on')) focusPlayer();
    if (!panel.hidden && current) load(root, list, status, more, '');
  }
  function line(tag, name, value){
    const element = document.createElement(tag); element.className = name;
    element.textContent = value; return element;
  }
  function renderText(comment, media){
    const segments = readSegments(comment);
    if (!compactSegments(segments)){
      if (comment.text || !media.length) return line('p', 'comment-text', comment.text || '（非文字评论）');
      return null;
    }
    const text = document.createElement('p'); text.className = 'comment-text';
    for (const segment of segments){
      if (segment.type === 'emoji'){
        const img = document.createElement('img');
        img.className = 'comment-emoji'; img.alt = segment.text; img.title = segment.text;
        img.loading = 'lazy'; img.decoding = 'async'; img.referrerPolicy = 'no-referrer';
        img.draggable = false;
        img.addEventListener('error', () => {
          if (img.isConnected && !retryImage(img, segment.fallback)) {
            img.replaceWith(document.createTextNode(segment.text));
          }
        });
        img.src = segment.url;
        text.append(img);
      } else if (segment.text){
        text.append(document.createTextNode(segment.text));
      }
    }
    if (!text.childNodes.length){
      if (comment.text) text.textContent = comment.text;
      else if (media.length) return null;
      else text.textContent = '（非文字评论）';
    }
    return text;
  }
  function compactSegments(segments){
    if (!segments || !segments.length) return false;
    return segments.some(segment => segment.type === 'emoji' || !!segment.text);
  }
  function renderMedia(media){
    if (!media.length) return null;
    const box = document.createElement('div');
    box.className = 'comment-media';
    for (const item of media){
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'comment-media-open' + (item.type === 'sticker' ? ' comment-media-sticker' : '');
      button.setAttribute('aria-label', item.type === 'sticker' ? '放大表情' : '放大图片');
      const img = document.createElement('img');
      img.alt = item.type === 'sticker' ? '表情' : '评论图片';
      img.loading = 'lazy'; img.decoding = 'async'; img.referrerPolicy = 'no-referrer';
      img.draggable = false;
      img.dataset.src = item.animated ? item.url : item.thumbnail;
      img.dataset.fallback = item.animated ? item.thumbnail : item.url;
      if (item.animated) img.dataset.animated = '1';
      if (item.width && item.height){
        img.width = item.width; img.height = item.height;
      }
      img.addEventListener('error', () => {
        if (!img.getAttribute('src') || button.dataset.failed) return;
        if (retryImage(img, img.dataset.fallback)) return;
        button.dataset.failed = '1';
        button.onclick = null; button.disabled = true;
        const fallback = document.createElement('span');
        fallback.className = 'comment-media-fallback';
        fallback.textContent = item.type === 'sticker' ? '表情加载失败' : '图片加载失败';
        button.replaceChildren(fallback);
      });
      button.onclick = () => openPreview(item, button);
      button.append(img);
      box.append(button);
    }
    return box;
  }
  function row(comment){
    const article = document.createElement('article'); article.className = 'comment';
    article.dataset.commentId = comment.id;
    article.append(line('div', 'comment-author', comment.author || '抖音用户'));
    const media = readMedia(comment.media);
    const text = renderText(comment, media);
    if (text) article.append(text);
    const mediaBox = renderMedia(media);
    if (mediaBox) article.append(mediaBox);
    const parts = [];
    if (comment.created_at){
      const date = new Date(comment.created_at * 1000);
      if (!Number.isNaN(date.getTime())) parts.push(date.toLocaleDateString());
    }
    if (comment.location) parts.push(comment.location);
    parts.push('赞 ' + (Number(comment.likes) || 0));
    article.append(line('div', 'comment-meta', parts.join(' · ')));
    if (comment.reply_count > 0){
      const replies = document.createElement('div'); replies.className = 'comment-replies'; replies.hidden = true;
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'comment-reply-toggle'; button.textContent = '查看回复（' + comment.reply_count + '）';
      button.setAttribute('aria-expanded', 'false');
      const note = line('p', 'comments-status', ''); note.setAttribute('role', 'status');
      const items = document.createElement('div'), next = document.createElement('button');
      next.type = 'button'; next.hidden = true;
      const state = {cursor:'0', busy:false, loaded:false, seen:new Set()};
      next.onclick = () => load(state, items, note, next, comment.id);
      button.onclick = () => {
        replies.hidden = !replies.hidden;
        button.setAttribute('aria-expanded', String(!replies.hidden));
        button.textContent = replies.hidden ? '查看回复（' + comment.reply_count + '）' : '收起回复';
        if (!replies.hidden && !state.loaded) load(state, items, note, next, comment.id);
      };
      replies.append(note, items, next); article.append(button, replies);
    }
    return article;
  }
  async function load(state, target, note, next, parent){
    if (state.busy || !current) return;
    if (accountScope() !== sessionScope) {
      reset(''); status.textContent = '账号已变化，请重新打开播放页'; return;
    }
    const id = current, stamp = generation, cursor = state.cursor, scope = sessionScope;
    const controller = new AbortController(); pending.add(controller);
    state.busy = true; next.disabled = true; note.textContent = '正在加载评论…';
    target.setAttribute('aria-busy', 'true');
    let timedOut = false;
    const timer = setTimeout(() => {timedOut = true; controller.abort();}, 45000);
    const isCurrent = () => {
      if (stamp !== generation || id !== current || String(playId || '') !== id) return false;
      if (accountScope() !== scope) {
        reset(''); status.textContent = '账号已变化，请重新打开播放页'; return false;
      }
      return true;
    };
    try {
      const query = new URLSearchParams({aweme_id:id, cursor, count:'20'});
      if (discoverFeed?.byId.has(id) || profileRow(id)) query.set('source', 'discover');
      if (parent) query.set('comment_id', parent);
      const response = await bridgeFetch(RESOLVER + (parent ? '/comments/replies?' : '/comments?') + query,
        {signal:controller.signal, cache:'no-store'});
      if (!isCurrent()) return;
      const data = await response.json();
      if (!isCurrent()) return;
      if (!response.ok || !data.ok){
        const failure = new Error('request'); failure.kind = data.err; throw failure;
      }
      if (!Array.isArray(data.comments) || typeof data.has_more !== 'boolean' ||
          !/^\d{1,19}$/.test(String(data.cursor)) ||
          (data.has_more && BigInt(data.cursor) <= BigInt(cursor))) throw new Error('pagination');
      // Validate the whole page before changing the DOM or committing the cursor.
      if (data.comments.some(c => !c || !/^\d{1,24}$/.test(String(c.id)) ||
          typeof c.text !== 'string' || typeof c.author !== 'string')) throw new Error('response');
      data.comments.forEach(comment => {
        if (!state.seen.has(comment.id)){
          state.seen.add(comment.id);
          const article = row(comment);
          target.append(article);
          observeMedia(article);
        }
      });
      state.cursor = String(data.cursor); state.loaded = true;
      note.textContent = !state.seen.size ? (data.has_more ? '本页暂无评论，可继续加载' : '暂无评论') :
        (data.has_more ? '' : '已显示全部可见评论');
      next.hidden = !data.has_more; next.textContent = parent ? '更多回复' : '加载更多评论';
    } catch (error){
      if (!isCurrent()) return;
      if (error.name === 'AbortError' && !timedOut) return;
      note.textContent = error.kind === 'cookie' ? '评论访问受限或登录失效，请检查账号后重试' :
        timedOut ? '评论加载超时，请重试' : '评论加载失败，请重试';
      next.hidden = false; next.textContent = parent ? '重试回复' : '重试评论';
    } finally {
      clearTimeout(timer); pending.delete(controller);
      if (isCurrent()) {state.busy = false; next.disabled = false; target.setAttribute('aria-busy', 'false');}
    }
  }
  document.addEventListener('keydown', event => {
    if (!preview || preview.hidden) return;
    if (event.key === 'Escape' || event.key === 'Esc'){
      event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
      if (!event.repeat) closePreview();
    }
  }, true);
  more.onclick = () => load(root, list, status, more, '');
  toggle.onclick = () => {
    const closing = !panel.hidden;
    if (!closing && quick) setPlayerMore(false);
    if (closing && (section.contains(document.activeElement) || document.activeElement === toggle)) focusPlayer();
    if (closing) closePreview(false);
    panel.hidden = closing;
    if (quick) section.hidden = closing;
    toggle.setAttribute('aria-expanded', String(!closing));
    if (closing) reset(current);
    else if (current && !root.loaded) load(root, list, status, more, '');
  };
  document.addEventListener('bridge:playchange', event => reset(event.detail.id));
  document.addEventListener('bridge:playclose', () => reset(''));
})();
