"""Offline contract tests for the sync outbox and download queue."""
import importlib
from email.message import Message
from io import BytesIO
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch
from urllib.parse import urlsplit

from reva import downloads, sync_cache


ACCOUNT, OTHER_ACCOUNT = 'fixture-a', 'fixture-b'
VIDEO, NEXT, MANUAL = ('7100000000000000011', '7100000000000000012', '7100000000000000013')
PORT = 19765  # Used only to build URLs. No socket is opened.
CLIP = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom'
REMOTE = 'https://media.example.invalid/fixture.mp4'


def item(aid):
    return {'aweme_id': aid, 'desc': f'Synthetic video {aid}', 'media_kind': 'video'}


def resolve(aid):
    return {'ok': True, 'id': aid, 'kind': 'video', 'dur': 2, 'url': REMOTE}


class Response:
    status_code = 200
    headers = {'content-type': 'video/mp4', 'content-length': str(len(CLIP))}

    def iter_content(self, size):
        yield CLIP[:8]
        yield CLIP[8:]

    def close(self):
        pass


class SyncCacheTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for target in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.getaddrinfo'):
            self.enterContext(patch(target, side_effect=AssertionError('network is disabled')))
        self.upstream = self.enterContext(patch.object(downloads, '_resolve', side_effect=resolve))
        self.transport = self.enterContext(patch.object(downloads, '_open_remote', return_value=Response()))
        self.queue = self.open_queue(self.base, ACCOUNT)

    def open_queue(self, base, account):
        queue = downloads.Downloads(base, account)
        self.addCleanup(self.wait_until_idle, queue)
        return queue

    def wait_until_idle(self, queue):
        deadline = time.monotonic() + 5
        while queue.busy:
            if time.monotonic() >= deadline:
                self.fail('download queue did not become idle')
            time.sleep(.01)

    def rows(self, queue=None):
        if queue is None:
            queue = self.queue
        result = queue.dispatch({'account': queue.account, 'action': 'list'}, PORT)
        rows = {row['aweme_id']: row for row in result['items']}
        self.assertEqual(len(rows), len(result['items']), 'download list contains duplicate IDs')
        return rows

    def add_manual(self, *ids):
        self.queue.dispatch({'account': ACCOUNT, 'action': 'add',
                             'items': [item(aid) for aid in ids]}, PORT)

    def publish(self, *ids):
        sync_cache.publish_sync(self.base, ACCOUNT, [item(aid) for aid in ids])

    def test_switch_defaults_off_and_survives_reload(self):
        self.assertFalse(sync_cache.is_enabled(self.base, ACCOUNT))
        self.publish(VIDEO)
        sync_cache.drain(self.base, ACCOUNT, self.queue)
        self.assertEqual(self.rows(), {})
        self.upstream.assert_not_called()

        sync_cache.set_enabled(self.base, ACCOUNT, True)
        self.assertTrue(importlib.reload(sync_cache).is_enabled(self.base, ACCOUNT))
        self.publish(VIDEO)
        sync_cache.drain(self.base, ACCOUNT, self.queue)
        self.wait_until_idle(self.queue)
        self.assertEqual(self.rows()[VIDEO]['state'], 'ready')

        sync_cache.set_enabled(self.base, ACCOUNT, False)
        self.assertFalse(importlib.reload(sync_cache).is_enabled(self.base, ACCOUNT))
        self.publish(NEXT)
        sync_cache.drain(self.base, ACCOUNT, self.queue)
        self.assertEqual(set(self.rows()), {VIDEO})
        self.upstream.assert_called_once_with(VIDEO)

    def test_switch_and_published_items_are_account_scoped(self):
        sync_cache.set_enabled(self.base, ACCOUNT, True)
        self.assertFalse(sync_cache.is_enabled(self.base, OTHER_ACCOUNT))
        sync_cache.set_enabled(self.base, OTHER_ACCOUNT, True)
        self.publish(VIDEO)
        sync_cache.publish_sync(self.base, OTHER_ACCOUNT, [item(NEXT)])

        # Separate active data directories mirror how the download service is opened.
        other = self.open_queue(self.base / 'accounts' / OTHER_ACCOUNT, OTHER_ACCOUNT)
        sync_cache.drain(self.base, OTHER_ACCOUNT, other)
        self.wait_until_idle(other)
        self.assertEqual(set(self.rows(other)), {NEXT})
        self.assertEqual(self.rows(), {})

        sync_cache.drain(self.base, ACCOUNT, self.queue)
        self.wait_until_idle(self.queue)
        self.assertEqual(set(self.rows()), {VIDEO})
        sync_cache.set_enabled(self.base, OTHER_ACCOUNT, False)
        self.assertTrue(sync_cache.is_enabled(self.base, ACCOUNT))
        self.assertFalse(sync_cache.is_enabled(self.base, OTHER_ACCOUNT))

    def test_drain_retries_only_the_unprocessed_suffix(self):
        sync_cache.set_enabled(self.base, ACCOUNT, True)
        self.publish(VIDEO, VIDEO, NEXT)
        self.publish(NEXT, MANUAL)
        sink = Mock(spec=downloads.Downloads, account=ACCOUNT)
        sink.enqueue_sync.side_effect = [1, 0, 2]

        importlib.reload(sync_cache).drain(self.base, ACCOUNT, sink)
        sync_cache.drain(self.base, ACCOUNT, sink)
        sync_cache.drain(self.base, ACCOUNT, sink)
        sync_cache.drain(self.base, ACCOUNT, sink)
        self.assertEqual(
            [[row['aweme_id'] for row in args[0]]
             for args, _ in sink.enqueue_sync.call_args_list],
            [[VIDEO, NEXT, MANUAL], [NEXT, MANUAL], [NEXT, MANUAL]],
        )

    def test_sync_enqueue_counts_duplicate_as_processed(self):
        self.add_manual(VIDEO)
        self.wait_until_idle(self.queue)
        self.assertEqual(self.queue.enqueue_sync([item(VIDEO), item(NEXT), item(NEXT)]), 3)
        self.wait_until_idle(self.queue)
        rows = self.rows()
        self.assertEqual((rows[VIDEO]['source'], rows[NEXT]['source']), ('manual', 'sync'))
        self.assertEqual(rows[NEXT]['state'], 'ready')
        self.assertEqual(self.upstream.call_args_list, [call(VIDEO), call(NEXT)])

    def test_repeated_sync_downloads_once_and_reopens_local_media(self):
        sync_cache.set_enabled(self.base, ACCOUNT, True)
        self.publish(VIDEO, VIDEO)
        sync_cache.drain(self.base, ACCOUNT, self.queue)
        self.wait_until_idle(self.queue)
        first = self.rows()[VIDEO]
        self.assertEqual((first['state'], first['source'], first['media_kind']), ('ready', 'sync', 'video'))

        reopened = self.open_queue(self.base, ACCOUNT)
        # Once cached, the job must be usable even if the original can no longer be resolved.
        self.upstream.side_effect = AssertionError('original video is unavailable')
        self.transport.side_effect = AssertionError('remote media is unavailable')
        self.publish(VIDEO)
        importlib.reload(sync_cache).drain(self.base, ACCOUNT, reopened)
        self.wait_until_idle(reopened)
        rows = self.rows(reopened)
        self.assertEqual(set(rows), {VIDEO})
        row = rows[VIDEO]
        self.assertEqual((row['state'], row['source'], row['media_kind'], row['desc']),
                         ('ready', 'sync', 'video', item(VIDEO)['desc']))
        url = urlsplit(row['media']['url'])
        self.assertEqual((url.scheme, url.hostname, url.port), ('http', '127.0.0.1', PORT))
        self.assertTrue(url.path.startswith(downloads.MEDIA_PREFIX))
        handler = Mock(headers=Message(), wfile=BytesIO())
        handler.headers['Range'] = 'bytes=4-11'
        reopened.serve(handler, url.path)
        handler.send_response.assert_called_once_with(206)
        handler.send_header.assert_any_call('Content-Range', f'bytes 4-11/{len(CLIP)}')
        self.assertEqual(handler.wfile.getvalue(), CLIP[4:12])

        path = self.base / 'downloads' / '视频' / VIDEO / 'video.mp4'
        path.write_bytes(CLIP[:-1] + b'!')
        handler = Mock(headers=Message(), wfile=BytesIO())
        reopened.serve(handler, url.path)
        handler.send_response.assert_called_once_with(404)
        self.assertEqual(handler.wfile.getvalue(), b'')
        self.upstream.assert_called_once_with(VIDEO)
        self.transport.assert_called_once_with(REMOTE)

    def test_manual_add_promotes_a_cached_video_without_downloading_again(self):
        self.assertEqual(self.queue.enqueue_sync([item(VIDEO)]), 1)
        self.wait_until_idle(self.queue)
        before = self.rows()[VIDEO]
        self.assertEqual((before['source'], before['state']), ('sync', 'ready'))

        self.add_manual(VIDEO, VIDEO)
        self.wait_until_idle(self.queue)
        reopened = self.open_queue(self.base, ACCOUNT)
        rows = self.rows(reopened)
        self.assertEqual(set(rows), {VIDEO})
        row = rows[VIDEO]
        self.assertEqual((row['source'], row['state'], row['bytes']), ('manual', 'ready', len(CLIP)))
        self.upstream.assert_called_once_with(VIDEO)
        self.transport.assert_called_once_with(REMOTE)

    def test_cancel_pending_sync_preserves_active_and_manual_work(self):
        started, release = threading.Event(), threading.Event()

        def blocked_resolve(aid):
            if aid == VIDEO:
                started.set()
                if not release.wait(10):
                    raise AssertionError('test did not release the active download')
            return resolve(aid)

        self.upstream.side_effect = blocked_resolve
        try:
            self.assertEqual(self.queue.enqueue_sync([item(VIDEO), item(NEXT)]), 2)
            self.assertTrue(started.wait(5), 'first sync download did not start')
            self.add_manual(MANUAL)
            before = self.rows()
            self.assertEqual((before[NEXT]['state'], before[NEXT]['source']), ('queued', 'sync'))
            self.assertEqual((before[MANUAL]['state'], before[MANUAL]['source']), ('queued', 'manual'))

            self.queue.cancel_pending_sync()
        finally:
            release.set()

        self.wait_until_idle(self.queue)
        rows = self.rows()
        self.assertEqual((rows[VIDEO]['state'], rows[VIDEO]['source']), ('ready', 'sync'))
        self.assertEqual((rows[MANUAL]['state'], rows[MANUAL]['source']), ('ready', 'manual'))
        self.assertNotIn(rows.get(NEXT, {}).get('state'), ('queued', 'downloading', 'ready'))
        self.assertEqual(self.upstream.call_args_list, [call(VIDEO), call(MANUAL)])


if __name__ == '__main__':
    unittest.main()
