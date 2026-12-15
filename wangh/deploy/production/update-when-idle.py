"""Activate a pinned release after three idle observations; never infer idle on errors."""

import argparse
import fcntl
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[3]
ACCEPTANCE = ROOT / 'wangh/deploy/acceptance'
LIBRARY_RECEIPT = 'library-release-gate.json'
LIBRARY_SOURCE = (
    'src', 'static', 'backend/open_webui', 'agent-runtime', 'wangh/dsh',
    'wangh/terminals', 'wangh/open-terminal', 'wangh/runtime', 'Dockerfile',
    'wangh/deploy/production/Dockerfile.runtime',
)
LIBRARY_CHANGE = re.compile(
    r'library|pdf.reader|pdfmathtranslate|chat|conversation|dsh_web|src/routes/\(app\)/c/',
    re.IGNORECASE,
)
APP_SERVICES = ('dsh-worker-1', 'dsh-worker-2', 'dsh-worker-3', 'dsh-worker-4', 'webui')
COMPOSE_PLUGINS = {
    'languagetool': ('library-languagetool', 'LanguageTool'),
    'onlyoffice': ('onlyoffice', 'ONLYOFFICE'),
}
IMAGE_PLUGINS = ('languagetool', 'tex', 'onlyoffice')
HOST_RUNTIME_TIMEOUT = 600


DATABASE_ACTIVITY = r'''
import json, os, time
from sqlalchemy import create_engine, text
now = int(time.time())
engine = create_engine(os.environ['DATABASE_URL'], connect_args={'connect_timeout': 5})
with engine.connect() as connection:
    connection.execute(text('SET statement_timeout = 5000'))
    users = connection.execute(text('SELECT count(*) FROM "user" WHERE last_active_at >= :cutoff'), {'cutoff': now - 180}).scalar_one()
    runs = connection.execute(text("SELECT count(*) FROM agent_run WHERE status IN ('queued','leased','running','cancelling')")).scalar_one()
    jobs = connection.execute(text("""
        SELECT count(*) AS unfinished,
               coalesce(json_agg(json_build_object(
                   'worker_url', coalesce(nullif(r.config->>'harness_worker_url', ''),
                                          s.context_state->'harness'->>'worker_url'),
                   'session_id', r.harness_session_id,
                   'job_id', j.provider_job_id
               )) FILTER (WHERE j.status = 'running' AND j.provider_job_id IS NOT NULL
                            AND r.status IN ('completed', 'failed', 'cancelled')), '[]') AS candidates
        FROM agent_job j
        JOIN agent_run r ON r.id = j.run_id
        JOIN agent_session s ON s.id = j.session_id
        WHERE j.finished_at IS NULL
    """)).mappings().one()
    library_jobs = 0
    if connection.execute(text("SELECT to_regclass('library_job')")).scalar_one() is not None:
        library_jobs = connection.execute(text("SELECT count(*) FROM library_job WHERE status IN ('queued','running')")).scalar_one()
print(json.dumps({'recent_users': users, 'active_runs': runs, 'unfinished_jobs': jobs['unfinished'],
                  'library_jobs': library_jobs, 'job_candidates': jobs['candidates']}))
engine.dispose()
'''

NATIVE_ACTIVITY = r'''
import json, os, urllib.request, urllib.error
from pathlib import Path
origin = 'http://127.0.0.1:8765'
auth_path = Path(os.environ.get('DSH_HOME', '/home/user/.wangh')) / 'gateway-auth.json'
headers = {'Content-Type': 'application/json', 'Origin': origin}
if auth_path.exists():
    headers['Cookie'] = json.loads(auth_path.read_text())['cookie']
def query(method, payload):
    request = urllib.request.Request(origin + '/api/' + method, data=json.dumps({'type': 'client-request', 'rpcId': 'release-idle-check', 'method': method, 'payload': payload}).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)
try:
    body = query('session/list', {'args': {'request': {}}})
except urllib.error.HTTPError as error:
    # Old runtimes may retain a gateway auth file from a previous cutover.
    # Only a missing endpoint permits the legacy probe; failures never mean idle.
    if error.code != 404:
        raise
    body = query('session.list', {})
assert body['rpcId'] == 'release-idle-check'
assert body['result']['ok'] is True
items = body['result']['value']['items']
assert isinstance(items, list) and all(isinstance(item.get('running'), bool) for item in items)
print(json.dumps({'running': sum(item['running'] for item in items)}))
'''

NATIVE_JOB_ACTIVITY = r'''
const fs = require('node:fs');
const origin = 'http://127.0.0.1:8765';
const authFile = (process.env.DSH_HOME || '/home/user/.wangh') + '/gateway-auth.json';
const headers = {Origin: origin, 'Content-Type': 'application/json'};
const terminal = new Set(['completed', 'failed', 'killed']);
const statuses = new Set([...terminal, 'running', 'stopping']);

async function jobRows(sessionId) {
    const socket = new WebSocket('ws://127.0.0.1:8765/api/remote.mux', {headers});
    const streamId = 'release-idle-jobs';
    let timer;
    try {
        return await new Promise((resolve, reject) => {
            timer = setTimeout(reject, 5000);
            socket.addEventListener('error', reject);
            socket.addEventListener('close', reject);
            socket.addEventListener('open', () => socket.send(JSON.stringify({
                type: 'open', streamId, endpoint: 'job/list',
                payload: {args: {request: {sessionId}}},
            })));
            socket.addEventListener('message', ({data}) => {
                try {
                    const frame = JSON.parse(data);
                    const rows = frame.value?.jobs;
                    if (frame.streamId !== streamId || frame.type !== 'item' ||
                        frame.value?.type !== 'rows' || !Array.isArray(rows) ||
                        rows.some(row => typeof row?.id !== 'string' || !statuses.has(row.status))) {
                        reject();
                        return;
                    }
                    resolve(rows);
                } catch {
                    reject();
                }
            });
        });
    } finally {
        clearTimeout(timer);
        socket.close();
    }
}

async function settledJobs(sessionId, candidates) {
    const rows = await jobRows(sessionId);
    const pending = new Map(candidates.filter(({job_id}) =>
        !rows.some(row => row.id === job_id && !terminal.has(row.status))
    ).map(({job_id, index}) => [job_id, index]));
    const confirmed = [];
    const request = {address: {kind: 'session', sessionId}, maxMessages: 25};
    while (pending.size) {
        const method = 'session/events';
        const rpcId = 'release-idle-settlements';
        const response = await fetch(origin + '/api/' + method, {
            method: 'POST', headers, signal: AbortSignal.timeout(5000),
            body: JSON.stringify({type: 'client-request', method, rpcId, payload: {args: {request}}}),
        });
        if (!response.ok) throw new Error('Session events unavailable');
        const reply = await response.json();
        if (reply.rpcId !== rpcId || reply.result?.ok !== true) throw new Error('Session events unavailable');
        const {records, hasMore, cursor} = reply.result.value;
        if (!Array.isArray(records) || typeof hasMore !== 'boolean' || !Number.isSafeInteger(cursor) ||
            cursor < -1 || (request.throughSeq !== undefined && cursor !== request.throughSeq)) {
            throw new Error('Invalid session events page');
        }
        for (const {event} of records) {
            const data = event.data;
            if (event.type === 'job/settled' && data.owner === sessionId &&
                terminal.has(data.status) && pending.has(data.jobId)) {
                confirmed.push(pending.get(data.jobId));
                pending.delete(data.jobId);
            }
        }
        if (!hasMore) break;
        const beforeSeq = records[0]?.event.seq;
        if (!Number.isSafeInteger(beforeSeq) || beforeSeq >= (request.beforeSeq ?? cursor + 1)) {
            throw new Error('Session events did not advance');
        }
        request.throughSeq = cursor;
        request.beforeSeq = beforeSeq;
    }
    return confirmed;
}

async function main() {
    if (fs.existsSync(authFile)) headers.Cookie = JSON.parse(fs.readFileSync(authFile, 'utf8')).cookie;
    const sessions = JSON.parse(fs.readFileSync(0, 'utf8'));
    const confirmed = [];
    for (const [sessionId, candidates] of Object.entries(sessions)) {
        confirmed.push(...await settledJobs(sessionId, candidates));
    }
    console.log(JSON.stringify(confirmed));
}

main().catch(() => { process.exitCode = 1; });
'''


WORKER_REMOTE_SIGNATURES = r'''
import { globSync } from 'node:fs';
const signatures = Object.create(null);
for (const file of globSync('node_modules/.pnpm/*/node_modules/@deepseek-ai/*/lib/typert.remote-client.js')) {
    const { TYPERT_REMOTE } = await import('./' + file);
    for (const [name, method] of Object.entries(TYPERT_REMOTE.methods)) {
        const schema = method.input().jsonSchema;
        signatures[name] = schema ? [schema.required, Object.keys(schema.properties)] : null;
    }
}
console.log(JSON.stringify(signatures));
'''

WEBUI_REMOTE_ADMISSION = r'''
import json
from open_webui.utils.dsh_scope_wire import BROWSER_ARGUMENTS, BROWSER_METHODS, scoped_access_baseline

print(json.dumps({
    'methods': {name: [sorted(fields) for fields in BROWSER_ARGUMENTS[name]] for name in BROWSER_METHODS},
    'grants': sorted({action for grant in scoped_access_baseline(['release-check'])['grants']
                      for action in grant['actions']}),
}))
'''


def command_json(command, program=None):
    result = subprocess.run(command, input=program, text=True, capture_output=True, timeout=30, check=True)
    return json.loads(result.stdout)


def idle(snapshot, *, conversations_only=False):
    """Require idle runs, jobs and all four workers; optionally allow browsing users."""
    counters = ('active_runs', 'unfinished_jobs', 'library_jobs') + (() if conversations_only else ('recent_users',))
    return (
        all(type(snapshot.get(key)) is int and snapshot[key] == 0
            for key in counters)
        and isinstance(snapshot.get('workers'), list)
        and len(snapshot['workers']) == 4
        and all(type(value) is int and value == 0 for value in snapshot['workers'])
    )


def unfinished_jobs(snapshot, candidates):
    workers = {}
    for index, candidate in enumerate(candidates):
        worker = urlsplit(candidate['worker_url'] or '').hostname
        if worker not in APP_SERVICES[:4] or not candidate['session_id'] or not candidate['job_id']:
            continue
        sessions = workers.setdefault(worker, {})
        sessions.setdefault(candidate['session_id'], []).append({'index': index, 'job_id': candidate['job_id']})

    confirmed = set()
    for worker, sessions in workers.items():
        result = command_json(['docker', 'exec', '-i', f'wanglabai-{worker}', 'node', '-e', NATIVE_JOB_ACTIVITY],
                              json.dumps(sessions))
        eligible = {candidate['index'] for jobs in sessions.values() for candidate in jobs}
        if not isinstance(result, list) or any(type(index) is not int or index not in eligible for index in result):
            raise ValueError('Invalid worker job observation')
        confirmed.update(result)
    return snapshot['unfinished_jobs'] - len(confirmed)


def observe(*, conversations_only=False):
    snapshot = command_json(['docker', 'exec', '-i', 'wanglabai-webui', 'python3', '-'], DATABASE_ACTIVITY)
    candidates = snapshot.pop('job_candidates')
    snapshot['workers'] = []
    # Browsing users only block releases that explicitly require inactive users.
    counters = ('active_runs', 'library_jobs') + (() if conversations_only else ('recent_users',))
    if any(snapshot[key] != 0 for key in counters):
        return snapshot
    snapshot['unfinished_jobs'] = unfinished_jobs(snapshot, candidates)
    if snapshot['unfinished_jobs'] != 0:
        return snapshot
    for index in range(1, 5):
        result = command_json(['docker', 'exec', '-i', f'wanglabai-dsh-worker-{index}', 'python3', '-'], NATIVE_ACTIVITY)
        snapshot['workers'].append(result['running'])
    # A browser may have returned while the native workers were being checked.
    refreshed = command_json(['docker', 'exec', '-i', 'wanglabai-webui', 'python3', '-'], DATABASE_ACTIVITY)
    candidates = refreshed.pop('job_candidates')
    if all(refreshed[key] == 0 for key in counters):
        refreshed['unfinished_jobs'] = unfinished_jobs(refreshed, candidates)
    snapshot.update(refreshed)
    return snapshot


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(path)


def verify_images(release):
    for entry in release['images'].values():
        info = command_json(['docker', 'image', 'inspect', entry['name']])[0]
        assert info['Id'] == entry['id'], 'Pinned release image changed'
        assert info['Config']['Labels']['org.opencontainers.image.version'] == release['version']
        assert info['Config']['Labels']['org.opencontainers.image.revision'] == entry.get('build_hash', release['build_hash'])
    for plugin in IMAGE_PLUGINS:
        entry = release.get('plugins', {}).get(plugin)
        if entry:
            info = command_json(['docker', 'image', 'inspect', entry['name']])[0]
            if info['Id'] != entry['id']:
                raise ValueError(f'Pinned {plugin} image changed')


def verify_dsh_remote_admission(release):
    """Compare the pinned Worker contract with the embedded WebUI allowlist."""
    images = release['images']
    run = ['docker', 'run', '--rm', '--read-only', '--network', 'none', '--pull', 'never']
    worker = command_json(run + ['--entrypoint', 'node', '--workdir', '/opt/dsh-runtime',
        images['worker']['id'], '--input-type=module', '-e', WORKER_REMOTE_SIGNATURES])
    webui = command_json(run + ['--entrypoint', 'python3', '--workdir', '/app/backend',
        images['webui']['id'], '-c', WEBUI_REMOTE_ADMISSION])
    methods = webui['methods']
    grants = set(webui['grants'])
    current_office = {'officeKit/generation', 'officeKit/render'}
    issues = []
    if current_office & worker.keys():
        for name in sorted(current_office - (methods.keys() & grants)):
            issues.append(f'{name} is missing from WebUI browser admission')
        for old in ('officeToPdf/generation', 'officeToPdf/render'):
            methods.pop(old, None)
            grants.discard(old)
    for name in sorted(methods.keys() | grants):
        signature = worker.get(name)
        if signature is None:
            issues.append(f'{name} has no Worker named input')
        elif name in methods:
            actual = [sorted(fields) for fields in signature]
            if actual != methods[name]:
                issues.append(f'{name} arguments differ (WebUI {methods[name]}, Worker {actual})')
    if issues:
        raise ValueError('DSH Remote mismatch: ' + '; '.join(issues))


def plugin_options(directory, release):
    plugins = release.get('plugins', {})
    if not isinstance(plugins, dict) or set(plugins) - {*IMAGE_PLUGINS, 'host_runtime'}:
        raise ValueError('Invalid release plugins')
    for name in IMAGE_PLUGINS:
        if name in plugins:
            entry = plugins[name]
            if (not isinstance(entry, dict) or set(entry) != {'name', 'id'}
                    or not isinstance(entry['name'], str) or not entry['name']
                    or not isinstance(entry['id'], str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', entry['id'])):
                raise ValueError(f'Invalid release image for {name}')
    if 'host_runtime' in plugins and type(plugins['host_runtime']) is not bool:
        raise ValueError('Invalid host_runtime flag')
    host_runtime = directory / 'stage' / 'host-runtime.sh' if plugins.get('host_runtime') else None
    if host_runtime and not host_runtime.is_file():
        raise ValueError(f'Host runtime script is missing: {host_runtime}')
    return plugins, host_runtime


def library_gate_required(candidate):
    running = command_json(['docker', 'inspect', 'wanglabai-webui'])[0]
    current = (running['Config'].get('Labels') or {}).get('org.opencontainers.image.revision')
    if current == candidate:
        return False
    if not all(isinstance(value, str) and re.fullmatch(r'[a-f0-9]{40}', value) for value in (current, candidate)):
        return True
    try:
        difference = subprocess.run(
            ['git', 'diff', '--no-ext-diff', '--no-renames', '--unified=0', current, candidate, '--', *LIBRARY_SOURCE],
            cwd=ROOT, capture_output=True, text=True, timeout=30, check=True,
        ).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return True
    return any(
        LIBRARY_CHANGE.search(line) for line in difference.splitlines()
        if (line.startswith(('--- ', '+++ ')) or line.startswith(('+', '-')))
    )


def verify_library_gate(directory, release):
    path = directory / LIBRARY_RECEIPT
    if not path.is_file():
        if library_gate_required(release['build_hash']):
            raise ValueError(f'Library release gate receipt is required: {path}')
        return
    receipt = json.loads(path.read_text())
    expected_checks = set(json.loads((ACCEPTANCE / 'library-gate-checks.json').read_text()))
    results = receipt.get('results', [])
    checks = {result['name'] for result in results}
    if (receipt.get('passed') is not True
            or receipt.get('read_only') is not True
            or receipt.get('build_hash') != release['build_hash']
            or len(results) != len(checks)
            or checks not in (expected_checks, expected_checks | {'guide-skill-version'})
            or any(type(result['exit_code']) is not int or result['exit_code'] != 0 for result in results)):
        raise ValueError(f'Library release gate receipt invalid or for a different build: {path}')


def verify_compose_images(compose_path, release):
    services = json.loads(compose_path.read_text())['services']
    expected = {'webui': release['images']['webui']['name']}
    expected.update({f'dsh-worker-{index}': release['images']['worker']['name'] for index in range(1, 5)})
    plugins = release.get('plugins', {})
    for plugin, (service, _) in COMPOSE_PLUGINS.items():
        if plugin in plugins:
            expected[service] = plugins[plugin]['name']
    for service, image in expected.items():
        if services[service]['image'] != image:
            raise ValueError(f'Canonical Compose image for {service} differs from the release record')
    deployment_id = services['webui'].get('environment', {}).get('DEPLOYMENT_ID')
    if deployment_id and deployment_id != release['build_hash']:
        raise ValueError('Canonical Compose DEPLOYMENT_ID differs from the release record')
    if ('tex' in plugins
            and services['webui']['environment'].get('LIBRARY_TEX_IMAGE') != plugins['tex']['name']):
        raise ValueError('Canonical Compose LIBRARY_TEX_IMAGE differs from the release record')


def production_schema_revision():
    result = subprocess.check_output([
        'docker', 'exec', 'wanglabai-postgres', 'sh', '-c',
        'exec psql -X -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "TABLE alembic_version"',
    ], text=True, timeout=10)
    return result.strip()


def verify_deployment(release):
    for name in ['wanglabai-webui'] + [f'wanglabai-dsh-worker-{index}' for index in range(1, 5)]:
        info = command_json(['docker', 'inspect', name])[0]
        role = 'webui' if name == 'wanglabai-webui' else 'worker'
        assert info['Image'] == release['images'][role]['id']
        assert info['State']['Health']['Status'] == 'healthy'
    program = (
        "import json,urllib.request; "
        "request=urllib.request.Request('http://127.0.0.1:8080/api/version',"
        f"headers={{'X-Wanglab-Client-Build':{release['build_hash']!r}}}); "
        "print(json.dumps(json.load(urllib.request.urlopen(request,timeout=5))))"
    )
    version = command_json(['docker', 'exec', 'wanglabai-webui', 'python3', '-c', program])
    # Browser refresh fields describe static assets; deployment identity lives
    # under release, including when a patch reuses those same assets.
    version = version.get('release', version)
    assert version['version'] == release['version']
    assert version['build_hash'] == version['deployment_id'] == release['build_hash']
    return version


def verify_plugin_deployment(plugins):
    verified = {}
    for plugin, (service, title) in COMPOSE_PLUGINS.items():
        if plugin not in plugins:
            continue
        expected = plugins[plugin]
        running = command_json(['docker', 'inspect', f'wanglabai-{service}'])[0]
        if running['Image'] != expected['id']:
            raise ValueError(f'Running {title} image differs from the release record')
        if running['State'].get('Health', {}).get('Status') != 'healthy':
            raise ValueError(f'{title} is unhealthy')
        verified[plugin] = {**expected, 'health': 'healthy'}
    if 'tex' in plugins:
        expected = plugins['tex']
        running = command_json(['docker', 'inspect', 'wanglabai-webui'])[0]
        if f"LIBRARY_TEX_IMAGE={expected['name']}" not in (running['Config'].get('Env') or []):
            raise ValueError('Running WebUI LIBRARY_TEX_IMAGE differs from the release record')
        actual = command_json(['docker', 'image', 'inspect', expected['name']])[0]
        if actual['Id'] != expected['id']:
            raise ValueError('TeX image differs from the release record')
        verified['tex'] = expected
    if plugins.get('host_runtime'):
        verified['host_runtime'] = 'activated'
    return verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release_directory', type=Path)
    parser.add_argument('--env-file', required=True, type=Path)
    parser.add_argument('--once', action='store_true', help='Read activity without updating services')
    parser.add_argument('--conversations-only', action='store_true',
                        help='Wait for all conversations and jobs to finish; browsing users may remain online')
    parser.add_argument('--webui-only', action='store_true',
                        help='Replace WebUI and keep the four workers on the pinned running image')
    parser.add_argument('--idle-observations', type=int, choices=range(1, 11), default=3,
                        help='Idle observations before the final recheck; use 1 for an explicitly requested immediate update')
    args = parser.parse_args()
    if args.once:
        print(json.dumps(observe(conversations_only=args.conversations_only)))
        return
    directory = args.release_directory.resolve()
    with (directory / 'idle-update.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record = json.loads((directory / 'release.json').read_text())
        assert record['state'] == 'ready' and record['deployment_authorized'] is True
        assert record['verification']['image_smokes_passed'] is True
        compose_path = Path(__file__).with_name('compose.json').resolve()
        plugins, host_runtime = plugin_options(directory, record)
        verify_library_gate(directory, record)
        verify_compose_images(compose_path, record)
        migration = record.get('migration')
        rollback_compose = directory / 'compose.previous.json'
        if args.webui_only and (migration or plugins):
            parser.error('--webui-only requires an app release without migration or plugin updates')
        automatic_rollback = bool(args.webui_only or migration or host_runtime or set(IMAGE_PLUGINS) & plugins.keys())
        if automatic_rollback:
            assert rollback_compose.is_file(), 'Rollback Compose is missing'
        services = ['webui'] if args.webui_only else list(APP_SERVICES)
        rollback_services = services.copy()
        new_services = []
        plugin_services = [service for plugin, (service, _) in COMPOSE_PLUGINS.items() if plugin in plugins]
        if plugin_services:
            previous_services = json.loads(rollback_compose.read_text())['services']
            services.extend(plugin_services)
            rollback_services.extend(service for service in plugin_services if service in previous_services)
            new_services = [service for service in plugin_services if service not in previous_services]
        if migration:
            assert Path(migration['backup_complete']).is_file(), 'Migration backup is incomplete'
            assert Path(migration['pre_deploy_script']).is_file(), 'Migration cutover script is missing'
            migration_timeout = migration.get('timeout_seconds', 600)
            assert type(migration_timeout) is int and 1 <= migration_timeout <= 1800, 'Invalid migration timeout'
            previous_revision = migration.get('previous_revision')
            target_revision = migration.get('target_revision')
            for revision in (previous_revision, target_revision):
                assert revision is None or re.fullmatch(r'[a-f0-9]{12}', revision), 'Invalid migration revision'
        verify_images(record)
        verify_dsh_remote_admission(record)
        previous = None
        observations = 0
        while True:
            try:
                snapshot = observe(conversations_only=args.conversations_only)
                observations = observations + 1 if idle(snapshot, conversations_only=args.conversations_only) else 0
                state = {'state': 'waiting_for_idle', 'activity': snapshot, 'idle_observations': observations}
            except Exception as error:
                observations = 0
                state = {'state': 'waiting_for_idle', 'check_failed': type(error).__name__, 'idle_observations': 0}
            write_json(directory / 'idle-update-status.json', {**state, 'observed_at': int(time.time())})
            if state != previous:
                print(json.dumps(state), flush=True)
                previous = state
            if observations >= args.idle_observations:
                verify_images(record)
                verify_library_gate(directory, record)
                verify_compose_images(compose_path, record)
                # New activity resets the wait instead of losing the scheduled release.
                try:
                    if idle(observe(conversations_only=args.conversations_only), conversations_only=args.conversations_only):
                        break
                except Exception:
                    # An unavailable activity source cannot authorize deployment.
                    pass
                observations = 0
            time.sleep(5 if args.idle_observations == 1 else 30)
        compose = ['docker', 'compose', '--env-file', str(args.env_file.resolve()), '-f', str(compose_path)]
        compose_up = compose + ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180']
        write_json(directory / 'idle-update-status.json', {'state': 'deploying', 'started_at': int(time.time())})
        with (directory / 'deploy.log').open('w') as output:
            host_attempted = False
            stage = 'migration'
            try:
                if migration:
                    subprocess.run(['python3', migration['pre_deploy_script']],
                                   stdout=output, stderr=subprocess.STDOUT, check=True, timeout=migration_timeout)
                if host_runtime:
                    stage = 'host_runtime'
                    host_attempted = True
                    subprocess.run(['bash', str(host_runtime), 'activate'], cwd=directory,
                                   stdout=output, stderr=subprocess.STDOUT, check=True, timeout=HOST_RUNTIME_TIMEOUT)
                stage = 'compose'
                subprocess.run(compose_up + services,
                               stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
                stage = 'verification'
                version = verify_deployment(record)
                plugin_verification = verify_plugin_deployment(plugins)
                if migration and target_revision:
                    revision = production_schema_revision()
                    assert revision == target_revision, f'Unexpected production schema revision: {revision}'
                    record['verification']['production_schema_revision'] = revision
            except Exception as error:
                rollback = 'not_requested'
                host_rollback = 'not_started'
                if host_attempted:
                    try:
                        subprocess.run(['bash', str(host_runtime), 'rollback'], cwd=directory,
                                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=HOST_RUNTIME_TIMEOUT)
                        host_rollback = 'restored'
                    except Exception as rollback_error:
                        print(f'Host runtime rollback failed: {rollback_error}', file=output)
                        host_rollback = type(rollback_error).__name__
                if automatic_rollback:
                    try:
                        # Old images cannot start against an Alembic revision they do not ship.
                        if migration and previous_revision and production_schema_revision() != previous_revision:
                            rollback = 'schema_changed'
                        else:
                            if new_services:
                                try:
                                    subprocess.run(compose + ['rm', '-f', '-s', *new_services],
                                                   stdout=output, stderr=subprocess.STDOUT, check=True, timeout=60)
                                except Exception as cleanup_error:
                                    print(f'Compose service cleanup failed: {cleanup_error}', file=output)
                                    rollback = type(cleanup_error).__name__
                            shutil.copyfile(rollback_compose, compose_path)
                            subprocess.run(compose_up + rollback_services,
                                           stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
                            if rollback == 'not_requested':
                                rollback = 'healthy'
                    except Exception as rollback_error:
                        print(f'Compose rollback failed: {rollback_error}', file=output)
                        rollback = type(rollback_error).__name__
                failure = {'state': 'deployment_failed', 'stage': stage, 'error': type(error).__name__,
                           'rollback': rollback, 'at': int(time.time())}
                if host_runtime:
                    failure['host_runtime_rollback'] = host_rollback
                write_json(directory / 'idle-update-status.json', failure)
                raise
        record.update(state='deployed', deployed=True, deployed_at=int(time.time()))
        record['verification']['production_version'] = version
        status = {'state': 'deployed', 'version': version}
        if plugin_verification:
            record['verification']['production_plugins'] = plugin_verification
            status['plugins'] = plugin_verification
        write_json(directory / 'release.json', record)
        write_json(directory / 'idle-update-status.json', {**status, 'at': int(time.time())})
        print(json.dumps(status), flush=True)


if __name__ == '__main__':
    main()
