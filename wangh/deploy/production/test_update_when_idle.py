import importlib.util
import json
import io
import urllib.error
import subprocess
import tempfile
from contextlib import ExitStack
from unittest.mock import patch
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('idle_release', Path(__file__).with_name('update-when-idle.py'))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class IdleReleaseTests(unittest.TestCase):
    def snapshot(self):
        return {'recent_users': 0, 'active_runs': 0, 'unfinished_jobs': 0, 'library_jobs': 0, 'workers': [0, 0, 0, 0]}

    def test_all_checks_are_required(self):
        self.assertTrue(release.idle(self.snapshot()))
        for key in self.snapshot():
            value = self.snapshot()
            del value[key]
            self.assertFalse(release.idle(value))

    def test_any_activity_blocks_deployment(self):
        for key in ('recent_users', 'active_runs', 'unfinished_jobs', 'library_jobs'):
            value = self.snapshot()
            value[key] = 1
            self.assertFalse(release.idle(value))
        for worker in range(4):
            value = self.snapshot()
            value['workers'][worker] = 1
            self.assertFalse(release.idle(value))

    def test_missing_or_invalid_worker_responses_are_not_idle(self):
        for workers in ([], [0, 0, 0], [0, 0, 0, None], [0, 0, 0, False]):
            self.assertFalse(release.idle({**self.snapshot(), 'workers': workers}))

    def test_conversation_idle_allows_browsing_users(self):
        snapshot = {**self.snapshot(), 'recent_users': 10}
        self.assertFalse(release.idle(snapshot))
        self.assertTrue(release.idle(snapshot, conversations_only=True))

    def test_conversation_idle_still_requires_complete_runtime_checks(self):
        snapshot = {**self.snapshot(), 'recent_users': 10}
        for key in ('active_runs', 'unfinished_jobs', 'library_jobs'):
            for value in (1, None, False):
                self.assertFalse(release.idle({**snapshot, key: value}, conversations_only=True))
            missing = dict(snapshot)
            del missing[key]
            self.assertFalse(release.idle(missing, conversations_only=True))
        for workers in ([], [0, 0, 0], [0, 0, 0, None], [0, 0, 0, False], [0, 0, 1, 0]):
            self.assertFalse(release.idle({**snapshot, 'workers': workers}, conversations_only=True))


class NativeActivityTests(unittest.TestCase):
    def probe(self, replies):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (directory / 'gateway-auth.json').write_text(json.dumps({'cookie': 'fixture-cookie'}))
        stack.enter_context(patch.dict('os.environ', {'DSH_HOME': str(directory)}))
        output = stack.enter_context(patch('sys.stdout', new_callable=io.StringIO))
        calls = stack.enter_context(patch('urllib.request.urlopen', side_effect=replies))
        return calls, output

    def reply(self, items):
        return io.StringIO(json.dumps({'rpcId': 'release-idle-check', 'result': {'ok': True, 'value': {'items': items}}}))

    def test_stale_auth_file_falls_back_only_when_new_endpoint_is_missing(self):
        calls, output = self.probe([urllib.error.HTTPError('fixture', 404, 'not found', {}, None), self.reply([{'running': False}])])
        exec(release.NATIVE_ACTIVITY, {})
        self.assertEqual([call.args[0].full_url for call in calls.call_args_list],
                         ['http://127.0.0.1:8765/api/session/list', 'http://127.0.0.1:8765/api/session.list'])
        self.assertEqual(json.loads(calls.call_args_list[1].args[0].data)['payload'], {})
        self.assertEqual(json.loads(output.getvalue()), {'running': 0})

    def test_current_runtime_uses_named_arguments_and_preserves_activity(self):
        calls, output = self.probe([self.reply([{'running': True}, {'running': False}])])
        exec(release.NATIVE_ACTIVITY, {})
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(json.loads(calls.call_args.args[0].data)['payload'], {'args': {'request': {}}})
        self.assertEqual(json.loads(output.getvalue()), {'running': 1})

    def test_auth_failure_never_falls_back_or_reports_idle(self):
        calls, output = self.probe([urllib.error.HTTPError('fixture', 401, 'unauthorized', {}, None)])
        with self.assertRaises(urllib.error.HTTPError):
            exec(release.NATIVE_ACTIVITY, {})
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(output.getvalue(), '')

    def test_failed_legacy_probe_never_reports_idle(self):
        calls, output = self.probe([urllib.error.HTTPError('fixture', 404, 'not found', {}, None), TimeoutError()])
        with self.assertRaises(TimeoutError):
            exec(release.NATIVE_ACTIVITY, {})
        self.assertEqual(output.getvalue(), '')


class MigrationCutoverTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for name in ('backup.complete', 'cutover.py', 'compose.previous.json', 'compose.release.json'):
            (self.directory / name).write_text('fixture')
        self.record = {
            'state': 'ready', 'deployment_authorized': True,
            'verification': {'image_smokes_passed': True},
            'migration': {
                'backup_complete': str(self.directory / 'backup.complete'),
                'pre_deploy_script': str(self.directory / 'cutover.py'),
            },
        }
        self.save_record()
        self.stack.enter_context(patch('sys.argv', ['update-when-idle.py', str(self.directory),
                                                   '--env-file', str(self.directory / '.env')]))
        self.stack.enter_context(patch.object(release.time, 'sleep'))
        self.stack.enter_context(patch('builtins.print'))
        self.observe = self.stack.enter_context(patch.object(release, 'observe', return_value={
            'recent_users': 0, 'active_runs': 0, 'unfinished_jobs': 0, 'library_jobs': 0, 'workers': [0, 0, 0, 0],
        }))
        self.verify_images = self.stack.enter_context(patch.object(release, 'verify_images'))
        self.verify_deployment = self.stack.enter_context(patch.object(release, 'verify_deployment', return_value={'version': 'candidate'}))
        self.run = self.stack.enter_context(patch.object(release.subprocess, 'run'))
        self.copyfile = self.stack.enter_context(patch.object(release.shutil, 'copyfile'))

    def save_record(self):
        (self.directory / 'release.json').write_text(json.dumps(self.record))

    def status(self):
        return json.loads((self.directory / 'idle-update-status.json').read_text())

    def assert_rollback(self):
        command = self.run.call_args_list[-1].args[0]
        canonical = str(Path(release.__file__).with_name('compose.json').resolve())
        self.assertIn(canonical, command)
        self.copyfile.assert_called_once_with(self.directory / 'compose.previous.json', Path(canonical))
        self.assertIn('--wait', command)
        self.assertEqual(command[-5:], ['dsh-worker-1', 'dsh-worker-2', 'dsh-worker-3', 'dsh-worker-4', 'webui'])
        self.assertEqual(self.status()['state'], 'deployment_failed')
        self.assertEqual(self.status()['rollback'], 'healthy')
        self.assertEqual(json.loads((self.directory / 'release.json').read_text())['state'], 'ready')

    def test_prehook_failure_restores_previous_compose_without_starting_candidate(self):
        self.run.side_effect = [subprocess.CalledProcessError(1, 'cutover'), None]
        with self.assertRaises(subprocess.CalledProcessError):
            release.main()
        self.assertEqual(self.observe.call_count, 4)
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args_list[0].args[0], ['python3', str(self.directory / 'cutover.py')])
        self.assertEqual(self.run.call_args_list[0].kwargs['timeout'], 600)
        self.assert_rollback()
        self.verify_deployment.assert_not_called()

    def test_compose_failure_restores_previous_compose(self):
        self.run.side_effect = [None, subprocess.CalledProcessError(1, 'compose'), None]
        with self.assertRaises(subprocess.CalledProcessError):
            release.main()
        self.assertEqual(self.run.call_count, 3)
        self.assertIn(str(Path(release.__file__).with_name('compose.json').resolve()), self.run.call_args_list[1].args[0])
        self.assert_rollback()
        self.verify_deployment.assert_not_called()

    def test_health_verification_failure_restores_previous_compose(self):
        self.verify_deployment.side_effect = AssertionError('wrong image')
        with self.assertRaises(AssertionError):
            release.main()
        self.assertEqual(self.run.call_count, 3)
        self.assert_rollback()

    def test_rollback_failure_is_recorded_without_marking_deployed(self):
        self.run.side_effect = [subprocess.CalledProcessError(1, 'cutover'), subprocess.TimeoutExpired('rollback', 240)]
        with self.assertRaises(subprocess.CalledProcessError):
            release.main()
        self.assertEqual(self.status()['rollback'], 'TimeoutExpired')
        self.assertEqual(self.status()['error'], 'CalledProcessError')
        self.assertEqual(json.loads((self.directory / 'release.json').read_text())['state'], 'ready')

    def test_incomplete_candidate_never_starts_hook_or_compose(self):
        for field, value in [('state', 'building'), ('deployment_authorized', False), ('verification', {'image_smokes_passed': False})]:
            with self.subTest(field=field):
                previous = self.record[field]
                self.record[field] = value
                self.save_record()
                with self.assertRaises(AssertionError):
                    release.main()
                self.record[field] = previous
        self.run.assert_not_called()
        self.observe.assert_not_called()
        self.verify_images.assert_not_called()

    def test_missing_migration_prerequisite_never_starts_hook_or_compose(self):
        for name in ('backup.complete', 'cutover.py', 'compose.previous.json'):
            with self.subTest(name=name):
                path = self.directory / name
                path.unlink()
                with self.assertRaises(AssertionError):
                    release.main()
                path.write_text('fixture')
        self.run.assert_not_called()
        self.observe.assert_not_called()

    def test_success_marks_deployed_only_after_health_verification(self):
        def verify(record):
            self.assertEqual(json.loads((self.directory / 'release.json').read_text())['state'], 'ready')
            self.assertEqual(self.run.call_count, 2)
            return {'version': 'candidate'}
        self.verify_deployment.side_effect = verify
        release.main()
        self.assertEqual(self.status()['state'], 'deployed')
        self.assertTrue(json.loads((self.directory / 'release.json').read_text())['deployed'])
        command = self.run.call_args_list[-1].args[0]
        self.assertIn(str(Path(release.__file__).with_name('compose.json').resolve()), command)
        self.assertNotIn(str(self.directory / 'compose.release.json'), command)
        self.assertIn('--no-deps', command)
        self.copyfile.assert_not_called()


if __name__ == '__main__':
    unittest.main()
