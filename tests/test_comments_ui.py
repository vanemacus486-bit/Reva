"""Synthetic Edge and isolated production Reva.exe/WebView2 comment interaction tests.

Run: venv/Scripts/python.exe test_comments_ui.py [--desktop]
Never starts/stops the live resolver, edits real profiles, or requests real media.
"""
import argparse
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import sync_playwright
from tests.test_frontend_optimizations import fixture_html, ORIGIN

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT/'_runs/comments'

# Synthetic 2x2, two-frame GIF (red -> blue, 100ms/frame); generated offline.
ANIMATED_GIF = base64.b64decode(
    'R0lGODlhAgACAIEAAP8AAAAA/wD/AP///yH/C05FVFNDQVBFMi4wAwEAAAAh+QQECgAAACwAAAAAAgACAAACBARBEAUAIfkEBAoAAAAsAAAAAAIAAgAAAgQMwzAFADs=')
STATIC_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lw5J0AAAAABJRU5ErkJggg==')
MEDIA_PREFIXES = ('https://p3-sign.douyinpic.com/media/', 'https://p26-im-emoticon-sign.byteimg.com/media/')


def exercise(page, media_requests=None):
    checks = []
    def check(name, condition):
        assert condition, name
        checks.append(name)
    media_requests = media_requests if media_requests is not None else []
    page.evaluate("""() => {
      ensurePreload=()=>{};clearPreload();_plog=()=>{};
      // Keep production openPlay/closePlay and events; media is an offline seam.
      playMedia=()=>{};
      window.commentRequests=[];window.commentQueue=[];
      const original=bridgeFetch;window.originalCommentBridgeFetch=original;
      bridgeFetch=(url, options)=> {
        if (!String(url).includes('/comments')) return original(url, options);
        const parsed=new URL(url);
        const record={path:parsed.pathname, id:parsed.searchParams.get('aweme_id'),
          cursor:parsed.searchParams.get('cursor'), parent:parsed.searchParams.get('comment_id'), signal:options.signal};
        commentRequests.push(record);
        // Intentionally ignore AbortSignal: late-response gates must work independently.
        return new Promise((resolve,reject)=>commentQueue.push({resolve,reject,record}));
      };
      window.answerComments=(data,status=200)=>commentQueue.shift().resolve({ok:status===200,json:async()=>data});
      window.sampleComment=(id,text='测试评论',replies=0,extra={})=>Object.assign({id,text,author:'合成作者',likes:3,created_at:1700000000,location:'测试',reply_count:replies},extra);
      window.commentMedia=(type='image',full='full.png',thumb='thumb.png',w=8,h=8)=>({type,url:'https://p3-sign.douyinpic.com/media/'+full,thumbnail:'https://p3-sign.douyinpic.com/media/'+thumb,width:w,height:h});
      window.emojiUrl='https://p26-im-emoticon-sign.byteimg.com/media/emoji.png';
      window.commentPage=(rows,cursor='20',has_more=false)=>({ok:true,comments:rows,cursor,has_more});
      openPlay('100000000');
    }""")
    check('opening_player_does_not_fetch_comments', page.evaluate('commentRequests.length===0'))
    page.keyboard.press('Control')
    page.locator('#commentsToggle').click()
    check('loading_and_single_request', page.evaluate("commentRequests.length===1 && document.querySelector('#commentsPanel [aria-busy]').getAttribute('aria-busy')==='true'"))
    page.evaluate("answerComments(commentPage([sampleComment('11','<img src=x onerror=alert(1)>\\n正文 & 安全',2)],'20',true))")
    page.wait_for_selector('[data-comment-id="11"]')
    check('safe_text_no_html_elements', page.locator('#commentsPanel .comment-text').first.inner_text().startswith('<img src=x'))
    check('no_injected_image_or_script', page.locator('#commentsPanel img,#commentsPanel script').count()==0)
    page.get_by_role('button', name='加载更多评论', exact=True).click()
    page.evaluate("answerComments(commentPage([sampleComment('11','重复'),sampleComment('12','第二页')],'40',true))")
    page.wait_for_selector('[data-comment-id="12"]')
    check('pagination_and_deduplication', page.locator('.comments-list > .comment').count()==2 and page.evaluate("commentRequests[1].cursor==='20'"))
    page.locator('.comment-reply-toggle').first.click()
    check('reply_request_is_bound_to_parent', page.evaluate("commentRequests.at(-1).parent==='11' && commentRequests.at(-1).path==='/comments/replies'"))
    page.evaluate("answerComments(commentPage([sampleComment('21','回复一')],'3',true))")
    page.wait_for_selector('[data-comment-id="21"]')
    page.get_by_role('button',name='更多回复',exact=True).click()
    page.evaluate("answerComments({ok:false,err:'net',msg:'private-response-must-not-render'})")
    page.get_by_role('button',name='重试回复',exact=True).wait_for()
    check('reply_error_retains_previous_rows', page.locator('[data-comment-id="21"]').count()==1 and 'private-response' not in page.locator('#commentsPanel').inner_text())
    page.get_by_role('button',name='重试回复',exact=True).click()
    check('reply_retry_preserves_cursor', page.evaluate("commentRequests.at(-1).cursor==='3'"))
    page.evaluate("answerComments(commentPage([sampleComment('22','回复二')],'4',false))")
    page.wait_for_selector('[data-comment-id="22"]')
    page.locator('.comment-reply-toggle').first.click()
    check('collapse_replies', page.locator('.comment-replies').first.is_hidden())
    page.locator('.comment-reply-toggle').first.click()
    check('reopen_replies_uses_loaded_page', page.evaluate('commentQueue.length===0'))
    page.get_by_role('button',name='加载更多评论',exact=True).click()
    page.evaluate("answerComments({ok:false,err:'cookie',msg:'private'})")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('auth_failure_visible_without_upstream_body', '登录失效' in page.locator('#commentsPanel').inner_text() and page.locator('[data-comment-id="12"]').count()==1)
    page.get_by_role('button',name='重试评论',exact=True).click()
    check('retry_preserves_root_cursor', page.evaluate("commentRequests.at(-1).cursor==='40'"))
    page.evaluate("answerComments(commentPage([sampleComment('13','第三页')],'60',false))")
    page.wait_for_selector('[data-comment-id="13"]')
    check('terminal_page_hides_more', page.get_by_role('button',name='加载更多评论',exact=True).count()==0)
    # Space belongs to playback, Enter activates a deliberately focused button.
    toggle = page.locator('#commentsToggle')
    toggle.focus(); page.keyboard.press('Space')
    check('space_does_not_toggle_comments', page.locator('#commentsPanel').is_visible() and page.evaluate('document.activeElement === playerViewport'))
    toggle.press('Enter')
    check('enter_collapses_comments_and_releases_focus', page.locator('#commentsPanel').is_hidden() and page.evaluate('document.activeElement === playerViewport'))
    page.keyboard.press('Space')
    check('space_does_not_reopen_comments', page.locator('#commentsPanel').is_hidden())
    toggle.press('Enter')
    page.evaluate("answerComments(commentPage([sampleComment('14','键盘打开')],'0',false))")
    page.wait_for_selector('[data-comment-id="14"]')
    check('enter_opens_and_loads_comments', page.locator('#commentsPanel').is_visible())
    page.locator('#commentsPanel').focus()
    before=page.evaluate('[playId,volLevel,playMode]')
    for key in ('j','l'):
        page.keyboard.press(key)
    check('comment_letters_do_not_change_video_volume_or_mode',page.evaluate('[playId,volLevel,playMode]')==before)
    page.keyboard.press('ArrowDown')
    check('comment_arrow_down_preserves_volume', page.evaluate('volLevel')==before[1])
    # Switch with pending root and reply requests, including returning to the same ID.
    page.evaluate("openPlay('100000001')")
    check('switch_clears_old_rows', page.locator('.comments-list > .comment').count()==0)
    page.evaluate("openPlay('100000002');openPlay('100000001')")
    check('switch_aborts_requests', page.evaluate('commentRequests.at(-3).signal.aborted && commentRequests.at(-2).signal.aborted'))
    page.evaluate("answerComments(commentPage([sampleComment('90','过期A')],'0',false));answerComments(commentPage([sampleComment('91','过期B')],'0',false));answerComments(commentPage([sampleComment('31','当前作品',1)],'20',true))")
    page.wait_for_selector('[data-comment-id="31"]')
    check('late_response_same_id_generation_guard', page.locator('[data-comment-id="90"],[data-comment-id="91"]').count()==0)
    page.locator('.comment-reply-toggle').click()
    page.evaluate("openPlay('100000003');answerComments(commentPage([sampleComment('92','旧回复')],'0',false));answerComments(commentPage([],'20',true))")
    page.get_by_role('button',name='加载更多评论',exact=True).wait_for()
    check('late_reply_ignored_and_empty_intermediate_allowed', page.locator('[data-comment-id="92"]').count()==0)
    page.get_by_role('button',name='加载更多评论',exact=True).click()
    page.evaluate("answerComments(commentPage([],'20',true))")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('stalled_cursor_is_retryable_error', '加载失败' in page.locator('#commentsPanel').inner_text())
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("closePlay();answerComments(commentPage([sampleComment('93','关闭后晚到')],'0',false))")
    page.wait_for_timeout(50)
    check('close_aborts_and_ignores_response', page.evaluate("commentRequests.at(-1).signal.aborted && !document.querySelector('[data-comment-id=\"93\"]')"))
    page.evaluate("openPlay('100000000')")
    page.keyboard.press('Control')
    page.locator('#commentsToggle').click()
    page.evaluate("answerComments(commentPage([],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('暂无评论')")
    check('empty_terminal_page', '暂无评论' in page.locator('#commentsPanel').inner_text())
    page.locator('#commentsToggle').click(); page.locator('#commentsToggle').click()
    page.evaluate("commentQueue.shift().reject(new Error('synthetic network failure'))")
    page.get_by_role('button',name='重试评论',exact=True).wait_for()
    check('transport_rejection_is_retryable', page.get_by_role('button',name='重试评论',exact=True).is_enabled())
    # Trigger the production timeout callback directly; no 45-second sleep.
    page.evaluate("""() => {
      window.commentOriginalTimer=window.setTimeout;window.commentTimeout=null;
      window.setTimeout=(fn,ms,...args)=>ms===45000?(window.commentTimeout=fn,-1):commentOriginalTimer(fn,ms,...args);
    }""")
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("""() => {
      commentTimeout();window.setTimeout=commentOriginalTimer;
      commentQueue.shift().reject(new DOMException('synthetic timeout','AbortError'));
    }""")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('超时')")
    check('timeout_aborts_and_offers_retry', page.evaluate("commentRequests.at(-1).signal.aborted") and page.get_by_role('button',name='重试评论',exact=True).is_enabled())
    page.get_by_role('button',name='重试评论',exact=True).click()
    page.evaluate("answerComments(commentPage([sampleComment('41','合成评论用于原生展示',1)],'20',false))")
    page.wait_for_selector('[data-comment-id="41"]')
    if not page.evaluate('!!window.chrome?.webview'):
        page.set_viewport_size({'width':390,'height':844})
        page.locator('#plcomments').scroll_into_view_if_needed()
        check('narrow_panel_has_no_horizontal_overflow', page.evaluate("document.querySelector('#plcomments').scrollWidth<=document.querySelector('#plcomments').clientWidth+1"))
        page.set_viewport_size({'width':1440,'height':900})
    page.locator('#plcomments').scroll_into_view_if_needed()
    # Rebuilding focused rows restores a surviving comment control.
    page.locator('.comment-reply-toggle').focus()
    page.evaluate("openPlay('100000001')")
    check('switch_releases_removed_comment',page.evaluate('document.activeElement === playerViewport'))
    page.evaluate("answerComments(commentPage([sampleComment('61','焦点检查')],'0',false))")
    page.wait_for_selector('[data-comment-id="61"]')
    # Changing the page account invalidates rows and in-flight responses.
    page.evaluate("window.commentSavedAccount=window.BRIDGE_ACCOUNT;window.BRIDGE_ACCOUNT={managed:true,id:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',port:9021};openPlay('100000002');BRIDGE_ACCOUNT.id='bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';answerComments(commentPage([sampleComment('62','旧账号评论',0,{media:[commentMedia('image','full.png','thumb.png',8,8)]})],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('账号已变化')")
    check('account_change_discards_response_and_clears_rows',page.locator('.comments-list > .comment').count()==0 and page.locator('#commentsPanel .comment-media').count()==0)
    count=page.evaluate('commentRequests.length')
    page.locator('#commentsToggle').click();page.locator('#commentsToggle').click()
    check('account_change_blocks_requests_until_reopen',page.evaluate('commentRequests.length')==count)
    page.evaluate("window.BRIDGE_ACCOUNT=commentSavedAccount;openPlay('100000003');answerComments(commentPage([sampleComment('63','重新打开')],'0',false))")
    page.wait_for_selector('[data-comment-id="63"]')
    check('reopen_after_account_change_restores_loading',True)
    # --- Media comments: text segments, emoji, images, animated GIF, sticker, replies, preview ---
    page.evaluate("openPlay('100000010')")
    page.evaluate("""() => {
      answerComments(commentPage([
        sampleComment('71','图文 😂 [捂脸] 结束',0,{
          segments:[{type:'text',text:'图文 😂 '},{type:'emoji',text:'[捂脸]',url:emojiUrl},{type:'text',text:' 结束'}],
          media:[commentMedia('image','full.png','thumb.png',8,8), commentMedia('animated','anim.gif','anim.gif',2,2)]
        }),
        sampleComment('72','',0,{segments:[],media:[commentMedia('sticker','sticker.png','sticker.png',120,160)]}),
        sampleComment('73','有回复',1)
      ],'20',false))
    }""")
    page.wait_for_selector('[data-comment-id="71"] .comment-emoji')
    page.wait_for_function("document.querySelectorAll('#commentsPanel .comment-media-open img').length===3 && Array.from(document.querySelectorAll('#commentsPanel .comment-media-open img')).every(i=>i.complete && i.naturalWidth>0)")
    check('inline_emoji_and_system_emoji_render', page.evaluate("document.querySelector('[data-comment-id=\"71\"] .comment-emoji').alt==='[捂脸]' && document.querySelector('[data-comment-id=\"71\"] .comment-emoji').src===emojiUrl && document.querySelector('[data-comment-id=\"71\"] .comment-text').textContent.includes('😂')"))
    check('comment_media_attributes_safe', page.evaluate("Array.from(document.querySelectorAll('#commentsPanel .comment-media img')).every(i=>i.loading==='lazy' && i.decoding==='async' && i.referrerPolicy==='no-referrer')"))
    check('comment_media_uses_direct_cdn_without_local_token', bool(media_requests) and all(not r.get('token') for r in media_requests))
    check('media_only_comment_has_no_placeholder', page.evaluate("!document.querySelector('[data-comment-id=\"72\"]').textContent.includes('非文字评论')"))
    check('sticker_size_is_bounded', page.evaluate("document.querySelector('[data-comment-id=\"72\"] .comment-media-sticker').getBoundingClientRect().width<=141"))
    check('comment_media_does_not_overflow_panel', page.evaluate("document.querySelector('#commentsPanel').scrollWidth<=document.querySelector('#commentsPanel').clientWidth+1"))
    page.locator('#commentsPanel img[data-animated="1"]').scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('#commentsPanel img[data-animated=\"1\"]').naturalWidth>0")
    animated_shot = page.locator('#commentsPanel img[data-animated="1"]').first
    frames = set()
    for _ in range(8):
        frames.add(hashlib.md5(animated_shot.screenshot()).hexdigest())
        page.wait_for_timeout(60)
    check('animated_comment_media_changes_frames', len(frames) >= 2)
    # Lightweight preview inside the player/fullscreen subtree; Escape closes only the preview.
    first_media = page.locator('[data-comment-id="71"] .comment-media-open').first
    first_media.scroll_into_view_if_needed()
    scroll_before = page.evaluate("document.querySelector('#plcomments').scrollTop")
    first_media.click()
    check('comment_preview_opens_in_play_subtree', page.locator('#commentsPreview').is_visible() and page.evaluate("!!document.querySelector('#commentsPreview').closest('#play')"))
    check('comment_preview_covers_viewport', page.evaluate("(() => {const r=document.querySelector('#commentsPreview').getBoundingClientRect(); return r.left<=0.5&&r.top<=0.5&&r.width>=innerWidth-1&&r.height>=innerHeight-1})()"))
    check('comment_preview_uses_full_url', page.evaluate("document.querySelector('#commentsPreview img').src.endsWith('/media/full.png')"))
    check('comment_preview_focuses_close', page.evaluate("document.activeElement.classList.contains('comment-preview-close')"))
    play_before_preview = page.evaluate('[playId,playBox.classList.contains("on")]')
    page.keyboard.press('Escape')
    check('comment_preview_escape_closes_only_preview', page.locator('#commentsPreview').is_hidden() and page.evaluate('[playId,playBox.classList.contains("on")]')==play_before_preview)
    check('comment_preview_returns_to_panel_without_rearming_image', page.evaluate("document.activeElement.id==='commentsPanel'") and page.evaluate("document.querySelector('#plcomments').scrollTop")==scroll_before)
    first_media.click()
    page.locator('#commentsPreview').click(position={'x':5,'y':5})
    check('comment_preview_backdrop_closes', page.locator('#commentsPreview').is_hidden())
    # Media inside second-level replies uses the same normalizer/renderer.
    page.locator('[data-comment-id="73"] .comment-reply-toggle').click()
    page.evaluate("answerComments(commentPage([sampleComment('74','回复图',0,{media:[commentMedia('image','reply.png','reply-thumb.png',4,4)]})],'0',false))")
    page.wait_for_selector('[data-comment-id="74"] .comment-media-open img')
    page.locator('[data-comment-id="74"] .comment-media-open').scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('[data-comment-id=\"74\"] .comment-media-open img').complete && document.querySelector('[data-comment-id=\"74\"] .comment-media-open img').naturalWidth>0")
    check('reply_media_renders', page.locator('[data-comment-id="74"] .comment-media-open img').count()==1)
    # Failed media degrades locally; other comments continue to render.
    page.evaluate("openPlay('100000011')")
    page.evaluate("answerComments(commentPage([sampleComment('81','',0,{segments:[],media:[commentMedia('image','missing.jpg','missing.jpg',8,8)]}),sampleComment('82','其他评论')],'0',false))")
    page.wait_for_selector('[data-comment-id="81"] .comment-media-fallback')
    check('failed_comment_media_degrades_without_hiding_others', page.evaluate("document.querySelector('[data-comment-id=\"81\"] .comment-media-fallback').textContent==='图片加载失败' && document.querySelector('[data-comment-id=\"82\"]')!==null"))
    check('failed_comment_media_does_not_retry_or_leak', page.evaluate("document.querySelector('[data-comment-id=\"81\"] .comment-media-open').disabled && document.querySelectorAll('[data-comment-id=\"81\"] img').length===0"))
    page.evaluate("openPlay('100000012')")
    page.evaluate("""answerComments(commentPage([sampleComment('85', '[捂脸]', 0, {
      segments:[{type:'emoji', text:'[捂脸]', url:emojiUrl.replace('emoji.png','missing.jpg'), fallback:emojiUrl}],
      media:[commentMedia('image','full.png','missing.jpg',8,8),
        commentMedia('image','missing.jpg','thumb.png',8,8),
        commentMedia('sticker','missing.jpg','sticker.png',8,8)]
    })],'0',false))""")
    row = page.locator('[data-comment-id="85"]')
    row.locator('.comment-media-open').last.scroll_into_view_if_needed()
    page.wait_for_function("""() => {
      const images = [...document.querySelectorAll('[data-comment-id="85"] img')];
      return images.length === 4 && images.every(img => img.complete && img.naturalWidth > 0);
    }""")
    check('inline_emoji_uses_the_backup_image', row.locator('.comment-emoji').get_attribute('src').endswith('/emoji.png'))
    check('missing_thumbnail_uses_the_full_image', row.locator('.comment-media-open img').first.get_attribute('src').endswith('/full.png'))
    row.locator('.comment-media-open').nth(1).click()
    page.wait_for_function("document.querySelector('#commentsPreview img').naturalWidth > 0 && document.querySelector('#commentsPreview img').src.endsWith('/thumb.png')")
    check('missing_full_image_previews_the_thumbnail', page.locator('#commentsPreview img').is_visible())
    page.keyboard.press('Escape')
    check('sticker_falls_back_to_its_static_image', row.locator('.comment-media-sticker img').get_attribute('src').endswith('/sticker.png'))
    # Collapse releases media nodes and any open preview.
    page.evaluate("openPlay('100000012')")
    page.evaluate("answerComments(commentPage([sampleComment('83','动图',0,{media:[commentMedia('animated','anim.gif','anim.gif',2,2)]})],'0',false))")
    page.wait_for_selector('[data-comment-id="83"] .comment-media-open img')
    page.locator('[data-comment-id="83"] .comment-media-open').click()
    page.evaluate("document.getElementById('commentsToggle').click()")
    check('collapse_releases_media_and_preview', page.locator('#commentsPanel .comment-media').count()==0 and page.locator('#commentsPreview').is_hidden())
    page.locator('#commentsToggle').click()
    page.evaluate("answerComments(commentPage([],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('暂无评论')")
    # Switching works while a preview is open closes the preview and drops old media.
    page.evaluate("openPlay('100000013')")
    page.evaluate("answerComments(commentPage([sampleComment('84','图',0,{media:[commentMedia('image','full.png','thumb.png',8,8)]})],'0',false))")
    page.wait_for_selector('[data-comment-id="84"] .comment-media-open img')
    page.locator('[data-comment-id="84"] .comment-media-open').click()
    page.evaluate("openPlay('100000014')")
    page.evaluate("answerComments(commentPage([],'0',false))")
    page.wait_for_function("document.querySelector('#commentsPanel').textContent.includes('暂无评论')")
    check('switch_work_closes_preview_and_releases_media', page.locator('#commentsPreview').is_hidden() and page.locator('#commentsPanel .comment-media').count()==0 and page.evaluate("playId")=='100000014')
    # Measure the painted image, since object-fit can hide gaps inside the img box.
    for index, (width, height, available) in enumerate([
        (1080, 2400, 220), (960, 540, 220), (48, 32, 220), (1080, 2400, 96),
    ]):
        page.evaluate("""([id,w,h]) => {
          openPlay(String(100000020+id));
          const file = `size-${w}x${h}.svg`;
          answerComments(commentPage([sampleComment('85','',0,{media:[commentMedia('image',file,file,w,h)]})]));
        }""", [index, width, height])
        button = page.locator('[data-comment-id="85"] .comment-media-open')
        button.evaluate('(b,w) => b.closest(".comment").style.width = w+"px"', available)
        button.scroll_into_view_if_needed()
        page.wait_for_function("document.querySelector('[data-comment-id=\"85\"] img')?.naturalWidth > 0")
        sizes = button.evaluate("""b => {
          const img = b.querySelector('img');
          const rect = img.getBoundingClientRect();
          const scale = Math.min(rect.width/img.naturalWidth,rect.height/img.naturalHeight);
          return [b.offsetWidth,b.offsetHeight,img.naturalWidth*scale,img.naturalHeight*scale];
        }""")
        scale = min(1, available/width, 260/height)
        expected = [width*scale, height*scale]*2
        assert all(abs(a-b)<1.5 for a,b in zip(sizes,expected)), (sizes,expected)
        button.click()
        page.wait_for_function("document.querySelector('#commentsPreview img')?.naturalWidth === " + str(width))
        page.locator('.comment-preview-close').click()
        check(f'comment_image_{width}x{height}_in_{available}', page.evaluate("document.activeElement.id==='commentsPanel' && document.querySelector('#commentsPreview').hidden"))
    # Lazy loading: far offscreen media is not requested until scrolled into view;
    # leaving the viewport releases an animated image's src.
    page.evaluate("openPlay('100000015')")
    page.evaluate("""() => {
      const rows=[];
      for(let i=0;i<12;i++) rows.push(sampleComment(String(90+i),'懒加载 '+i,0,{media:[commentMedia(i===0?'animated':'image','lazy'+i+(i===0?'.gif':'.png'),'lazy'+i+(i===0?'.gif':'.png'),8,8)]}));
      answerComments(commentPage(rows,'0',false));
    }""")
    page.wait_for_selector('[data-comment-id="101"] .comment-media-open img')
    page.wait_for_function("document.querySelector('[data-comment-id=\"90\"] img[data-animated=\"1\"]').naturalWidth>0")
    check('offscreen_comment_media_is_lazy', page.evaluate("!document.querySelector('[data-comment-id=\"101\"] .comment-media-open img').getAttribute('src')"))
    page.locator('[data-comment-id="101"] .comment-media-open img').scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('[data-comment-id=\"101\"] .comment-media-open img').getAttribute('src') && document.querySelector('[data-comment-id=\"101\"] .comment-media-open img').src.includes('lazy11.png')")
    page.wait_for_function("!document.querySelector('[data-comment-id=\"90\"] img[data-animated=\"1\"]').getAttribute('src')")
    check('animated_media_releases_when_scrolled_away', True)
    page.locator('[data-comment-id="101"] .comment-media-open').focus()
    before_media_keys = page.evaluate('[playId,volLevel,playMode,playbackRate]')
    for key in ('a','d','s'):
        page.keyboard.press(key)
    check('media_comment_keys_do_not_change_player_state', page.evaluate('[playId,volLevel,playMode,playbackRate]')==before_media_keys)
    # Exercise the actual capability wrapper and CORS transport, without replacing
    # bridgeFetch. All nonfixture traffic remains blocked by the context route.
    requests=[]
    def transport(route):
        cors={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'X-Bridge-Token','Access-Control-Allow-Methods':'GET, OPTIONS'}
        if route.request.method=='OPTIONS':
            return route.fulfill(status=204,headers=cors,body='')
        requests.append({'url':route.request.url,'token':route.request.headers.get('x-bridge-token')})
        return route.fulfill(status=200,headers=cors,content_type='application/json',body=json.dumps({
            'ok':True,'comments':[{'id':'51','author':'合成接口作者','text':'合成评论用于原生展示',
                                  'likes':2,'reply_count':0,'created_at':0,'location':''}],
            'cursor':'0','has_more':False}))
    page.route('**/comments?*',transport)
    page.evaluate("bridgeFetch=originalCommentBridgeFetch;openPlay('100000002')")
    page.wait_for_selector('[data-comment-id="51"]')
    check('production_fetch_sends_capability_and_current_id', len(requests)==1 and requests[0]['token']=='synthetic-offline' and 'aweme_id=100000002' in requests[0]['url'])
    page.locator('#plcomments').scroll_into_view_if_needed()
    page.locator('#commentsToggle').focus()
    arrow_before=page.evaluate('[playId,volLevel]')
    page.keyboard.press('ArrowRight')
    check('comment_arrow_right_retains_video',page.evaluate('playId')==arrow_before[0])
    page.keyboard.press('ArrowLeft')
    check('comment_arrow_left_retains_video',page.evaluate('playId')==arrow_before[0])
    page.locator('#plspeed').focus()
    page.evaluate('setVolume(.5);setPlaybackRate(1)')
    page.keyboard.press('ArrowUp')
    check('speed_focus_arrow_up_changes_only_speed',page.evaluate('volLevel===.5 && playbackRate===.75'))
    return checks


def run(desktop=False):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    report={'mode':'native-webview2' if desktop else 'edge', 'synthetic_only':True, 'checks':[], 'pageerrors':[]}
    process=None; smoke_server=None; smoke_thread=None
    with tempfile.TemporaryDirectory(prefix='Bridge-comments-', dir=ROOT/'_runs') as directory, sync_playwright() as pw:
        home=Path(directory)
        try:
            html=fixture_html(4)
            if desktop:
                # The release smoke host hardcodes 9021. Reuse a valid listener
                # read-only, otherwise bind an in-process ping-only fixture. Never
                # terminate, replace or start a production resolver for this test.
                http=build_opener(ProxyHandler({}))
                try:
                    with http.open('http://127.0.0.1:9021/ping',timeout=1) as response:
                        ping=json.load(response)
                    assert ping.get('ok') and ping.get('pid')
                    report['smoke_ping']='existing-read-only'
                except OSError:
                    class SmokePing(BaseHTTPRequestHandler):
                        server_version='BridgePlay/1.0'
                        def log_message(self,*args): pass
                        def do_GET(self):
                            payload=json.dumps({'ok':True,'pid':os.getpid()}).encode()
                            self.send_response(200 if self.path.split('?')[0]=='/ping' else 404)
                            self.send_header('Access-Control-Allow-Origin','*')
                            self.send_header('Content-Type','application/json')
                            self.send_header('Content-Length',str(len(payload)))
                            self.end_headers();self.wfile.write(payload)
                    class ExclusiveSmokeServer(ThreadingHTTPServer):
                        allow_reuse_address=False
                        def server_bind(self):
                            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                                self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
                            super().server_bind()
                    smoke_server=ExclusiveSmokeServer(('127.0.0.1',9021),SmokePing)
                    smoke_thread=threading.Thread(target=smoke_server.serve_forever,daemon=True);smoke_thread.start()
                    report['smoke_ping']='temporary-ping-only'
                for folder in ['desktop/runtime','venv/Scripts','douyin_data','assets','reva','temp']:
                    (home/folder).mkdir(parents=True)
                # Use the actual release executable, with external synthetic resources.
                for src,dest in [(ROOT/'Reva.exe','Reva.exe'), (ROOT/'Reva.exe.config','Reva.exe.config'),
                                 (ROOT/'reva/__init__.py','reva/__init__.py'),
                                 (ROOT/'reva/private.py','reva/private.py'), (ROOT/'reva/paths.py','reva/paths.py'),
                                 (ROOT/'play_resolve.py','play_resolve.py'), (ROOT/'reva/local_http.py','reva/local_http.py'),
                                 (ROOT/'reva/downloads.py','reva/downloads.py'), (ROOT/'reva/security.py','reva/security.py'),
                                 (ROOT/'reva/sync_cache.py','reva/sync_cache.py'),
                                 (ROOT/'reva/ledger.py','reva/ledger.py'), (ROOT/'venv/pyvenv.cfg','venv/pyvenv.cfg'),
                                 (ROOT/'venv/Scripts/pythonw.exe','venv/Scripts/pythonw.exe'), (ROOT/'assets/Reva.ico','assets/Reva.ico')]:
                    shutil.copy2(src, home/dest)
                for dll in (ROOT/'desktop/runtime').glob('*.dll'): shutil.copy2(dll,home/'desktop/runtime'/dll.name)
                (home/'douyin_data/Bridge.html').write_text(html,encoding='utf-8')
                with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
                env=os.environ.copy(); env['TEMP']=env['TMP']=str(home/'temp')
                process=subprocess.Popen([str(home/'Reva.exe'),'--smoke-test','--smoke-hold','--debug-port='+str(port)],cwd=home,env=env)
                http=build_opener(ProxyHandler({})); deadline=time.monotonic()+45
                while True:
                    try:
                        with http.open(f'http://127.0.0.1:{port}/json/version', timeout=1): break
                    except Exception:
                        if process.poll() is not None or time.monotonic()>deadline:
                            startup_report=home/'desktop/smoke-result.json'
                            detail=startup_report.read_text(encoding='utf-8-sig') if startup_report.exists() else 'no smoke report'
                            raise RuntimeError('isolated WebView2 did not start: '+str(process.poll())+' '+detail)
                        time.sleep(.2)
                browser=pw.chromium.connect_over_cdp(f'http://127.0.0.1:{port}')
                context=browser.contexts[0]; page=context.pages[0]
                smoke=home/'desktop/smoke-result.json'; deadline=time.monotonic()+30
                while not smoke.exists():
                    if time.monotonic()>deadline: raise RuntimeError('isolated smoke result missing')
                    page.wait_for_timeout(100)
                result=json.loads(smoke.read_text(encoding='utf-8-sig'))
                assert result['ok'], 'isolated host startup failed'
                report['isolated_host_startup_ok']=True
                origin=page.url
            else:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                context=browser.new_context(viewport={'width':1440,'height':900}); page=context.new_page(); origin=ORIGIN
            media_requests=[]
            def fixture_route(route):
                url=route.request.url
                if url==origin:
                    return route.fulfill(status=200,content_type='text/html; charset=utf-8',body=html)
                if url.startswith(MEDIA_PREFIXES):
                    media_requests.append({'url':url,'token':route.request.headers.get('x-bridge-token')})
                    path=urlsplit(url).path
                    if path.startswith('/media/size-'):
                        w,h = path[len('/media/size-'):-4].split('x')
                        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"><rect width="100%" height="100%"/></svg>'
                        return route.fulfill(content_type='image/svg+xml',body=svg)
                    if path.endswith('/missing.jpg'):
                        return route.fulfill(status=404,content_type='text/plain',body='')
                    if path.endswith('.gif'):
                        return route.fulfill(status=200,content_type='image/gif',body=ANIMATED_GIF)
                    return route.fulfill(status=200,content_type='image/png',body=STATIC_PNG)
                return route.abort()
            context.route('**/*',fixture_route)
            page.on('pageerror',lambda error: report['pageerrors'].append(str(error)))
            page.goto(origin,wait_until='load'); page.wait_for_selector('#grid .card')
            report['checks']=exercise(page,media_requests)
            report['media_requests']=len(media_requests)
            assert not report['pageerrors'], report['pageerrors']
            page.screenshot(path=str(OUTPUT/('native.png' if desktop else 'edge.png')))
            report['ok']=True
        except Exception as error:
            report['ok']=False; report['error']=str(error)
            raise
        finally:
            if process:
                # Send WM_CLOSE only to windows belonging to this isolated process.
                callback=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
                def close(hwnd, extra):
                    pid=ctypes.c_ulong(); ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd),ctypes.byref(pid))
                    if pid.value==process.pid: ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd),0x0010,0,0)
                    return True
                ctypes.windll.user32.EnumWindows(callback(close),0)
                try: process.wait(timeout=15)
                except subprocess.TimeoutExpired: process.terminate(); process.wait(timeout=10)
            else:
                try: browser.close()
                except UnboundLocalError: pass
            if smoke_server:
                smoke_server.shutdown();smoke_server.server_close();smoke_thread.join(5)
            startup=home/'desktop/smoke-result.json'
            if startup.exists():
                report['host_smoke']=json.loads(startup.read_text(encoding='utf-8-sig'))
            (OUTPUT/('native.json' if desktop else 'edge.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'ok':report['ok'],'mode':report['mode'],'checks':len(report['checks']),'pageerrors':report['pageerrors']},ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--desktop',action='store_true')
    run(parser.parse_args().desktop)
