"""Offline queue, HTTP, restart and optional private WebView2 integration tests."""
import base64
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import play_resolve as resolver
from reva import downloads

ROOT = Path(__file__).resolve().parents[1]
VIDEO, ALBUM, RETRY = '7100000000000000001', '7100000000000000002', '7100000000000000003'
CLIP = (ROOT / 'tests/fixtures/playback_keyboard.webm').read_bytes()
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


class Response:
    def __init__(self, url):
        video = url == 'clip'
        self.data = CLIP if video else PNG
        self.headers = {'content-type': 'video/webm' if video else 'image/png',
                        'content-length': str(len(self.data) + int(url == 'broken'))}
        self.status_code = 200

    def iter_content(self, size):
        yield self.data[:8]
        yield self.data[8:]

    def close(self):
        pass


def resolve(aid):
    if aid == ALBUM:
        return dict(ok=True, id=aid, kind='album', url='one', images=[{'url': 'one'}, {'url': 'two'}])
    return dict(ok=True, id=aid, kind='video', dur=5, url='clip')


class Handler(resolver.Handler):
    # The private desktop is terminated as soon as the last result arrives.
    protocol_version = 'HTTP/1.0'

    def do_GET(self):
        path = urlsplit(self.path).path
        if path.startswith(downloads.MEDIA_PREFIX):
            return super().do_GET()
        if path == '/ping':
            return self._send(dict(ok=True, pid=os.getpid()))
        if path == '/excluded':
            return self._send(dict(ok=True, ids=[]))
        self.server.errors.append('unexpected GET ' + path)
        self._send({}, 404)

    def do_POST(self):
        if self.path == '/downloads':
            return super().do_POST()
        if self.path == '/discover/likes':
            self._payload()
            return self._send(dict(state='ok', mix=False, items=[]))
        if self.path == '/result':
            self.server.result = self._payload()
            return self._send(dict(ok=True))
        if self.path == '/log':
            self._payload()
            return self._send(dict(ok=True))
        self.server.errors.append('unexpected POST')
        self._send({}, 404)


@contextmanager
def service(base, account='legacy'):
    with patch.object(resolver, 'BASE', base), patch.object(resolver, 'ACCOUNT', account):
        with resolver.BridgeHTTPServer(('127.0.0.1', 0), Handler, token='synthetic-offline', consume_sync=True) as srv:
            assert srv.server_port not in (9021, 9022)
            srv.errors, srv.result = [], None
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                yield srv
            finally:
                srv.shutdown()
                thread.join()


def request(srv, method, path, payload=None, **headers):
    conn = HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
    try:
        body = None if payload is None else json.dumps(payload).encode()
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response.status, response.headers, response.read()
    finally:
        conn.close()


def post(srv, items=None, account='legacy', code=200):
    payload = dict(account=account, action='list' if items is None else 'add', items=items)
    status, _, body = request(srv, 'POST', '/downloads', payload, **{'X-Bridge-Token': 'synthetic-offline'})
    assert status == code, (status, json.loads(body).get('error'))
    return {row['aweme_id']: row for row in json.loads(body).get('items', [])}


def wait(srv):
    deadline = time.monotonic() + 8
    while srv.downloads.busy:
        if time.monotonic() > deadline:
            raise TimeoutError('queue stalled')
        time.sleep(.02)
    return post(srv)


class DownloadTest(unittest.TestCase):
    def setUp(self):
        runs = ROOT / '_runs'
        runs.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=runs)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.folder = self.base / 'downloads'

    def test_sync_cache_settings_and_automatic_handoff(self):
        def setting(srv, action='cache_get', expected=200, account='legacy', **args):
            payload = dict(account=account, action=action, **args)
            status, _, body = request(srv, 'POST', '/downloads', payload,
                                      **{'X-Bridge-Token': srv.capability})
            self.assertEqual(status, expected, body)
            return json.loads(body)

        with service(self.base) as srv:
            self.assertFalse(setting(srv)['enabled'])
            setting(srv, 'cache_set', expected=400, enabled='false')
            setting(srv, 'cache_set', expected=400, account='other', enabled=True)
            self.assertFalse(setting(srv)['enabled'])
            self.assertTrue(setting(srv, 'cache_set', enabled=True)['enabled'])
        from reva.sync_cache import publish_sync
        item = dict(aweme_id=VIDEO, media_kind='video', desc='本轮新增')
        with (patch.object(downloads, '_resolve', side_effect=resolve) as upstream,
              patch.object(downloads, '_open_remote', Response), service(self.base) as srv):
            self.assertEqual(setting(srv), dict(ok=True, account='legacy', enabled=True))
            publish_sync(self.base, 'legacy', [item])
            deadline = time.monotonic() + 8
            while not upstream.called and time.monotonic() < deadline:
                time.sleep(.05)
            row = wait(srv)[VIDEO]
            self.assertEqual((row['source'], row['state']), ('sync', 'ready'))
            self.assertFalse(setting(srv, 'cache_set', enabled=False)['enabled'])
            self.assertEqual(request(srv, 'GET', urlsplit(row['media']['url']).path)[2], CLIP)
            upstream.assert_called_once_with(VIDEO)

    def test_batch_restart_range_and_scope(self):
        with service(self.base) as srv, patch.object(downloads, '_resolve', side_effect=resolve) as upstream, \
                patch.object(downloads, '_open_remote', Response):
            self.assertEqual(request(srv, 'POST', '/downloads', {})[0], 401)
            post(srv, account='other', code=400)
            post(srv, [dict(aweme_id='../1')], code=400)
            post(srv, [dict(aweme_id=VIDEO)] * 101, code=400)
            rows = [dict(aweme_id=aid, desc='图文 ' + aid) for aid in (VIDEO, ALBUM, VIDEO)]
            post(srv, rows)
            result = wait(srv)
            self.assertEqual([v['state'] for v in result.values()], ['ready', 'ready'])
            post(srv, rows)
            self.assertEqual(upstream.call_count, 2)
            path = urlsplit(result[VIDEO]['media']['url']).path
            self.assertEqual((self.folder / '视频' / VIDEO / 'video.webm').read_bytes(), CLIP)
            album = self.folder / '图文' / ALBUM
            self.assertEqual((album / '文案.txt').read_text(encoding='utf-8'), '图文 ' + ALBUM)
            self.assertEqual([p.read_bytes() for p in album.glob('*.png')], [PNG, PNG])
            self.assertNotIn('http', (self.folder / '.jobs' / (VIDEO + '.json')).read_text('utf-8'))
        with service(self.base / 'accounts' / 'a', 'a') as other:
            self.assertFalse(post(other, account='a'))
            self.assertEqual(request(other, 'GET', path)[0], 404)
        with service(self.base) as srv:
            self.assertEqual(request(srv, 'GET', path)[0], 404)
            path = urlsplit(post(srv)[VIDEO]['media']['url']).path
            self.assertEqual(request(srv, 'GET', path, Origin='https://example.invalid')[0], 403)
            self.assertEqual(request(srv, 'HEAD', path)[1]['Content-Length'], str(len(CLIP)))
            code, headers, data = request(srv, 'GET', path, Range='bytes=12-31', Origin='null')
            self.assertEqual((code, data, headers['Content-Range']), (206, CLIP[12:32], f'bytes 12-31/{len(CLIP)}'))
            self.assertEqual(request(srv, 'GET', path, Range='bytes=-8')[2], CLIP[-8:])
            self.assertEqual(request(srv, 'GET', path, Range='bytes=4-2')[0], 416)
            (self.folder / '视频' / VIDEO / 'video.webm').write_bytes(b'bad' + CLIP[3:])
            self.assertEqual(post(srv)[VIDEO]['state'], 'failed')
            self.assertEqual(request(srv, 'GET', path)[0], 404)

    def test_resolver_and_transport_for_photo_and_live(self):
        from collections import OrderedDict
        from unittest.mock import Mock
        from reva import playback
        from utils import http_client
        photo = 'https://fixture.douyinpic.com/photo.png'
        clip = 'https://fixture.douyinvod.com/live.webm'
        image = {'url_list': [photo], 'width': 1, 'height': 1}
        live = dict(image, video={'play_addr': {'url_list': [clip]}, 'duration': 2000})
        source = Mock()
        source._fetch.side_effect = [({'aweme_detail': {'video': {'duration': 0}, 'images': [entry]}}, None)
                                     for entry in [image, live]]
        calls = []

        def fetch(url, **kwargs):
            calls.append((url, kwargs['stream'], kwargs['verify'], kwargs['allow_redirects']))
            return Response('clip' if url == clip else 'image')

        with (service(self.base) as srv, patch.object(playback, '_auth', return_value=(source, None)),
              patch.object(playback, 'detail_request', return_value=('fixture', Mock())),
              patch.object(playback, '_cache', OrderedDict()), patch.object(http_client, 'get', side_effect=fetch)):
            post(srv, [dict(aweme_id=aid) for aid in (VIDEO, ALBUM)])
            rows = wait(srv)
            self.assertEqual([rows[k]['media_kind'] for k in (VIDEO, ALBUM)], ['image', 'live'])
            self.assertEqual(rows[ALBUM]['media']['url'], rows[ALBUM]['media']['images'][0]['live']['url'])
            self.assertEqual((self.folder / '图文' / ALBUM / 'image-001-live.webm').read_bytes(), CLIP)
            self.assertEqual((self.folder / '图文' / VIDEO / 'image-001.png').read_bytes(), PNG)
            self.assertEqual(calls, [(url, True, True, False) for url in (photo, photo, clip, photo, clip)])

    def test_partial_and_retry(self):
        with service(self.base) as srv, patch.object(downloads, '_resolve', side_effect=resolve):
            items = [dict(aweme_id=ALBUM, desc='original')]
            with patch.object(downloads, '_open_remote', side_effect=lambda url: Response('broken' if url == 'two' else url)):
                post(srv, items)
                self.assertEqual(wait(srv)[ALBUM]['state'], 'failed')
                self.assertFalse(list(self.folder.rglob('*.tmp')) + list(self.folder.rglob('*.png')))
            with patch.object(downloads, '_open_remote', Response):
                post(srv, [dict(aweme_id=ALBUM)])
                result = wait(srv)[ALBUM]
                self.assertEqual((result['state'], result['desc']), ('ready', 'original'))


if __name__ == '__main__':
    unittest.main()
