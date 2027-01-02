"""Account-scoped download queue and loopback-only playback of completed files."""
from collections import deque
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

from reva.security import aweme_id, open_media

MAX_BATCH = 100
MAX_BODY = 6 * 1024 * 1024
MAX_PENDING = 200
MAX_IMAGES = 100
MAX_WORK_BYTES = 2 * 1024**3
MAX_IMAGE_BYTES = 32 * 1024**2
CHUNK = 128 * 1024
MEDIA_PREFIX = '/downloads/media/'
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
_RANGE = re.compile(r'bytes=([0-9]{0,20})-([0-9]{0,20})', re.IGNORECASE)
_KINDS = ('video', 'image', 'album', 'live')
_TYPES = {'mp4': 'video/mp4', 'webm': 'video/webm', 'jpg': 'image/jpeg',
          'png': 'image/png', 'gif': 'image/gif', 'webp': 'image/webp', 'avif': 'image/avif'}
_LIMITS = {'desc': 4096, 'author': 256, 'author_uid': 24, 'media_kind': 24, 'publish': 64}


class DownloadError(ValueError):
    pass


def _metadata(raw):
    if not isinstance(raw, dict):
        raise DownloadError('作品参数无效')
    try:
        aid = raw.get('aweme_id')
        if not isinstance(aid, str):
            raise ValueError
        out = {'aweme_id': aweme_id(aid)}
        for key, maximum in _LIMITS.items():
            value = raw.get(key)
            value = '' if value is None else value
            if not isinstance(value, str) or len(value) > maximum or '\x00' in value:
                raise ValueError
            value.encode('utf-8')
            out[key] = value
        if out['author_uid']:
            aweme_id(out['author_uid'])
        duration = raw.get('duration_ms')
        duration = 0 if duration is None else duration
        if type(duration) not in (int, float) or not 0 <= duration <= 10**12:
            raise ValueError
        out['duration_ms'] = int(duration)
    except (ValueError, UnicodeError):
        raise DownloadError('作品编号或元数据无效') from None
    return out


def _resolve(aid):
    from reva import playback
    return playback.resolve(aid, use_cache=False)


def _open_remote(url):
    from reva import playback
    from utils import http_client
    return open_media(http_client.get, url, headers={'User-Agent': playback._UA,
                      'Accept-Encoding': 'identity'}, timeout=60)


def _extension(data):
    if data[4:8] == b'ftyp':
        if data[8:12] in (b'avif', b'avis'):
            return 'avif'
        return 'mp4'
    if data.startswith(b'\x1a\x45\xdf\xa3') and b'webm' in data[:128]:
        return 'webm'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return 'webp'
    raise DownloadError('媒体格式无法识别')


def _safe(path, *, directory=False):
    """Reject redirects, junctions, devices and files linked outside the archive."""
    if path.resolve() != path:
        raise OSError('redirected download path')
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
            or (directory and not stat.S_ISDIR(info.st_mode))):
        raise OSError('invalid download path')
    return info


def _stat_key(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read(path):
    checked = _safe(path)
    stream = path.open('rb')
    try:
        # On Windows lstat and fstat can report different ctime values after
        # os.replace. Compare identity, size and mtime across these APIs. Keep
        # ctime in the handle-to-handle digest cache below.
        opened = os.fstat(stream.fileno())
        if (_stat_key(checked)[:4] != _stat_key(opened)[:4]
                or _stat_key(checked) != _stat_key(_safe(path))):
            raise OSError('download file changed while opening')
    except BaseException:
        stream.close()
        raise
    return stream


def _directory(path):
    if path.resolve() != path:
        raise OSError('redirected download directory')
    path.mkdir(parents=True, exist_ok=True)
    _safe(path, directory=True)


def _atomic(path, data):
    _safe(path.parent, directory=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.reva-download-', suffix='.tmp',
                                     delete=False) as stream:
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _number(raw, key):
    value = raw.get(key)
    return value if type(value) in (int, float) and 0 <= value <= 10**12 else 0


def _media(raw, asset):
    """Build the playback contract from its known fields and resolve each asset slot."""
    kind = raw.get('kind')
    if kind not in _KINDS:
        raise DownloadError('作品类型不可下载')

    def entry(source, name, slot, is_video):
        url = asset(source, slot, is_video)
        out = {'url': url, 'urls': [url], 'w': _number(source, 'w'), 'h': _number(source, 'h')}
        if is_video:
            out.update(dur=_number(source, 'dur'), probe_ok=True)
        else:
            live = source.get('live')
            out['live'] = entry(live, '实况', slot + '-live', True) if live is not None else None
        return out

    if kind == 'video':
        out = entry(raw, '视频', 'video', True)
        gear = raw.get('gear')
        gear = gear if isinstance(gear, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', gear) else 'video'
        out.update(gear=gear, gears=[], h265=raw.get('h265') is True)
    else:
        images = raw.get('images')
        if (not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES
                or (kind == 'album') != (len(images) > 1)):
            raise DownloadError('图集媒体不完整')
        images = [entry(image, '图片', f'image-{i:03d}', False)
                  for i, image in enumerate(images, 1)]
        lead = images[0]['live'] if kind == 'live' else images[0]
        if lead is None or (kind == 'image' and images[0]['live']):
            raise DownloadError('实况媒体不完整')
        out = {key: lead[key] for key in ('url', 'urls', 'w', 'h')}
        out.update(n=len(images), images=images, dur=lead.get('dur', 0),
                   music={'url': '', 'dur': 0}, gear=kind, probe_ok=True)
    return dict(out, ok=True, kind=kind)


def _range(value, size):
    if value is None:
        return 0, size - 1
    match = _RANGE.fullmatch(value)
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    if not start:
        suffix = int(end)
        if not suffix:
            raise ValueError
        return max(0, size - suffix), size - 1
    first = int(start)
    last = min(size - 1, int(end)) if end else size - 1
    if first > last:
        raise ValueError
    return first, last


class Downloads:
    def __init__(self, base, account):
        self.folder = Path(os.path.abspath(base)) / 'downloads'
        self.jobs = self.folder / '.jobs'
        self.account = account
        self.lock = threading.RLock()
        self.pending = deque()
        self.active = None
        self.worker = None
        self.rows = None
        self.tokens = {}
        self.assets = {}
        self.checked = {}

    @property
    def busy(self):
        with self.lock:
            return self.active is not None or bool(self.pending)

    def _work(self, aid, kind):
        return self.folder / ('视频' if kind == 'video' else '图文') / aid

    def _save(self, row):
        path = self.jobs / (row['aweme_id'] + '.json')
        _atomic(path, json.dumps(row, ensure_ascii=False, allow_nan=False).encode('utf-8'))

    def _cleanup(self, directory):
        if not directory.exists():
            return
        _safe(directory, directory=True)
        for path in directory.glob('.reva-download-*.tmp'):
            path.unlink(missing_ok=True)

    def _load(self):
        if self.rows is not None:
            return
        _directory(self.jobs)
        self._cleanup(self.jobs)
        rows = {}
        for path in self.jobs.glob('*.json'):
            try:
                aid = aweme_id(path.stem)
            except ValueError:
                continue
            try:
                with _read(path) as stream:
                    row = json.loads(stream.read(256 * 1024))
                meta = _metadata(row)
                if meta['aweme_id'] != aid:
                    raise ValueError
                state = row['state']
                if state not in ('ready', 'failed', 'downloading', 'queued'):
                    raise ValueError
                source = 'sync' if row.get('source') == 'sync' else 'manual'
                loaded = dict(meta, state=state, source=source, error='', created=int(_number(row, 'created')))
                if state == 'ready':
                    loaded.update(media=row['media'], files=row['files'])
                else:
                    error = '下载未完成，请重试' if state != 'failed' else '上次下载失败，请重试'
                    loaded.update(state='failed', error=error)
            except (ValueError, OSError, KeyError, TypeError, RecursionError):
                loaded = dict(_metadata({'aweme_id': aid}), state='failed', source='manual',
                              created=0, error='下载记录损坏，请重试')
            rows[aid] = loaded
            for kind in ('video', 'image'):
                try:
                    self._cleanup(self._work(aid, kind))
                except OSError:
                    pass
        self.rows = rows

    def _enqueue(self, row, source):
        aid = row['aweme_id']
        previous = self.rows.get(aid, {})
        for field in _LIMITS.keys() | {'duration_ms'}:
            row[field] = row[field] or previous.get(field, row[field])
        row.update(state='queued', source=source, error='', created=previous.get('created') or int(time.time()))
        self._save(row)
        self.rows[aid] = row
        self.pending.append(aid)

    def _start(self):
        if self.pending and self.worker is None:
            worker = threading.Thread(target=self._run, daemon=True, name='reva-downloads')
            worker.start()
            self.worker = worker

    def enqueue_sync(self, items) -> int:
        """Accept a prefix of synchronized works, skipping existing and ineligible rows."""
        processed = 0
        with self.lock:
            self._load()
            try:
                for raw in items:
                    try:
                        row = _metadata(raw)
                    except DownloadError:
                        processed += 1
                        continue
                    if row['aweme_id'] not in self.rows and self._sync_eligible(raw):
                        if len(self.pending) + int(self.active is not None) >= MAX_PENDING:
                            break
                        row['media_kind'] = 'video'
                        self._enqueue(row, 'sync')
                    processed += 1
            finally:
                self._start()
        return processed

    @staticmethod
    def _sync_eligible(raw):
        # Older sync rows can omit the type. The resolver still has to confirm video.
        kinds = {str(raw.get(key) or '').lower() for key in ('media_kind', 'kind', 'media_type')}
        image_info = raw.get('image_post_info')
        return not (kinds & {'image', 'album', 'live', 'photo', '图文', '图集', '实况'}
                    or str(raw.get('aweme_type')) == '68' or raw.get('images')
                    or (isinstance(image_info, dict) and image_info.get('images'))
                    or any(raw.get(key) is True for key in ('is_image', 'is_live', 'is_live_photo')))

    def cancel_pending_sync(self):
        """Remove unstarted sync jobs so a later sync can enqueue them again."""
        with self.lock:
            for aid in tuple(self.pending):
                if self.rows[aid]['source'] == 'sync':
                    _safe(self.jobs, directory=True)
                    (self.jobs / (aid + '.json')).unlink(missing_ok=True)
                    self.pending.remove(aid)
                    del self.rows[aid]

    def dispatch(self, payload, port):
        if payload.get('account') != self.account:
            raise DownloadError('下载服务与页面账号不一致')
        action = payload.get('action')
        items = []
        if action == 'add':
            raw = payload.get('items')
            if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_BATCH:
                raise DownloadError('每批请选择 1 至 100 个作品')
            items = [_metadata(row) for row in raw]
        elif action != 'list':
            raise DownloadError('下载操作无效')
        with self.lock:
            self._load()
            current = {aid: self._public(row, port) for aid, row in self.rows.items()}
            enqueue = {}
            promote = set()
            for row in items:
                aid = row['aweme_id']
                if aid not in current or current[aid]['state'] == 'failed':
                    enqueue.setdefault(aid, row)
                elif current[aid]['source'] == 'sync':
                    promote.add(aid)
            running = int(self.active is not None)
            if len(self.pending) + running + len(enqueue) > MAX_PENDING:
                raise DownloadError('下载队列已满，请稍后重试')
            try:
                for aid in promote:
                    row = dict(self.rows[aid], source='manual')
                    self._save(row)
                    self.rows[aid] = row
                    current[aid]['source'] = 'manual'
                for aid, row in enqueue.items():
                    self._enqueue(row, 'manual')
                    current[aid] = self._public(row, port)
            finally:
                self._start()
            return {'ok': True, 'folder': str(self.folder),
                    'items': sorted(current.values(), key=lambda row: row['created'], reverse=True)}

    def _run(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.worker = None
                    return
                aid = self.active = self.pending.popleft()
                self.rows[aid]['state'] = 'downloading'
                row = self.rows[aid].copy()
            try:
                result = self._download(row)
            except Exception as error:
                message = str(error) if isinstance(error, DownloadError) else '下载失败，请重试'
                result = dict(row, state='failed', error=message)
            with self.lock:
                # A manual add can promote this work while the transfer is running.
                latest = self.rows[aid]
                result['source'] = latest['source']
                try:
                    self._save(result)
                except OSError:
                    if result['state'] == 'ready':
                        result = dict(latest, state='failed', error='下载失败，请重试')
                        try:
                            self._save(result)
                        except OSError:
                            pass
                self.rows[aid] = result
                self.active = None

    def _download(self, row):
        aid = row['aweme_id']
        raw = _resolve(aid)
        if not isinstance(raw, dict) or raw.get('ok') is not True or raw.get('id') != aid:
            raise DownloadError('无法解析作品，请重试')
        kind = raw.get('kind')
        if kind not in _KINDS or (row['source'] == 'sync' and kind != 'video'):
            raise DownloadError('作品类型不可下载')
        directory = self._work(aid, kind)
        _directory(directory)
        self._cleanup(directory)
        files = {}
        remaining = MAX_WORK_BYTES

        def save(source, slot, is_video):
            nonlocal remaining
            alternatives = source.get('urls') if isinstance(source, dict) else None
            candidates = [source.get('url')] if isinstance(source, dict) else []
            if isinstance(alternatives, list):
                candidates += alternatives[:8]
            for url in dict.fromkeys(candidate for candidate in candidates if isinstance(candidate, str)):
                try:
                    name, info = self._fetch(url, directory, slot, is_video, remaining)
                    files[name] = info
                    remaining -= info['size']
                    return name
                except Exception:
                    continue
            raise DownloadError('媒体下载不完整，请重试')

        try:
            media = _media(raw, save)
            desc = row['desc'] or _metadata({'aweme_id': aid, 'desc': raw.get('desc')})['desc']
            _atomic(directory / '文案.txt', desc.encode('utf-8'))
        except Exception:
            for filename in files:
                (directory / filename).unlink(missing_ok=True)
            raise
        return dict(row, desc=desc, state='ready', error='', media_kind=kind, media=media, files=files)

    def _fetch(self, url, directory, slot, is_video, remaining):
        maximum = remaining if is_video else min(remaining, MAX_IMAGE_BYTES)
        response = _open_remote(url)
        try:
            headers = response.headers
            ctype = headers.get('content-type', '').split(';', 1)[0].strip().lower()
            family = 'video/' if is_video else 'image/'
            if (response.status_code != 200 or headers.get('content-range')
                    or headers.get('content-encoding', 'identity').lower() != 'identity'
                    or not (ctype.startswith(family) or ctype == 'application/octet-stream')):
                raise DownloadError('媒体响应无效')
            length = headers.get('content-length')
            if length is not None:
                length = int(length)
                if not 0 < length <= maximum:
                    raise DownloadError('媒体大小超限')
            digest = sha256()
            size = 0
            prefix = bytearray()
            _safe(directory, directory=True)
            with tempfile.NamedTemporaryFile(dir=directory, prefix='.reva-download-', suffix='.tmp',
                                             delete=False) as stream:
                temp = Path(stream.name)
                try:
                    with stream:
                        for chunk in response.iter_content(CHUNK):
                            size += len(chunk)
                            if size > maximum or (length is not None and size > length):
                                raise DownloadError('媒体大小超限')
                            digest.update(chunk)
                            prefix.extend(chunk[:max(0, 128 - len(prefix))])
                            stream.write(chunk)
                        if size < 16 or (length is not None and size != length):
                            raise DownloadError('媒体响应不完整')
                        ext = _extension(prefix)
                        if not _TYPES[ext].startswith(family):
                            raise DownloadError('媒体类型无效')
                        stream.flush()
                        os.fsync(stream.fileno())
                    name = f'{slot}.{ext}'
                    os.replace(temp, directory / name)
                    return name, {'size': size, 'sha256': digest.hexdigest(),
                                  'mtime_ns': _safe(directory / name).st_mtime_ns}
                finally:
                    temp.unlink(missing_ok=True)
        finally:
            response.close()

    def _file(self, row, name):
        path = self._work(row['aweme_id'], row['media_kind']) / name
        info = row['files'][name]
        stream = _read(path)
        try:
            key = (_stat_key(os.fstat(stream.fileno())), info['sha256'])
            if key[0][2] != info['size']:
                raise OSError('media size changed')
            if self.checked.get(path) != key:
                digest = sha256()
                for chunk in iter(lambda: stream.read(CHUNK), b''):
                    digest.update(chunk)
                if digest.hexdigest() != info['sha256'] or _stat_key(os.fstat(stream.fileno())) != key[0]:
                    raise OSError('media integrity check failed')
                self.checked[path] = key
                stream.seek(0)
        except BaseException:
            stream.close()
            raise
        return stream, info['size']

    def _public(self, row, port):
        fields = (*_LIMITS, 'aweme_id', 'duration_ms', 'state', 'error', 'created', 'source')
        out = {key: row[key] for key in fields}
        out.update(bytes=0, cover='', media=None)
        if row['state'] != 'ready':
            return out
        aid = row['aweme_id']
        names = []

        def local(source, slot, is_video):
            name = source['url']
            extensions = ('mp4', 'webm') if is_video else ('jpg', 'png', 'gif', 'webp', 'avif')
            if name not in {f'{slot}.{ext}' for ext in extensions}:
                raise ValueError
            # Listing a library must not hash every video on every cold start.
            # Verify changed files now and always check the digest on first use.
            path = self._work(aid, row['media_kind']) / name
            info = row['files'][name]
            current = _safe(path)
            if current.st_size != info['size'] or not re.fullmatch('[a-f0-9]{64}', info['sha256']):
                raise ValueError
            if current.st_mtime_ns != info.get('mtime_ns'):
                stream, _ = self._file(row, name)
                stream.close()
            out['bytes'] += current.st_size
            names.append(name)
            token = self.tokens.get((aid, name))
            if token is None:
                token = secrets.token_urlsafe(32)
                self.tokens[aid, name] = token
                self.assets[token] = (aid, name)
            return f'http://127.0.0.1:{port}{MEDIA_PREFIX}{token}'

        try:
            if row['media']['kind'] != row['media_kind']:
                raise ValueError
            out['media'] = dict(_media(row['media'], local), id=aid, desc=row['desc'])
            if set(names) != set(row['files']):
                raise ValueError
            if 'images' in out['media']:
                out['cover'] = out['media']['images'][0]['url']
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            out.update(state='failed', error='本地媒体缺失或损坏，请重试', bytes=0, media=None, cover='')
            self._revoke(row)
        return out

    def _revoke(self, row):
        aid = row['aweme_id']
        for key in [key for key in self.tokens if key[0] == aid]:
            self.assets.pop(self.tokens.pop(key), None)
            self.checked.pop(self._work(aid, row['media_kind']) / key[1], None)

    def serve(self, handler, path, *, head=False):
        token = path.removeprefix(MEDIA_PREFIX)
        try:
            if not _TOKEN.fullmatch(token):
                raise KeyError
            with self.lock:
                aid, name = self.assets[token]
                row = self.rows[aid]
                if row['state'] != 'ready':
                    raise KeyError
                try:
                    stream, size = self._file(row, name)
                except (OSError, ValueError):
                    self._revoke(row)
                    row.update(state='failed', error='本地媒体缺失或损坏，请重试')
                    raise
        except (KeyError, ValueError, OSError):
            handler.send_response(404)
            handler.send_header('Content-Length', '0')
            handler.end_headers()
            return
        with stream:
            ranges = handler.headers.get_all('Range', [])
            try:
                if len(ranges) > 1:
                    raise ValueError
                start, end = _range(ranges[0] if ranges else None, size)
            except ValueError:
                handler.send_response(416)
                handler.send_header('Content-Range', f'bytes */{size}')
                handler.send_header('Content-Length', '0')
                handler._cors()
                handler.send_header('Cache-Control', 'no-store')
                handler.end_headers()
                return
            handler.send_response(206 if ranges else 200)
            handler.send_header('Content-Type', _TYPES[name.rsplit('.', 1)[1]])
            handler.send_header('Content-Length', str(end - start + 1))
            handler.send_header('Accept-Ranges', 'bytes')
            if ranges:
                handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            handler.send_header('Cache-Control', 'private, no-store')
            handler.send_header('Referrer-Policy', 'no-referrer')
            handler.send_header('X-Content-Type-Options', 'nosniff')
            handler._cors()
            handler.send_header('Access-Control-Expose-Headers', 'Accept-Ranges, Content-Range')
            handler.end_headers()
            if not head:
                try:
                    stream.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        chunk = stream.read(min(CHUNK, remaining))
                        if not chunk:
                            handler.close_connection = True
                            break
                        handler.wfile.write(chunk)
                        remaining -= len(chunk)
                except OSError:
                    handler.close_connection = True
