"""Isolated browser and sync worker. No destructive Douyin requests are issued."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import sys
import time

from reva.paths import DATA, PROFILE, ROOT, ACCOUNT
from reva.accounts import (LIBRARY_KINDS, SCAN_MODES, SYNC_MODES, atomic_json,
                           managed_build_command, new_sync_mode, read_json, resumable_sync_run)
import reva.progress as prog
import net_gate
from urllib.parse import urlsplit

SELF_URL = 'https://www.douyin.com/aweme/v1/web/user/profile/self/?device_platform=webapp&aid=6383'
SELF_HEADERS = {'Referer': 'https://www.douyin.com/', 'Accept': 'application/json'}
# New/low-trust accounts are routed by Douyin to its official backup origin
# for web APIs. Both hosts are HTTPS-only and still require the exact path.
TRUSTED_DOUYIN_HOSTS = frozenset({'www.douyin.com', 'www-hj.douyin.com'})


def trusted_url(url, path):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'https' and parsed.hostname in TRUSTED_DOUYIN_HOSTS
                and parsed.port in (None, 443) and not parsed.username and not parsed.password
                and parsed.path == path)
    except (TypeError, ValueError):
        return False


def strict_identity(payload):
    if not isinstance(payload, dict) or type(payload.get('status_code')) is not int or payload['status_code'] != 0:
        return None
    user = payload.get('user', payload.get('user_info'))
    if not isinstance(user, dict):
        return None
    for key in ('uid', 'sec_uid'):
        value = user.get(key)
        if type(value) not in (str, int) or not str(value).strip() or str(value).strip() == '0':
            return None
    return {key: str(user.get(key) or '') for key in ('uid', 'sec_uid', 'nickname')}

from playwright._impl._errors import TargetClosedError
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError


class SessionExpired(RuntimeError):
    pass


class LoginTimeout(SessionExpired):
    def __init__(self, message, cause):
        self.code = cause.code if cause else 'login_timeout'
        super().__init__(f'{message}。{cause}' if cause else message)


class Incomplete(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


SECURITY_GUIDE = '请在抖音官方窗口手动完成安全验证，再继续扫码或确认登录'
SECURITY_MARKERS = ('安全验证', '请完成验证', '滑块验证', '验证码验证', '拖动滑块')


class IdentityError(RuntimeError):
    def __init__(self, code, message, status=None):
        self.code = code
        if type(status) is int and -999999 <= status <= 999999:
            message += f'（状态码 {status}）'
        super().__init__(message)


def security_visible(page):
    return any(page.get_by_text(text, exact=False).first.is_visible() for text in SECURITY_MARKERS)


def identity(session, timeout=20000):
    """Require a successful authenticated self-profile response, never cookie presence alone."""
    try:
        response = session.page.request.get(SELF_URL, headers=dict(SELF_HEADERS), timeout=timeout, max_redirects=0)
    except TargetClosedError:
        raise
    except (PlaywrightError, OSError) as e:
        raise IdentityError('network_error', '官方账号验证网络失败，请检查网络后重试') from e
    if not trusted_url(response.url, '/aweme/v1/web/user/profile/self/'):
        raise IdentityError('identity_error', '官方身份响应来源异常，请重试')
    if response.status != 200:
        if response.status in (403, 429):
            raise IdentityError('network_error', '官方账号验证访问受限，请稍后重试', response.status)
        raise IdentityError('network_error', '官方账号验证网络失败，请重试', response.status)
    try:
        payload = response.json()
    except TargetClosedError:
        raise
    except Exception as e:
        raise IdentityError('identity_error', '官方验证返回非 JSON，可能是网络或访问限制，请重试') from e
    status = payload.get('status_code') if isinstance(payload, dict) else None
    if type(status) is not int or status != 0:
        if isinstance(payload, dict) and any(
                isinstance(payload.get(key), str) and any(text in payload[key] for text in SECURITY_MARKERS)
                for key in ('status_msg', 'message', 'description')):
            raise IdentityError('security_check', SECURITY_GUIDE, status)
        raise IdentityError('identity_error', '官方身份响应异常，暂时无法确认登录状态，请重试', status)
    user = strict_identity(payload)
    if user is not None:
        return user
    if ('user' in payload or 'user_info' in payload) and payload.get('user', payload.get('user_info')) is None:
        raise SessionExpired('登录尚未完成或会话已过期，请重新扫码')
    raise IdentityError('identity_error', '官方身份响应格式异常，暂时无法确认登录状态，请重试')


def probe_error(exc):
    if isinstance(exc, IdentityError):
        return exc
    if isinstance(exc, (PlaywrightError, OSError)):
        return IdentityError('network_error', '官方账号验证网络失败，请检查网络后重试')
    return IdentityError('identity_error', '官方身份响应异常，请重试')


def profile_identity(session, progress):
    opened = False
    for delay in (0, 1, 2):
        if delay:
            session.page.wait_for_timeout(delay * 1000)
        try:
            if not opened:
                session.page.goto('https://www.douyin.com/', wait_until='domcontentloaded', timeout=15000)
                opened = True
            if security_visible(session.page):
                raise IdentityError('security_check', SECURITY_GUIDE)
            return identity(session)
        except (TargetClosedError, Cancelled, SessionExpired):
            raise
        except (RuntimeError, ValueError, PlaywrightError, OSError) as exc:
            error = probe_error(exc)
            if error.code == 'security_check' or delay == 2:
                raise error from None
            progress('precheck', f'{error}，{delay + 1} 秒后重试')


def check_owner(account, user):
    if account and account.get('identity') and (
            account['identity'] != user['uid'] or
            (account.get('sec_uid') and account['sec_uid'] != user['sec_uid'])):
        raise IdentityError('identity_mismatch', '登录身份与所选账号不符，原有库已保留，请使用原账号重试')


def login(result, seconds=240, *, load_seconds=60, force_qr=False):
    from douyin_session import DouyinSession
    from reva.accounts import Registry
    state = None
    def progress(value, message):
        nonlocal state
        value = {'state': value, 'message': message}
        if state != value:
            atomic_json(DATA / 'login-progress.json', value)
            state = value

    try:
        account = Registry().account(ACCOUNT)
        bound = bool(account and account.get('identity'))
        if bound or ACCOUNT == 'legacy':
            reason = '原有登录态无法确认身份'
            if not force_qr and PROFILE.is_dir():
                progress('precheck', '正在核验原有账号登录状态')
                try:
                    with DouyinSession(headless=True, profile=PROFILE) as session:
                        user = profile_identity(session, progress)
                except (TargetClosedError, Cancelled):
                    raise
                except SessionExpired:
                    reason = '原有会话已过期'
                except (RuntimeError, PlaywrightError, OSError) as exc:
                    reason = str(probe_error(exc))
                else:
                    check_owner(account, user)
                    if ACCOUNT == 'legacy':
                        user['legacy_profile_verified'] = True
                    atomic_json(result, user)
                    progress('success', '官方身份验证成功')
                    return
            if not bound:
                raise SessionExpired(reason + '。旧库已保留，请使用「添加账号」扫码建立隔离库')
        stage = DATA.parent / '.login-profile'
        import shutil
        if stage.exists():
            shutil.rmtree(stage)
        progress('opening', '正在打开官方登录窗口')
        with DouyinSession(headless=False, profile=stage) as session:
            page = session.page
            load_deadline = time.monotonic() + load_seconds
            try:
                page.goto('https://www.douyin.com/', wait_until='domcontentloaded',
                          timeout=max(1, min(45000, int(load_seconds * 1000))))
            except TargetClosedError:
                raise
            except (PlaywrightError, OSError) as exc:
                raise IdentityError('network_error', '官方登录页面加载失败，请检查网络后重试') from exc
            panel = page.locator('#login-panel-new')
            image = page.locator('#login-panel-new #douyin_login_comp_scan_code_qrcode img').first
            seen_panel, clicked = False, False
            hidden_since = scan_deadline = None
            next_probe = earliest_probe = 0
            last_error = None
            confirm_seconds = 60
            hard_deadline = load_deadline + seconds + confirm_seconds
            while True:
                if page.is_closed():
                    raise Cancelled('扫码窗口已关闭，已取消登录，可重试')
                now = time.monotonic()
                visible = panel.is_visible()
                if visible:
                    hidden_since = None
                    if not seen_panel:
                        progress('panel_ready', '官方登录面板已打开')
                        progress('qr_loading', '正在加载官方二维码')
                    seen_panel = True
                elif seen_panel and hidden_since is None:
                    hidden_since = now
                    next_probe = now
                    progress('confirming_identity', '扫码面板已收起，正在等待官方身份确认')

                # The UI can disappear before authenticated requests become available.
                # Cookies are only a hint: always probe periodically without that hint.
                deadline = (hidden_since + confirm_seconds if hidden_since is not None else
                            scan_deadline if scan_deadline is not None else load_deadline)
                deadline = min(deadline, hard_deadline)
                challenge = security_visible(page)
                hinted = not challenge and session.is_logged_in()
                now = time.monotonic()
                remaining = deadline - now
                if (not challenge and remaining > 0 and now >= earliest_probe and
                        (now >= next_probe or hinted or hidden_since is not None)):
                    try:
                        user = identity(session, timeout=max(1, min(20000, int(remaining * 1000))))
                    except SessionExpired:
                        last_error = None
                    except (TargetClosedError, Cancelled):
                        raise
                    except (RuntimeError, ValueError, PlaywrightError, OSError) as exc:
                        last_error = probe_error(exc)
                    else:
                        check_owner(account, user)
                        user['staged_profile'] = True
                        atomic_json(result, user)
                        progress('success', '官方身份验证成功')
                        return
                    now = time.monotonic()
                    earliest_probe = now + (5 if last_error else 1)
                    next_probe = now + 5
                # A page challenge can clear between identity probes.
                if challenge or (last_error and last_error.code == 'security_check'):
                    error = IdentityError('security_check', SECURITY_GUIDE) if challenge else last_error
                    progress('security_check', str(error))
                    if now >= deadline:
                        raise error
                    page.wait_for_timeout(max(1, min(500, int((deadline - now) * 1000))))
                    continue
                if state['state'] == 'security_check':
                    if hidden_since is not None:
                        progress('confirming_identity', '正在等待官方身份确认')
                    elif scan_deadline is not None:
                        progress('waiting_scan', '请在官方窗口扫码并确认登录')
                    else:
                        progress('qr_loading', '正在加载官方二维码')
                if now >= deadline:
                    if hidden_since is not None:
                        message = '官方身份确认超时，尚未确认登录成功，请重试'
                    elif scan_deadline is None:
                        message = '官方二维码未加载，加载等待超时，请重试'
                    else:
                        message = '等待扫码登录超时，请重试；可在官方窗口刷新二维码'
                    raise LoginTimeout(message, last_error)

                if visible:
                    if any(panel.get_by_text(text, exact=False).first.is_visible()
                           for text in ('二维码已过期', '二维码已失效')):
                        raise SessionExpired('官方提示二维码已过期，请刷新二维码后重试')
                    if scan_deadline is None and image.is_visible():
                        try:
                            loaded = image.evaluate('(img) => img.complete && img.naturalWidth > 0', timeout=500)
                        except PlaywrightTimeoutError:
                            loaded = False
                        if loaded and time.monotonic() < load_deadline:
                            progress('qr_ready', '官方二维码已加载')
                            progress('waiting_scan', '请在官方窗口扫码并确认登录')
                            scan_deadline = time.monotonic() + seconds
                elif not seen_panel and not clicked:
                    button = page.get_by_role('button', name='登录', exact=True).first
                    if button.is_visible():
                        clicked = True
                        try:
                            button.click(timeout=max(1, min(3000, int((deadline - now) * 1000))))
                        except PlaywrightTimeoutError:
                            # The official panel can still appear after a click timeout.
                            pass
                deadline = scan_deadline if scan_deadline is not None else load_deadline
                if hidden_since is not None:
                    deadline = hidden_since + confirm_seconds
                page.wait_for_timeout(max(1, min(500, int((deadline - time.monotonic()) * 1000))))
    except TargetClosedError as e:
        progress('cancelled', '扫码窗口已关闭，已取消登录，可重试')
        raise Cancelled('扫码窗口已关闭，已取消登录，可重试') from e
    except Cancelled:
        progress('cancelled', '已取消登录，可重试')
        raise
    except Exception:
        progress('failed', '官方登录未完成，请重试')
        raise


def validate_page(payload, cursor, cursor_key):
    if not isinstance(payload, dict) or payload.get('status_code') != 0:
        raise Incomplete('接口状态异常，未完成；请重试，不能将此错误计为隐藏或删除')
    more = payload.get('has_more')
    if type(more) not in (int, bool) or more not in (0, 1):
        raise Incomplete('接口缺少明确末页标记，未完成；请重试')
    rows = payload.get('aweme_list')
    if rows is None and more == 0:
        rows = []
    if not isinstance(rows, list):
        raise Incomplete('接口作品列表异常，未完成；请重试')
    raw = payload.get(cursor_key)
    nxt = '' if raw is None else str(raw)
    if more and (not nxt.isdigit() or nxt == str(cursor)):
        raise Incomplete('分页游标停滞，已保留进度，请稍后重试')
    return rows, nxt, bool(more)


def item_id(row):
    from douyin_fav_http import _aweme
    if not isinstance(row, dict):
        raise Incomplete('接口作品条目异常，已保留进度，请重试')
    value = _aweme(row).get('aweme_id')
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise Incomplete('作品缺少有效 ID，已保留进度，不能视为已同步')
    return str(value)


def library_rows(kind):
    """Fail closed on an unreadable library: incremental updates must preserve it."""
    rows = read_json(DATA / (kind + '.json'), [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise Incomplete('本地库格式异常，已停止更新并保留原文件')
    for row in rows:
        item_id(row)
    return rows


def crawl_all(kind, fetch, directory, progress, *, limit=20000, delay=1.5, known_ids=None):
    """Commit pages before advancing; incremental scans stop at two known pages."""
    directory = Path(directory)
    cp_path = directory / (kind + '-position.json')
    cp = read_json(cp_path, {'cursor': '0', 'pages': 0, 'complete': False, 'count': 0, 'visited': []})
    incremental = known_ids is not None
    known = set(known_ids or ())
    seen = set(cp.get('seen_new_ids', []))
    streak = cp.get('no_new_pages', 0)
    cursor_key = 'cursor' if kind == 'favorites' else 'max_cursor'

    def observe(rows):
        nonlocal streak
        ids = {item_id(row) for row in rows}
        fresh = ids - known - seen
        seen.update(fresh)
        # Empty intermediate pages do not prove that we reached old content.
        streak = streak + 1 if ids and not fresh else 0

    if incremental and 'seen_new_ids' not in cp:
        # Upgrade legacy checkpoints using committed pages, never remote replays.
        for no in range(1, cp['pages'] + 1):
            path = directory / kind / ('%06d.json' % no)
            if not path.exists():
                raise Incomplete('增量断点缺少分页记录，请重新点击更新库；原库保留')
            payload = read_json(path)
            previous = cp.get('visited', [])[no - 1] if len(cp.get('visited', [])) >= no else '0'
            rows, _, _ = validate_page(payload, previous, cursor_key)
            observe(rows)
        cp.update(seen_new_ids=sorted(seen), no_new_pages=streak)
    if incremental and known and streak >= 2 and not cp['complete']:
        cp.update(complete=True, stop_reason='known_pages')
        atomic_json(cp_path, cp)
    if cp['complete']:
        return cp
    for _ in range(limit):
        cursor = cp['cursor']
        payload = fetch(cursor)
        rows, nxt, more = validate_page(payload, cursor, cursor_key)
        if more and nxt in cp.get('visited', []):
            raise Incomplete('分页游标循环，已保留进度，请稍后重试')
        if incremental:
            observe(rows)
        no = cp['pages'] + 1
        atomic_json(directory / kind / ('%06d.json' % no), payload)
        caught_up = incremental and bool(known) and streak >= 2
        cp = {'cursor': nxt, 'pages': no, 'count': cp.get('count', 0) + len(rows),
              'complete': not more or caught_up, 'visited': cp.get('visited', []) + [cursor]}
        if incremental:
            cp.update(seen_new_ids=sorted(seen), no_new_pages=streak)
        if cp['complete']:
            cp['stop_reason'] = 'end' if not more else 'known_pages'
        atomic_json(cp_path, cp)
        progress(kind, cp)
        if cp['complete']:
            return cp
        if delay:
            time.sleep(delay)
    raise Incomplete('达到安全分页上限，尚未到末页；已保留进度，可继续重试')


def sync_video_items(pages, converted, known):
    from douyin_fav_http import _aweme
    from reva.downloads import DownloadError, _metadata
    fresh = {row['aweme_id']: row for row in converted if row['aweme_id'] not in known}
    nonvideo = {'image', 'album', 'live', 'photo', '图文', '图集', '实况'}
    items = []
    for _, _, rows, _ in pages:
        for raw in rows:
            row = _aweme(raw)
            aid = str(row.get('aweme_id') or '')
            if aid not in fresh:
                continue
            video = row.get('video')
            if (not isinstance(video, dict) or not any(video.get(key) for key in
                    ('duration', 'play_addr', 'bit_rate')) or
                    str(row.get('aweme_type')) == '68' or row.get('images') or
                    any(row.get(key) for key in ('image_post_info', 'is_image', 'is_live_photo',
                                                'is_live', 'room', 'live_room')) or
                    any(str(row.get(key)).lower() in nonvideo for key in ('media_kind', 'media_type', 'kind'))):
                continue
            candidate = dict(fresh.pop(aid), media_kind='video')
            candidate['author_uid'] = str(candidate.get('author_uid') or '')
            try:
                items.append(_metadata(candidate))
            except DownloadError:
                # Queueing only needs a valid ID; optional metadata can be malformed.
                try:
                    items.append(_metadata({'aweme_id': aid, 'media_kind': 'video'}))
                except DownloadError:
                    pass
    return items


def commit_library(kind, directory, path, old, output, pages, converted, cache_videos):
    base = DATA.parent
    pending_path = Path(directory) / (kind + '-sync-cache.json')
    items = []
    if cache_videos:
        try:
            from reva.sync_cache import is_enabled
            if is_enabled(base, ACCOUNT):
                committed = {item_id(row) for row in old}
                pending = read_json(pending_path, [])
                # Recover only entries whose library write actually landed.
                items = [item for item in pending if item['aweme_id'] in committed]
                other = 'likes' if kind == 'favorites' else 'favorites'
                known = committed | {item_id(row) for row in library_rows(other)}
                items.extend(sync_video_items(pages, converted, known))
                if items:
                    atomic_json(pending_path, items)
        except Exception:
            pass
    if output is not None:
        atomic_json(path, output)
    if items:
        try:
            from reva.sync_cache import publish_sync
            publish_sync(base, ACCOUNT, items)
            pending_path.unlink(missing_ok=True)
        except Exception:
            pass


def publish(kind, directory, *, baseline_ids=None, cache_videos=False):
    from douyin_fav_http import rows_for, _ms, _aweme, merge
    pages, ids = [], set()
    cursor_key = 'cursor' if kind == 'favorites' else 'max_cursor'
    for path in sorted((Path(directory) / kind).glob('*.json')):
        payload = read_json(path)
        rows = payload.get('aweme_list') or []
        pages.append(('0', _ms(payload.get(cursor_key)), rows, payload['has_more']))
        ids.update(str(_aweme(row).get('aweme_id')) for row in rows if _aweme(row).get('aweme_id'))
    path = DATA / (kind + '.json')
    incremental = baseline_ids is not None
    old = library_rows(kind)
    target_ids = ids - {item_id(row) for row in old} if incremental else ids
    converted = rows_for(pages, target_ids)
    if kind == 'likes':
        for row in converted:
            for name in ('year', 'confident', 'window'):
                row['like_' + name] = row.pop('collect_' + name)
    if incremental:
        # Existing rows retain every field and their relative order. Replaying
        # publish after a crash is a no-op for IDs already committed.
        unique, seen = [], set()
        for row in converted:
            aid = item_id(row)
            if aid not in seen:
                seen.add(aid)
                unique.append(row)
        if unique:
            # The page builder sorts by seq. Place additions before the old
            # minimum without renumbering or modifying any existing row.
            first = min((row.get('seq') if type(row.get('seq')) is int else i
                         for i, row in enumerate(old)), default=0) - len(unique)
            for i, row in enumerate(unique):
                row['seq'] = first + i
        commit_library(kind, directory, path, old, unique + old if unique else None,
                       pages, unique, cache_videos)
        return len(ids - set(baseline_ids))
    output, _, _ = merge(converted, path)
    # Append/merge only: even a verified end page never deletes existing user data.
    commit_library(kind, directory, path, old, output, pages, converted, cache_videos)
    return len(ids)


def verify_template(template, user):
    """Authenticate the exact HTTP cookie used for collection, not a browser session."""
    from curl_cffi import requests
    if not isinstance(template, dict) or not template.get('cookie'):
        raise SessionExpired('HTTP 会话模板缺失，请重新验证')
    if not trusted_url(template.get('url', ''), '/aweme/v1/web/aweme/listcollection/'):
        raise SessionExpired('HTTP 模板入口异常，已停止同步，请重新验证')
    headers = {k: v for k, v in template.get('headers', {}).items()
               if k.lower() not in ('cookie', 'host', 'content-length', 'content-type', 'authorization', 'referer', 'accept')}
    headers.update(SELF_HEADERS)
    headers['cookie'] = template['cookie']
    response = requests.get(SELF_URL,
                            headers=headers, impersonate='chrome', timeout=20, allow_redirects=False)
    if response.status_code != 200 or not trusted_url(response.url, '/aweme/v1/web/user/profile/self/'):
        raise SessionExpired('HTTP 模板身份验证失败，已停止同步')
    try:
        payload = response.json()
    except Exception as e:
        raise SessionExpired('HTTP 模板身份响应异常，已停止同步') from e
    if not isinstance(payload, dict):
        raise SessionExpired('HTTP 模板身份响应格式异常，已停止同步')
    owner = payload.get('user', payload.get('user_info'))
    if not isinstance(owner, dict) or not isinstance(user, dict):
        raise SessionExpired('HTTP 模板用户身份格式异常，已停止同步')
    if (strict_identity(payload) is None or strict_identity({'status_code': 0, 'user': user}) is None or
            any(not user.get(k) or not owner.get(k) or str(owner[k]) != str(user[k]) for k in ('uid', 'sec_uid'))):
        raise SessionExpired('HTTP 模板身份与所选账号不符，已停止同步；原有数据未导入其他账号')
    return template


def save_session(account, state, *, user=None, source=None, message=''):
    # Only evidence metadata is written; never cookies, headers or raw responses.
    value = {'account': account['id'], 'registered_identity': account.get('identity'),
             'state': state, 'checked_at': time.time(), 'message': message}
    if source:
        value['source'] = source
    if user:
        value['nickname'] = str(user.get('nickname') or '')
    atomic_json(DATA / 'account-session.json', value)


def check_session():
    """Read-only HTTP check. Never launch or mutate a real browser profile."""
    from reva.accounts import Registry
    account = Registry().account(ACCOUNT)
    if not account:
        raise ValueError('账号不存在')
    paths = [DATA / '.private' / 'fav_http_template.json', DATA / 'fav_http_template.json']
    try:
        template = next((read_json(p) for p in paths if p.exists()), None)
        if not template or not template.get('cookie'):
            state = 'unknown' if PROFILE.exists() else 'logged_out'
            save_session(account, state, message='缺少可验证的 HTTP 会话模板，暂时无法检查当前登录；请扫码验证后同步以生成模板')
            return
        if not trusted_url(template.get('url', ''), '/aweme/v1/web/aweme/listcollection/'):
            raise ValueError('untrusted template')
        from curl_cffi import requests
        headers = {k: v for k, v in template.get('headers', {}).items()
                   if k.lower() not in ('cookie', 'host', 'content-length', 'content-type', 'authorization', 'referer', 'accept')}
        headers.update(SELF_HEADERS)
        headers['cookie'] = template['cookie']
        response = requests.get(SELF_URL,
                                headers=headers, impersonate='chrome', timeout=20, allow_redirects=False)
        if response.status_code != 200 or not trusted_url(response.url, '/aweme/v1/web/user/profile/self/'):
            raise ValueError('identity unavailable')
        payload = response.json()
        if not isinstance(payload, dict) or type(payload.get('status_code')) is not int or payload['status_code'] != 0:
            raise ValueError('identity unavailable')
        user = payload.get('user', payload.get('user_info'))
        if user is None and ('user' in payload or 'user_info' in payload):
            save_session(account, 'expired', source='http_self', message='官方本人资料接口未返回登录身份，请重新扫码')
        elif strict_identity(payload) is None:
            raise ValueError('identity unavailable')
        elif (not account.get('identity') or str(user['uid']) != account['identity'] or
              not account.get('sec_uid') or str(user['sec_uid']) != account['sec_uid']):
            # An unknown legacy owner must never be claimed by an HTTP template.
            save_session(account, 'unknown', message='HTTP 身份无法与本地库归属匹配，请验证原有账号；旧库保留')
        else:
            save_session(account, 'logged_in', user=user, source='http_self', message='官方本人资料接口验证成功')
    except Exception:
        save_session(account, 'unknown', message='网络、响应或会话资料异常，暂时无法确认登录状态；可重试')


# A fresh profile may need to finish navigation and SPA hydration. Separate
# overall collection-page preparation from a single HTTP request timeout.
SYNC_REQUEST_TIMEOUT = 12
SYNC_COLLECTION_PREPARATION_TIMEOUT = 45
# A single timed-out/reset page is transient on Douyin's API; keep the saved
# checkpoint and retry before ending the whole import.
FAVORITE_TRANSPORT_RETRY_DELAYS = (2, 5)


def sync(mode='full'):
    from douyin_session import DouyinSession
    from douyin_fav_http import (grab_template_from_session, load_template, http_page,
                                 TemplateExpired, TransportUnavailable)
    from douyin_like_http import Auth, http_page as like_page, _webid_from_template
    if mode not in SYNC_MODES:
        raise ValueError('无效同步模式')
    DATA.mkdir(parents=True, exist_ok=True)
    task_id = os.environ.get('BRIDGE_SYNC_TASK_ID')

    def stage(value):
        prog.set_stage(value, data=DATA, account=ACCOUNT, task_id=task_id)

    stage(prog.STAGE_SESSION)
    state_path = DATA / 'account-sync.json'
    prior = read_json(state_path, {})
    # Only an explicit resume reuses checkpoints; new scans always start at cursor 0.
    previous_run = resumable_sync_run(prior) if mode == 'resume' else None
    resuming = previous_run is not None
    run = previous_run or str(time.time_ns())
    directory = DATA / 'account-sync-runs' / run
    effective_mode = (prior.get('mode', 'full') if resuming else
                      new_sync_mode(DATA, 'full' if mode == 'resume' else mode))
    state = {'state': 'running', 'run': run, 'kind': 'verify',
             'counts': dict(prior.get('counts', {})) if resuming else {},
             'mode': effective_mode,
             'requested_mode': mode, 'account': ACCOUNT, 'task_id': task_id,
             'started_at': time.time(),
             'stop_reasons': dict(prior.get('stop_reasons', {})) if resuming else {}}
    atomic_json(state_path, state)
    def progress(kind, cp):
        state.update(kind=kind, pages=cp['pages'], received=cp['count'])
        atomic_json(state_path, state)
    browser_verified = False
    try:
        config_path = directory / 'scan-config.json'
        config = read_json(config_path) if resuming else None
        if config is None and resuming and effective_mode == 'initial':
            raise Incomplete('首次导入断点缺少原同步配置，请重新点击更新库；原有库保留')
        if config is not None:
            effective_mode = config.get('mode') if isinstance(config, dict) else None
        if effective_mode not in SCAN_MODES:
            raise Incomplete('断点同步模式异常，请重新点击更新库；原有库保留')
        incremental_kinds = (LIBRARY_KINDS if effective_mode == 'incremental' else
                             ('likes',) if effective_mode == 'full' else ())
        if config is None or (effective_mode == 'full' and 'known_ids' not in config):
            # Legacy full runs recorded no baseline. Reuse their committed pages,
            # but measure unfinished likes against the current local library.
            libraries = {kind: library_rows(kind) for kind in LIBRARY_KINDS}
            config = {'mode': effective_mode,
                      'known_ids': {kind: sorted({item_id(row) for row in libraries[kind]})
                                    for kind in incremental_kinds},
                      'cache_videos': not resuming and effective_mode != 'initial' and any(libraries.values())}
            atomic_json(config_path, config)
        # An empty starting library or a legacy checkpoint can represent a backfill.
        cache_videos = effective_mode != 'initial' and config.get('cache_videos') is True
        known_ids = config.get('known_ids')
        if (not isinstance(known_ids, dict) or set(known_ids) != set(incremental_kinds) or
                any(not isinstance(ids, list) or any(not isinstance(aid, str) for aid in ids)
                    for ids in known_ids.values())):
            raise Incomplete('同步断点缺少原库记录，请重新点击更新库；原有库保留')
        state['mode'] = effective_mode
        atomic_json(state_path, state)
        with DouyinSession(headless=True) as session:
            session.page.goto('https://www.douyin.com/', wait_until='domcontentloaded',
                              timeout=SYNC_REQUEST_TIMEOUT * 1000)
            user = identity(session, timeout=SYNC_REQUEST_TIMEOUT * 1000)
            from reva.accounts import Registry
            account = Registry().account(ACCOUNT)
            if (not account or not account.get('identity') or not account.get('sec_uid') or
                    account['identity'] != user['uid'] or account['sec_uid'] != user['sec_uid']):
                raise SessionExpired('当前浏览器身份与所选账号不符，请在设置重新验证')
            save_session(account, 'logged_in', user=user, source='browser_self', message='同步任务本人身份验证成功')
            browser_verified = True
            # 复用刚验证过身份的同一会话抓模板：不新开可见窗口、不重新登录，
            # 避免二次打开 profile 与抓模板时落在错误 tab 上。
            template = verify_template(load_template() or grab_template_from_session(
                session, quiet=True, wait_seconds=SYNC_COLLECTION_PREPARATION_TIMEOUT), user)
        for kind in LIBRARY_KINDS:
            stage(prog.STAGE_FAV if kind == 'favorites' else prog.STAGE_LIKE)
            state.update(kind=kind, pages=0, received=0)
            atomic_json(state_path, state)

            def fetch(cursor):
                nonlocal template
                refreshed = False
                transport_retries = 0
                while True:
                    try:
                        if kind == 'favorites':
                            return http_page(template, cursor, timeout=SYNC_REQUEST_TIMEOUT)
                        return like_page(Auth(template['cookie'], _webid_from_template(template)),
                                         user['sec_uid'], cursor, wait_limit=0, retry_backoff=(2,),
                                         timeout=SYNC_REQUEST_TIMEOUT)
                    except TransportUnavailable:
                        if kind == 'favorites' and transport_retries < len(FAVORITE_TRANSPORT_RETRY_DELAYS):
                            time.sleep(FAVORITE_TRANSPORT_RETRY_DELAYS[transport_retries])
                            transport_retries += 1
                            net_gate.reset_cache()
                            continue
                        label = '收藏' if kind == 'favorites' else '喜欢'
                        raise Incomplete(
                            f'{label}请求未返回（超时或连接中断），已保留同步进度，可继续同步/重试') from None
                    except TemplateExpired:
                        if refreshed:
                            raise SessionExpired('会话失效或访问受限，请重新扫码验证后重试')
                        with DouyinSession(headless=True) as refresh:
                            owner = identity(refresh, timeout=SYNC_REQUEST_TIMEOUT * 1000)
                            if any(owner[key] != user[key] for key in ('uid', 'sec_uid')):
                                raise SessionExpired('刷新模板时浏览器身份与所选账号不符，已停止同步')
                            template = verify_template(grab_template_from_session(
                                refresh, quiet=True, wait_seconds=SYNC_COLLECTION_PREPARATION_TIMEOUT), user)
                        refreshed = True
                        transport_retries = 0
            baseline = known_ids.get(kind)
            cp = crawl_all(kind, fetch, directory, progress, known_ids=baseline)
            state['counts'][kind] = publish(kind, directory, baseline_ids=baseline, cache_videos=cache_videos)
            state['stop_reasons'][kind] = cp.get('stop_reason', 'end')
            atomic_json(state_path, state)
        stage(prog.STAGE_REBUILD)
        state.update(kind='build', message='正在生成本地库')
        atomic_json(state_path, state)
        import subprocess
        subprocess.run(managed_build_command(), cwd=ROOT, check=True,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        message = {
            'incremental': '增量同步完成：已追上本地记录或到达接口末页，只添加新内容',
            'full': '收藏已翻到接口末页，喜欢增量同步完成',
            'initial': '首次导入完成：喜欢与收藏均已翻到接口末页',
        }[effective_mode]
        state.update(state='complete', message=message)
        atomic_json(state_path, state)
        try:
            atomic_json(directory / '.run-complete.json',
                        {'complete': True, 'mode': effective_mode,
                         'run': run, 'completed_at': time.time()})
        except Exception:
            pass
        stage(prog.STAGE_IDLE)
        try:
            from sync_history import auto_manage
            auto_manage(DATA)
        except Exception:
            pass
    except Exception as e:
        from reva.accounts import Registry
        account = Registry().account(ACCOUNT)
        # Collection credentials, network, disk and page builds are separate from
        # the browser identity just verified. Keep that evidence and report the
        # failing sync independently; only an explicit browser rejection expires it.
        if account and not browser_verified and isinstance(e, SessionExpired):
            save_session(account, 'expired', message='会话验证失败，请重新扫码验证')
        elif account and not browser_verified and Registry().session(account).get('state') != 'logged_in':
            save_session(account, 'unknown', message='网络或同步任务异常，暂时无法确认登录状态；可重试')
        state.update(state='failed', error='session_expired' if isinstance(e, SessionExpired) else 'incomplete', message=str(e)[:300])
        atomic_json(state_path, state)
        stage(prog.STAGE_ERROR)
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['login', 'sync', 'rebuild', 'check'])
    parser.add_argument('--result', type=Path)
    parser.add_argument('--mode', default='full', choices=SYNC_MODES)
    parser.add_argument('--force-qr', action='store_true')
    args = parser.parse_args()
    if args.force_qr and args.command != 'login':
        parser.error('--force-qr 仅用于 login')
    try:
        if args.command == 'login':
            login(args.result, force_qr=args.force_qr)
        elif args.command == 'check':
            check_session()
        elif args.command == 'rebuild':
            import subprocess
            subprocess.run(managed_build_command(), cwd=ROOT, check=True,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        else:
            sync(args.mode)
        return 0
    except Exception as e:
        if args.command == 'login':
            if isinstance(e, Cancelled):
                code, message = 'cancelled', '已取消登录，可重试'
            elif isinstance(e, (IdentityError, LoginTimeout)):
                code, message = e.code, str(e)
            elif isinstance(e, SessionExpired):
                code, message = 'session_expired', str(e)
            else:
                code, message = 'login_failed', '官方登录页面加载或验证失败，请重试'
            atomic_json(DATA / 'login-error.json', {'message': message, 'error': code})
        elif args.command in ('sync', 'rebuild'):
            prog.set_stage(prog.STAGE_ERROR, 0, data=DATA, account=ACCOUNT,
                           task_id=os.environ.get('BRIDGE_SYNC_TASK_ID') if args.command == 'sync' else None)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
