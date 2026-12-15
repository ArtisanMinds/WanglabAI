import importlib.util
import json
import io
import sys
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


class LibraryGateTests(unittest.TestCase):
    build = 'a' * 40

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.receipt_path = self.directory / release.LIBRARY_RECEIPT
        checks = json.loads((release.ACCEPTANCE / 'library-gate-checks.json').read_text())
        self.receipt = {'build_hash': self.build, 'read_only': True, 'passed': True,
                        'results': [{'name': check, 'exit_code': 0} for check in checks]}

    def verify(self):
        release.verify_library_gate(self.directory, {'build_hash': self.build})

    def test_only_complete_receipt_for_this_build_is_accepted(self):
        self.receipt_path.write_text(json.dumps(self.receipt))
        self.verify()
        for updates in (
            {'build_hash': 'b' * 40}, {'passed': False},
            {'results': [entry for entry in self.receipt['results'] if entry['name'] != 'chromium-surface']},
            {'results': [*self.receipt['results'][:-1], {**self.receipt['results'][-1], 'exit_code': 1}]},
        ):
            with self.subTest(updates=updates):
                self.receipt_path.write_text(json.dumps({**self.receipt, **updates}))
                with self.assertRaisesRegex(ValueError, 'invalid or for a different build'):
                    self.verify()

    def test_complete_historical_skill_version_check_is_still_accepted(self):
        checks = [*self.receipt['results'], {'name': 'guide-skill-version', 'exit_code': 0}]
        historic = {**self.receipt, 'guide_skill_version': 8, 'results': checks}
        self.receipt_path.write_text(json.dumps(historic))
        self.verify()
        for invalid in (checks[1:], [*checks, checks[0]], [*checks[:-1], {**checks[-1], 'exit_code': 1}]):
            with self.subTest(results=invalid):
                self.receipt_path.write_text(json.dumps({**historic, 'results': invalid}))
                with self.assertRaisesRegex(ValueError, 'invalid or for a different build'):
                    self.verify()

    def test_missing_receipt_blocks_library_changes_but_allows_unrelated_changes(self):
        running = [{'Config': {'Labels': {'org.opencontainers.image.revision': 'b' * 40}}}]
        cases = (
            ('--- a/src/lib/components/library/LibraryReader.svelte\n+      open()', True),
            ('--- a/backend/open_webui/main.py\n+from open_webui.routers import library', True),
            ('--- a/src/routes/(app)/c/[id]/+page.svelte\n+const id = params.id', True),
            ('--- a/backend/open_webui/routers/dsh_web.py\n+await dispatch(run)', True),
            ('--- a/wangh/dsh/apps/web/driver.ts\n+const interval = 5;', False),
        )
        for difference, expected in cases:
            with self.subTest(difference=difference), patch.object(release, 'command_json', return_value=running), patch.object(
                release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stdout=difference)
            ):
                if expected:
                    with self.assertRaisesRegex(ValueError, 'receipt is required'):
                        self.verify()
                else:
                    self.verify()

    def test_current_release_needs_no_new_receipt(self):
        running = [{'Config': {'Labels': {'org.opencontainers.image.revision': self.build}}}]
        with patch.object(release, 'command_json', return_value=running):
            self.verify()

    def test_unknown_historical_revision_does_not_allow_unverified_candidate(self):
        running = [{'Config': {'Labels': {'org.opencontainers.image.revision': 'older-tag'}}}]
        with patch.object(release, 'command_json', return_value=running):
            with self.assertRaisesRegex(ValueError, 'receipt is required'):
                self.verify()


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



class ProviderJobActivityTests(unittest.TestCase):
    candidate = {'worker_url': 'http://dsh-worker-4:8000', 'session_id': 'session', 'job_id': 'bash-job'}
    settled = {'owner': 'session', 'jobId': 'bash-job', 'status': 'killed'}

    def native_probe(self, jobs, evidence, *, paginate=False):
        setup = r'''
const test = JSON.parse(process.argv[1]);
globalThis.WebSocket = class extends EventTarget {
    constructor() {
        super();
        queueMicrotask(() => this.dispatchEvent(new Event('open')));
    }
    send(body) {
        const request = JSON.parse(body);
        if (request.endpoint !== 'job/list' || request.payload.args.request.sessionId !== 'session') throw new Error();
        queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {data: JSON.stringify({
            streamId: request.streamId, type: 'item', value: {type: 'rows', jobs: test.jobs},
        })})));
    }
    close() {}
};
globalThis.fetch = async (url, options) => {
    if (test.evidence === null || !url.endsWith('/api/session/events')) throw new Error();
    const request = JSON.parse(options.body);
    const page = request.payload.args.request;
    if (page.address.sessionId !== 'session') throw new Error();
    const firstPage = test.paginate && page.beforeSeq === undefined;
    if (test.paginate && !firstPage && (page.beforeSeq !== 1 || page.throughSeq !== 1)) throw new Error();
    const records = firstPage ? [{event: {type: 'step/end', seq: 1}}] :
        test.evidence.map(data => ({event: {type: 'job/settled', seq: 0, data}}));
    return {ok: true, json: async () => ({rpcId: request.rpcId, result: {ok: true, value: {
        records, cursor: test.paginate ? 1 : 0, hasMore: firstPage,
    }}})};
};
'''
        return subprocess.run(
            ['node', '-e', setup + release.NATIVE_JOB_ACTIVITY,
             json.dumps({'jobs': jobs, 'evidence': evidence, 'paginate': paginate})],
            input=json.dumps({'session': [{'index': 0, 'job_id': self.candidate['job_id']}]}),
            text=True, capture_output=True, timeout=10,
        )

    def test_killed_job_missing_from_live_roster_is_finished_with_matching_evidence(self):
        result = self.native_probe([], [self.settled], paginate=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), [0])

    def test_running_and_stopping_jobs_still_block(self):
        for status in ('running', 'stopping'):
            with self.subTest(status=status):
                result = self.native_probe([{'id': 'bash-job', 'status': status}], None)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout), [])

    def test_missing_terminal_evidence_or_wrong_identity_still_blocks(self):
        for records in ([], [{**self.settled, 'owner': 'other'}], [{**self.settled, 'jobId': 'other'}],
                        [{**self.settled, 'status': 'running'}]):
            with self.subTest(records=records):
                result = self.native_probe([], records)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stdout), [])

    def test_unavailable_history_fails_the_observation(self):
        result = self.native_probe([], None)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')

    def test_invalid_live_roster_fails_the_observation(self):
        result = self.native_probe([{'status': 'running'}], [self.settled])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')

    def test_final_recheck_detects_new_unfinished_job(self):
        initial = {'recent_users': 0, 'active_runs': 0, 'unfinished_jobs': 1, 'library_jobs': 0,
                   'job_candidates': [self.candidate]}
        later = {**initial, 'unfinished_jobs': 2}
        replies = [initial, [0], *[{'running': 0} for _ in range(4)], later, [0]]
        with patch.object(release, 'command_json', side_effect=replies) as command:
            snapshot = release.observe()
        self.assertEqual(snapshot['unfinished_jobs'], 1)
        self.assertFalse(release.idle(snapshot))
        self.assertNotIn('job_candidates', snapshot)
        self.assertEqual(command.call_args_list[1].args[0][3], 'wanglabai-dsh-worker-4')


class PluginVerificationTests(unittest.TestCase):
    onlyoffice = {'name': 'onlyoffice:candidate', 'id': 'sha256:' + '3' * 64}
    plugins = {
        'languagetool': {'name': 'languagetool:candidate', 'id': 'sha256:' + '1' * 64},
        'tex': {'name': 'tex:candidate', 'id': 'sha256:' + '2' * 64},
        'host_runtime': True,
    }

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_plugin_options_only_enable_staged_host_runtime_when_requested(self):
        self.assertEqual(release.plugin_options(self.directory, {}), ({}, None))
        self.assertEqual(release.plugin_options(self.directory, {'plugins': {'host_runtime': False}}),
                         ({'host_runtime': False}, None))
        self.assertEqual(release.plugin_options(self.directory, {'plugins': {'tex': self.plugins['tex']}}),
                         ({'tex': self.plugins['tex']}, None))
        with self.assertRaisesRegex(ValueError, 'Host runtime script is missing'):
            release.plugin_options(self.directory, {'plugins': self.plugins})
        path = self.directory / 'stage' / 'host-runtime.sh'
        path.parent.mkdir()
        path.touch()
        self.assertEqual(release.plugin_options(self.directory, {'plugins': self.plugins}), (self.plugins, path))
        for invalid in (None, {'host_runtime': 'true'}, {'tex': {'name': 'tex:candidate', 'id': 'tag'}}, {'other': self.plugins['tex']}):
            with self.subTest(plugins=invalid), self.assertRaises(ValueError):
                release.plugin_options(self.directory, {'plugins': invalid})

    def test_plugin_image_tags_must_match_canonical_compose(self):
        app_images = {'webui': {'name': 'webui:candidate'}, 'worker': {'name': 'worker:candidate'}}
        compose = self.directory / 'compose.json'
        config = {
            'webui': {'image': app_images['webui']['name'], 'environment': {'LIBRARY_TEX_IMAGE': self.plugins['tex']['name']}},
            'library-languagetool': {'image': self.plugins['languagetool']['name']},
            **{f'dsh-worker-{index}': {'image': app_images['worker']['name']} for index in range(1, 5)},
        }
        record = {'images': app_images, 'plugins': self.plugins}
        compose.write_text(json.dumps({'services': config}))
        release.verify_compose_images(compose, record)
        record['build_hash'] = 'candidate'
        config['webui']['environment']['DEPLOYMENT_ID'] = 'previous'
        compose.write_text(json.dumps({'services': config}))
        with self.assertRaisesRegex(ValueError, 'DEPLOYMENT_ID'):
            release.verify_compose_images(compose, record)
        config['webui']['environment']['DEPLOYMENT_ID'] = record['build_hash']
        config['webui']['environment']['LIBRARY_TEX_IMAGE'] = 'tex:older'
        compose.write_text(json.dumps({'services': config}))
        with self.assertRaisesRegex(ValueError, 'LIBRARY_TEX_IMAGE'):
            release.verify_compose_images(compose, record)
        config['library-languagetool']['image'] = 'languagetool:older'
        compose.write_text(json.dumps({'services': config}))
        with self.assertRaisesRegex(ValueError, 'library-languagetool'):
            release.verify_compose_images(compose, record)

    def test_pre_cutover_requires_pinned_plugin_image_ids(self):
        good = [[{'Id': self.plugins[name]['id']}] for name in ('languagetool', 'tex')]
        with patch.object(release, 'command_json', side_effect=good) as inspect:
            release.verify_images({'images': {}, 'plugins': self.plugins})
        self.assertEqual([call.args[0][-1] for call in inspect.call_args_list], ['languagetool:candidate', 'tex:candidate'])
        with patch.object(release, 'command_json', side_effect=[good[0], [{'Id': 'unexpected'}]]):
            with self.assertRaisesRegex(ValueError, 'Pinned tex image changed'):
                release.verify_images({'images': {}, 'plugins': self.plugins})

    def test_running_languagetool_health_and_tex_reference_and_id_are_verified(self):
        languagetool = {'Image': self.plugins['languagetool']['id'], 'State': {'Health': {'Status': 'healthy'}}}
        webui = {'Config': {'Env': ['LIBRARY_TEX_IMAGE=tex:candidate']}}
        tex = {'Id': self.plugins['tex']['id']}
        with patch.object(release, 'command_json', side_effect=[[languagetool], [webui], [tex]]):
            self.assertEqual(release.verify_plugin_deployment(self.plugins), {
                'languagetool': {**self.plugins['languagetool'], 'health': 'healthy'},
                'tex': self.plugins['tex'], 'host_runtime': 'activated',
            })
        for replies, message in (
            ([[{**languagetool, 'Image': 'unexpected'}]], 'Running LanguageTool image'),
            ([[{**languagetool, 'State': {}}]], 'LanguageTool is unhealthy'),
            ([[languagetool], [{'Config': {'Env': ['LIBRARY_TEX_IMAGE=tex:older']}}]], 'Running WebUI LIBRARY_TEX_IMAGE'),
            ([[languagetool], [webui], [{'Id': 'unexpected'}]], 'TeX image differs'),
        ):
            with self.subTest(message=message), patch.object(release, 'command_json', side_effect=replies):
                with self.assertRaisesRegex(ValueError, message):
                    release.verify_plugin_deployment(self.plugins)

    def test_onlyoffice_requires_the_pinned_image_and_healthy_compose_service(self):
        plugins = {'onlyoffice': self.onlyoffice}
        self.assertEqual(release.plugin_options(self.directory, {'plugins': plugins}), (plugins, None))
        images = {'webui': {'name': 'webui:candidate'}, 'worker': {'name': 'worker:candidate'}}
        services = {
            'webui': {'image': images['webui']['name']},
            'onlyoffice': {'image': 'onlyoffice:older'},
            **{f'dsh-worker-{index}': {'image': images['worker']['name']} for index in range(1, 5)},
        }
        compose = self.directory / 'compose.json'
        compose.write_text(json.dumps({'services': services}))
        with self.assertRaisesRegex(ValueError, 'Canonical Compose image for onlyoffice'):
            release.verify_compose_images(compose, {'images': images, 'plugins': plugins})
        services['onlyoffice']['image'] = self.onlyoffice['name']
        compose.write_text(json.dumps({'services': services}))
        release.verify_compose_images(compose, {'images': images, 'plugins': plugins})
        with patch.object(release, 'command_json', return_value=[{'Id': 'unexpected'}]):
            with self.assertRaisesRegex(ValueError, 'Pinned onlyoffice image changed'):
                release.verify_images({'images': {}, 'plugins': plugins})
        running = {'Image': self.onlyoffice['id'], 'State': {'Health': {'Status': 'healthy'}}}
        with patch.object(release, 'command_json', return_value=[running]) as inspect:
            self.assertEqual(release.verify_plugin_deployment(plugins), {
                'onlyoffice': {**self.onlyoffice, 'health': 'healthy'},
            })
        inspect.assert_called_once_with(['docker', 'inspect', 'wanglabai-onlyoffice'])
        running['State']['Health']['Status'] = 'unhealthy'
        with patch.object(release, 'command_json', return_value=[running]):
            with self.assertRaisesRegex(ValueError, 'ONLYOFFICE is unhealthy'):
                release.verify_plugin_deployment(plugins)


class DshRemoteAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.record = {'images': {'worker': {'id': 'sha256:' + '1' * 64}, 'webui': {'id': 'sha256:' + '2' * 64}}}
        self.worker = {
            'officeKit/generation': [[], []],
            'officeKit/render': [['path', 'scope'], ['path', 'priority', 'scope']],
            'job/list': [['request'], ['request']],
            'fileUploads/upload': [['agentId', 'request'], ['agentId', 'request']],
            'credentials/private': [[], []],
        }
        self.webui = {
            'methods': {
                'officeKit/generation': [[], []],
                'officeKit/render': [['path', 'scope'], ['path', 'priority', 'scope']],
                'officeToPdf/generation': [[], []],
                'officeToPdf/render': [['path', 'scope'], ['path', 'priority', 'scope']],
            },
            'grants': ['officeKit/generation', 'officeKit/render', 'officeToPdf/generation', 'officeToPdf/render',
                       'job/list', 'fileUploads/upload'],
        }

    def test_compares_pinned_images_and_accepts_current_office_with_legacy_aliases(self):
        self.worker['officeKit/render'][1].reverse()
        with patch.object(release, 'command_json', side_effect=[self.worker, self.webui]) as probe:
            release.verify_dsh_remote_admission(self.record)
        run = ['docker', 'run', '--rm', '--read-only', '--network', 'none', '--pull', 'never']
        self.assertEqual([entry.args[0] for entry in probe.call_args_list], [
            run + ['--entrypoint', 'node', '--workdir', '/opt/dsh-runtime', self.record['images']['worker']['id'],
                   '--input-type=module', '-e', release.WORKER_REMOTE_SIGNATURES],
            run + ['--entrypoint', 'python3', '--workdir', '/app/backend', self.record['images']['webui']['id'],
                   '-c', release.WEBUI_REMOTE_ADMISSION],
        ])

    def test_rejects_legacy_only_webui_when_the_worker_uses_office_kit(self):
        for name in ('officeKit/generation', 'officeKit/render'):
            self.webui['methods'].pop(name)
            self.webui['grants'].remove(name)
        with patch.object(release, 'command_json', side_effect=[self.worker, self.webui]):
            with self.assertRaisesRegex(ValueError, r'officeKit/generation.*officeKit/render'):
                release.verify_dsh_remote_admission(self.record)

    def test_rejects_argument_drift_and_missing_stream_or_upload_contract(self):
        self.worker['officeKit/render'][0].append('priority')
        del self.worker['job/list']
        self.worker['fileUploads/upload'] = None
        with patch.object(release, 'command_json', side_effect=[self.worker, self.webui]):
            with self.assertRaisesRegex(ValueError, r'fileUploads/upload.*job/list.*officeKit/render arguments differ'):
                release.verify_dsh_remote_admission(self.record)


class CutoverTests(unittest.TestCase):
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
        self.verify_dsh_remote = self.stack.enter_context(patch.object(release, 'verify_dsh_remote_admission'))
        self.verify_library_gate = self.stack.enter_context(patch.object(release, 'verify_library_gate'))
        self.verify_compose_images = self.stack.enter_context(patch.object(release, 'verify_compose_images'))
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

    def test_applied_migration_prevents_automatic_image_rollback(self):
        self.record['migration']['previous_revision'] = '9ca46d85ab30'
        self.save_record()
        self.run.side_effect = [None, subprocess.CalledProcessError(1, 'compose')]
        with patch.object(release, 'production_schema_revision', return_value='6fb30472e195'):
            with self.assertRaises(subprocess.CalledProcessError):
                release.main()
        self.assertEqual(self.run.call_count, 2)
        self.copyfile.assert_not_called()
        self.assertEqual(self.status()['rollback'], 'schema_changed')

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

    def test_missing_library_receipt_never_starts_idle_wait_or_deployment(self):
        self.verify_library_gate.side_effect = ValueError('Library release gate receipt is required')
        with self.assertRaisesRegex(ValueError, 'receipt is required'):
            release.main()
        self.observe.assert_not_called()
        self.run.assert_not_called()

    def test_library_receipt_is_checked_again_before_deployment(self):
        self.verify_library_gate.side_effect = [None, ValueError('Library release gate receipt is required')]
        with self.assertRaisesRegex(ValueError, 'receipt is required'):
            release.main()
        self.assertEqual(self.verify_library_gate.call_count, 2)
        self.run.assert_not_called()

    def stage_plugins(self, *, old_languagetool=True):
        self.record.pop('migration')
        self.record['plugins'] = PluginVerificationTests.plugins
        self.save_record()
        path = self.directory / 'stage' / 'host-runtime.sh'
        path.parent.mkdir()
        path.touch()
        old_services = {'library-languagetool': {'image': 'languagetool:older'}} if old_languagetool else {}
        (self.directory / 'compose.previous.json').write_text(json.dumps({'services': old_services}))
        return path

    def test_plugins_activate_only_after_final_idle_and_languagetool_joins_app(self):
        host_script = self.stage_plugins()
        self.observe.side_effect = [self.observe.return_value] * 3 + [{**self.observe.return_value, 'active_runs': 1}] + [self.observe.return_value] * 4
        verified = {'host_runtime': 'activated'}

        def run(command, **_kwargs):
            self.assertEqual(self.observe.call_count, 8)

        self.run.side_effect = run
        with patch.object(release, 'verify_plugin_deployment', return_value=verified) as verify:
            release.main()
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args_list[0].args[0], ['bash', str(host_script), 'activate'])
        self.assertEqual(self.run.call_args_list[0].kwargs['timeout'], 600)
        self.assertEqual(self.run.call_args_list[0].kwargs['cwd'], self.directory)
        command = self.run.call_args_list[1].args[0]
        self.assertIn('--no-deps', command)
        self.assertEqual(command[-6:], [*release.APP_SERVICES, 'library-languagetool'])
        verify.assert_called_once_with(self.record['plugins'])
        self.assertEqual(self.status()['plugins'], verified)
        self.assertEqual(json.loads((self.directory / 'release.json').read_text())['verification']['production_plugins'], verified)

    def test_failed_host_activation_still_restores_compose_if_host_rollback_fails(self):
        host_script = self.stage_plugins()
        self.run.side_effect = [subprocess.CalledProcessError(1, 'activate'), subprocess.TimeoutExpired('rollback', 600), None]
        with self.assertRaises(subprocess.CalledProcessError):
            release.main()
        self.assertEqual(self.run.call_args_list[1].args[0], ['bash', str(host_script), 'rollback'])
        self.assertEqual(self.run.call_args_list[-1].args[0][-6:], [*release.APP_SERVICES, 'library-languagetool'])
        self.copyfile.assert_called_once()
        self.verify_deployment.assert_not_called()
        self.assertEqual(self.status()['stage'], 'host_runtime')
        self.assertEqual(self.status()['host_runtime_rollback'], 'TimeoutExpired')
        self.assertEqual(self.status()['rollback'], 'healthy')

    def test_failed_plugin_verification_rolls_back_host_and_new_languagetool(self):
        self.stage_plugins(old_languagetool=False)
        self.run.side_effect = [None, None, None, None, subprocess.TimeoutExpired('compose', 240)]
        with patch.object(release, 'verify_plugin_deployment', side_effect=ValueError('Invalid image')):
            with self.assertRaisesRegex(ValueError, 'Invalid image'):
                release.main()
        commands = [call.args[0] for call in self.run.call_args_list]
        self.assertEqual(commands[2][-1], 'rollback')
        self.assertEqual(commands[3][-4:], ['rm', '-f', '-s', 'library-languagetool'])
        self.assertEqual(commands[4][-5:], list(release.APP_SERVICES))
        self.assertEqual(self.status()['stage'], 'verification')
        self.assertEqual(self.status()['host_runtime_rollback'], 'restored')
        self.assertEqual(self.status()['rollback'], 'TimeoutExpired')
        self.assertEqual(json.loads((self.directory / 'release.json').read_text())['state'], 'ready')

    def test_existing_onlyoffice_switches_and_rolls_back_in_the_app_window(self):
        self.record.pop('migration')
        self.record['plugins'] = {'onlyoffice': PluginVerificationTests.onlyoffice}
        self.save_record()
        previous = self.directory / 'compose.previous.json'
        previous.write_text(json.dumps({'services': {'onlyoffice': {'image': 'onlyoffice:older'}}}))
        with patch.object(release, 'verify_plugin_deployment', side_effect=ValueError('ONLYOFFICE is unhealthy')):
            with self.assertRaisesRegex(ValueError, 'ONLYOFFICE is unhealthy'):
                release.main()
        self.assertEqual(self.observe.call_count, 4)
        self.assertEqual(self.run.call_count, 2)
        for call in self.run.call_args_list:
            self.assertIn('--no-deps', call.args[0])
            self.assertEqual(call.args[0][-6:], [*release.APP_SERVICES, 'onlyoffice'])
        self.copyfile.assert_called_once()
        self.assertEqual(self.status()['rollback'], 'healthy')

    def test_release_without_plugins_or_migration_targets_only_app(self):
        self.record.pop('migration')
        self.save_record()
        release.main()
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][-5:], list(release.APP_SERVICES))
        self.copyfile.assert_not_called()
        self.assertNotIn('plugins', self.status())
        self.verify_dsh_remote.assert_called_once()

    def test_remote_mismatch_stops_before_idle_observation_or_deployment(self):
        self.verify_dsh_remote.side_effect = ValueError('DSH Remote mismatch')
        with self.assertRaisesRegex(ValueError, 'DSH Remote mismatch'):
            release.main()
        self.verify_images.assert_called_once_with(self.record)
        self.observe.assert_not_called()
        self.run.assert_not_called()

    def test_once_observes_without_probing_release_images(self):
        with patch('sys.argv', [*sys.argv, '--once']):
            release.main()
        self.observe.assert_called_once_with(conversations_only=False)
        self.verify_images.assert_not_called()
        self.verify_dsh_remote.assert_not_called()

    def test_webui_only_release_keeps_worker_idle_checks_and_protects_rollback(self):
        self.record.pop('migration')
        self.save_record()
        self.verify_deployment.side_effect = AssertionError('wrong image')
        with patch('sys.argv', [*sys.argv, '--webui-only']):
            with self.assertRaisesRegex(AssertionError, 'wrong image'):
                release.main()
        self.assertEqual(self.observe.call_count, 4)
        self.verify_images.assert_called()
        self.verify_compose_images.assert_called()
        for invocation in self.run.call_args_list:
            self.assertEqual(invocation.args[0][-5:], ['--no-deps', '--wait', '--wait-timeout', '180', 'webui'])
        self.assertEqual(self.run.call_count, 2)
        self.copyfile.assert_called_once()
        self.assertEqual(self.status()['rollback'], 'healthy')


if __name__ == '__main__':
    unittest.main()
