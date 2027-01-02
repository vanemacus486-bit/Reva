"""Account-scoped recycle checks, using real local ledgers and no external requests."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from reva import ledger, playback, recycle_check as recycle
from reva.accounts import atomic_json, operation_lock

ACCOUNT = 'a' * 32
MEDIA = 'https://fixture.douyinvod.com/video.webm'
AUTO = {'src': 'play', 'reason': 'status_delete', 'ts': 10}


class RecycleCheckTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.data = home / 'accounts' / ACCOUNT / 'douyin_data'
        self.data.mkdir(parents=True)
        self.path = self.data / 'recycle.json'
        self.history = self.data / recycle.HISTORY
        stack.enter_context(patch.multiple(recycle, DATA=self.data, HOME=home, ACCOUNT=ACCOUNT,
                                           _job=None, FRAME_TIMEOUT=1.5))
        stack.enter_context(patch.object(playback, 'TEMPLATE', self.data / 'missing-template.json'))
        stack.enter_context(patch.object(playback, 'RECYCLE', self.path))
        self.build = stack.enter_context(patch.object(recycle, '_build'))
        self.fetch = Mock()
        self.auth = stack.enter_context(patch.object(playback, '_auth', return_value=(self.fetch, None)))
        stack.enter_context(patch.object(playback, 'detail_request', return_value=('offline', Mock())))
        stack.enter_context(patch.object(playback, 'pick_playable', side_effect=lambda urls, **_: urls[0]))
        stack.enter_context(patch.object(playback, '_cache', OrderedDict()))
        self.video = {'width': 320, 'height': 240, 'duration': 1000, 'play_addr': {'url_list': [MEDIA]}}
        self.fetch._fetch.return_value = ({'aweme_detail': {'video': self.video}}, None)
        self.addCleanup(self.finish_if_running)

    def seed(self, entries, fav, like=()):
        atomic_json(self.path, entries)
        for source, ids in [('favorites', fav), ('likes', like)]:
            atomic_json(self.data / f'{source}.json', [{'aweme_id': aid, 'desc': f'作品 {aid}'} for aid in ids])

    def dispatch(self, action, **args):
        state, code = recycle.dispatch({'account': ACCOUNT, 'action': action, **args})
        self.assertEqual(code, 200, state)
        return state

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.dispatch('status')
            if predicate(state):
                return state
            time.sleep(.01)
        self.fail(f'状态未到达，最后状态为 {state}')

    def complete(self):
        return self.wait(lambda s: s['state'] in {'complete', 'failed', 'refresh_failed'})

    def finish_if_running(self):
        if recycle._job and recycle._job.state in {'running', 'rebuilding'}:
            self.complete()

    def record(self):
        return self.dispatch('history')['records'][0]

    def confirm(self, state, decoded):
        return self.dispatch('confirm', id=state['id'], ticket=state['candidate']['ticket'], decoded=decoded)

    def test_actual_video_and_live_response_restore_to_both_sources(self):
        live = {'video': {'duration': 0}, 'images': [
            {'url_list': ['https://fixture.douyinpic.com/cover.png'], 'video': self.video}]}
        self.fetch._fetch.side_effect = [({'aweme_detail': data}, None) for data in [{'video': self.video}, live]]
        self.seed({'1001': AUTO, '1002': AUTO, '1003': {'src': 'library', 'reason': 'manual'},
                   '1004': {'reason': 'manual'}, '1005': {'reason': 'status_delete'}},
                  ['1001', '1002', '1003', '1004', '1005'], ['1001', '1003'])
        original = [(self.data / f'{kind}.json').read_bytes() for kind in ('favorites', 'likes')]
        self.dispatch('start')
        for aid in ('1001', '1002'):
            state = self.wait(lambda s: s['candidate'])
            self.assertEqual((state['candidate']['id'], state['candidate']['url']), (aid, MEDIA))
            self.assertIn(aid, json.loads(self.path.read_bytes()))
            self.assertIsNotNone(self.confirm(state, 1)['candidate'])
            self.assertIsNone(self.confirm(state, True)['candidate'])
        self.assertEqual(self.complete()['restored'], 2)
        self.assertEqual(set(json.loads(self.path.read_bytes())), {'1003', '1004', '1005'})
        self.assertEqual(original, [(self.data / f'{kind}.json').read_bytes() for kind in ('favorites', 'likes')])
        self.assertEqual(self.fetch._fetch.call_count, 2)
        self.build.assert_called_once()
        recycle._job = None
        records = {row['id']: row for row in self.dispatch('history')['records']}
        self.assertEqual(records['1001']['sources'], ['fav', 'like'])
        self.assertEqual(records['1001']['title'], '作品 1001')
        self.assertTrue(records['1001']['at'].endswith('+00:00'))
        self.assertEqual((records['1001']['before'], records['1001']['after']), ('bin', 'original'))
        self.assertEqual([records[aid]['result'] for aid in ('1003', '1004', '1005')], ['manual', 'manual', 'invalid'])
        self.assertNotIn(MEDIA, self.history.read_text('utf-8'))
        self.assertEqual(self.dispatch('status')['state'], 'complete')

    def test_missing_login_does_not_touch_ledger_or_network(self):
        self.auth.side_effect = FileNotFoundError()
        self.seed({'1001': AUTO}, ['1001'])
        original = self.path.read_bytes()
        self.dispatch('start')
        self.assertEqual(self.complete()['restored'], 0)
        self.assertEqual(self.record()['result'], 'login')
        self.assertEqual(self.path.read_bytes(), original)
        self.fetch._fetch.assert_not_called()
        self.build.assert_not_called()

    def test_offline_and_expired_login_and_unsupported_media_are_kept(self):
        from douyin_like_http import TemplateExpired
        image = {'video': {'duration': 0}, 'images': [{'url_list': ['https://fixture.douyinpic.com/cover.png']}]}
        self.fetch._fetch.side_effect = [(None, 'offline'), TemplateExpired('redacted'),
                                         ({'aweme_detail': image}, None),
                                         ({'filter_detail': {'filter_reason': 'status_delete'}}, None), ({}, None)]
        self.seed(dict.fromkeys(map(str, range(1001, 1006)), AUTO), map(str, range(1001, 1006)))
        original = self.path.read_bytes()
        self.dispatch('start')
        self.assertEqual(self.complete()['restored'], 0)
        self.assertEqual([row['result'] for row in reversed(self.dispatch('history')['records'])],
                         ['network', 'login', 'unsupported', 'still_gone', 'unconfirmed'])
        self.assertEqual(self.path.read_bytes(), original)
        self.build.assert_not_called()

    def test_cached_playable_result_cannot_restore_when_online_request_fails(self):
        self.seed({'1001': AUTO}, ['1001'])
        original = self.path.read_bytes()
        cached = playback.resolve('1001')
        self.assertTrue(cached['probe_ok'])
        self.fetch._fetch.return_value = (None, 'offline')
        self.assertEqual(playback.resolve('1001'), cached)
        self.fetch._fetch.assert_called_once()

        self.dispatch('start')
        state = self.complete()
        self.assertEqual((state['state'], state['restored']), ('complete', 0))
        self.assertEqual(self.fetch._fetch.call_count, 2)
        self.assertEqual(self.record()['result'], 'network')
        self.assertEqual(self.path.read_bytes(), original)
        self.build.assert_not_called()

    def test_negative_and_missing_frame_leave_original_ledger(self):
        self.seed({'1001': AUTO, '1002': AUTO}, ['1001', '1002'])
        original = self.path.read_bytes()
        self.dispatch('start')
        state = self.wait(lambda s: s['candidate'])
        self.dispatch('confirm', id=state['id'], ticket='wrong-ticket', decoded=True)
        self.confirm(state, False)
        self.confirm(state, True)
        self.assertEqual(self.complete()['restored'], 0)
        self.assertEqual([r['result'] for r in self.dispatch('history')['records']], ['frame_timeout', 'frame_failed'])
        self.assertEqual(self.path.read_bytes(), original)
        self.build.assert_not_called()

    def test_concurrent_start_and_changed_ledger_and_sources(self):
        self.seed({'1001': AUTO, '1002': AUTO}, ['1001', '1002'], ['1002'])
        with ThreadPoolExecutor(max_workers=6) as pool:
            starts = list(pool.map(lambda _: self.dispatch('start')['id'], range(12)))
        self.assertEqual(len(set(starts)), 1)
        state = self.wait(lambda s: s['candidate'])
        self.assertTrue(playback.record_gone('1003', 'status_delete'))
        with ledger.lock_for(self.path):
            entries = json.loads(self.path.read_bytes())
            entries['1001'] = {'reason': 'manual', 'src': 'library'}
            atomic_json(self.path, entries)
            atomic_json(self.data / 'likes.json', [])
        self.confirm(state, True)
        state = self.wait(lambda s: (s['candidate'] or {}).get('id') == '1002')
        self.confirm(state, True)
        self.assertEqual(self.complete()['restored'], 0)
        self.assertEqual(json.loads(self.path.read_bytes()), entries)
        self.assertEqual([r['result'] for r in self.dispatch('history')['records']], ['changed', 'changed'])
        self.build.assert_not_called()

    def test_sync_lock_prevents_restore_until_retry(self):
        self.seed({'1001': AUTO}, ['1001'])
        with operation_lock(recycle.HOME):
            self.dispatch('start')
            self.confirm(self.wait(lambda s: s['candidate']), True)
            self.assertEqual(self.complete()['state'], 'failed')
            self.assertEqual(json.loads(self.path.read_bytes()), {'1001': AUTO})
            self.build.assert_not_called()
        self.dispatch('start')
        self.confirm(self.wait(lambda s: s['candidate']), True)
        self.assertEqual(self.complete()['restored'], 1)
        self.assertEqual(self.record()['result'], 'restored')

    def test_refresh_failure_survives_service_restart_without_rechecking(self):
        self.seed({'1001': AUTO}, ['1001'])
        self.build.side_effect = [OSError('failed build'), None]
        self.dispatch('start')
        self.confirm(self.wait(lambda s: s['candidate']), True)
        failed = self.complete()
        self.assertEqual(failed['state'], 'refresh_failed')
        self.assertEqual(json.loads(self.path.read_bytes()), {})
        recycle._job = None
        self.assertEqual(self.dispatch('status'), failed)
        self.assertEqual(self.dispatch('start'), failed)
        self.dispatch('refresh', id=failed['id'])
        self.assertEqual(self.complete()['state'], 'complete')
        self.assertEqual(self.build.call_count, 2)
        self.fetch._fetch.assert_called_once()
        recycle._job = None
        self.assertEqual(self.dispatch('status')['state'], 'complete')
        self.assertEqual(self.record()['result'], 'restored')

    def test_failed_recycle_write_keeps_item_and_records_failure(self):
        self.seed({'1001': AUTO}, ['1001'])
        original = self.path.read_bytes()

        def write(path, data):
            if path == self.path:
                raise OSError('simulated replace failure')
            atomic_json(path, data)

        with patch.object(recycle, 'atomic_json', side_effect=write):
            self.dispatch('start')
            self.confirm(self.wait(lambda s: s['candidate']), True)
            self.assertEqual(self.complete()['state'], 'failed')
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual((self.record()['result'], self.record()['after']), ('write_failed', 'bin'))
        self.build.assert_not_called()

    def test_pending_history_is_not_reported_as_confirmed_after_restart(self):
        self.seed({'1001': AUTO}, ['1001'])
        rows = [{'id': '1001', 'result': 'restored', 'after': 'original'}]
        atomic_json(self.history, [{'id': 'interrupted', 'records': rows, 'pending': True, 'refresh_required': True}])
        self.assertEqual(self.record()['result'], 'commit_unknown')
        state = self.dispatch('status')
        self.assertEqual((state['state'], state['restored'], state['audit_warning']), ('refresh_failed', 0, True))
        self.dispatch('refresh', id=state['id'])
        self.assertEqual(self.complete()['state'], 'complete')
        self.assertEqual(json.loads(self.path.read_bytes()), {'1001': AUTO})
        self.assertEqual(self.record()['result'], 'commit_unknown')

    def test_authenticated_post_route_and_history_pagination(self):
        import play_resolve

        rows = [{'id': str(i), 'result': 'manual', 'after': 'bin'} for i in range(41)]
        atomic_json(self.history, [{'id': 'history', 'records': rows}])
        with patch.multiple(play_resolve, BASE=self.data.parent, DATA=self.data, ACCOUNT=ACCOUNT):
            server = play_resolve.BridgeHTTPServer(('127.0.0.1', 0), play_resolve.Handler, token='isolated-token')
        with server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                def post(action, token='isolated-token', account=ACCOUNT, **args):
                    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                    try:
                        conn.request('POST', '/recycle/check', json.dumps(dict(action=action, account=account, **args)),
                                     {'Content-Type': 'application/json', 'X-Bridge-Token': token})
                        response = conn.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        conn.close()

                self.assertEqual(post('start', token='wrong')[0], 401)
                self.assertEqual(post('start', account='legacy')[0], 409)
                self.assertEqual(post('confirm', id='stale')[0], 409)
                self.assertEqual(post('history', offset=-1)[0], 400)
                first, last = post('history')[1], post('history', offset=40)[1]
                self.assertEqual((len(first['records']), first['more']), (40, True))
                self.assertEqual((last['records'][0]['id'], last['more']), ('0', False))
                self.build.assert_not_called()
            finally:
                server.shutdown()
                worker.join(3)
