"""Activate a pinned release after three idle observations; never infer idle on errors."""

import argparse
import fcntl
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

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


DATABASE_ACTIVITY = r'''
import json, os, time
from sqlalchemy import create_engine, text
now = int(time.time())
engine = create_engine(os.environ['DATABASE_URL'], connect_args={'connect_timeout': 5})
with engine.connect() as connection:
    connection.execute(text('SET statement_timeout = 5000'))
    users = connection.execute(text('SELECT count(*) FROM "user" WHERE last_active_at >= :cutoff'), {'cutoff': now - 180}).scalar_one()
    runs = connection.execute(text("SELECT count(*) FROM agent_run WHERE status IN ('queued','leased','running','cancelling')")).scalar_one()
    jobs = connection.execute(text('SELECT count(*) FROM agent_job WHERE finished_at IS NULL')).scalar_one()
    library_jobs = 0
    if connection.execute(text("SELECT to_regclass('library_job')")).scalar_one() is not None:
        library_jobs = connection.execute(text("SELECT count(*) FROM library_job WHERE status IN ('queued','running')")).scalar_one()
print(json.dumps({'recent_users': users, 'active_runs': runs, 'unfinished_jobs': jobs, 'library_jobs': library_jobs}))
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


def observe(*, conversations_only=False):
    snapshot = command_json(['docker', 'exec', '-i', 'wanglabai-webui', 'python3', '-'], DATABASE_ACTIVITY)
    snapshot['workers'] = []
    # Browsing users only block releases that explicitly require inactive users.
    counters = ('active_runs', 'unfinished_jobs', 'library_jobs') + (() if conversations_only else ('recent_users',))
    if any(snapshot[key] != 0 for key in counters):
        return snapshot
    for index in range(1, 5):
        result = command_json(['docker', 'exec', '-i', f'wanglabai-dsh-worker-{index}', 'python3', '-'], NATIVE_ACTIVITY)
        snapshot['workers'].append(result['running'])
    # A browser may have returned while the native workers were being checked.
    snapshot.update(command_json(['docker', 'exec', '-i', 'wanglabai-webui', 'python3', '-'], DATABASE_ACTIVITY))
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
        assert info['Config']['Labels']['org.opencontainers.image.revision'] == release['build_hash']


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
    if (receipt.get('passed') is not True
            or receipt.get('read_only') is not True
            or receipt.get('build_hash') != release['build_hash']
            or len(results) != len(expected_checks)
            or {result['name'] for result in results} != expected_checks
            or any(type(result['exit_code']) is not int or result['exit_code'] != 0 for result in results)):
        raise ValueError(f'Library release gate receipt invalid or for a different build: {path}')


def verify_compose_images(compose_path, release):
    services = json.loads(compose_path.read_text())['services']
    expected = {'webui': release['images']['webui']['name']}
    expected.update({f'dsh-worker-{index}': release['images']['worker']['name'] for index in range(1, 5)})
    for service, image in expected.items():
        if services[service]['image'] != image:
            raise ValueError(f'Canonical Compose image for {service} differs from the release record')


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release_directory', type=Path)
    parser.add_argument('--env-file', required=True, type=Path)
    parser.add_argument('--once', action='store_true', help='Read activity without updating services')
    parser.add_argument('--conversations-only', action='store_true',
                        help='Wait for all conversations and jobs to finish; browsing users may remain online')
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
        verify_library_gate(directory, record)
        verify_compose_images(compose_path, record)
        migration = record.get('migration')
        if migration:
            assert Path(migration['backup_complete']).is_file(), 'Migration backup is incomplete'
            assert Path(migration['pre_deploy_script']).is_file(), 'Migration cutover script is missing'
            assert (directory / 'compose.previous.json').is_file(), 'Rollback Compose is missing'
            migration_timeout = migration.get('timeout_seconds', 600)
            assert type(migration_timeout) is int and 1 <= migration_timeout <= 1800, 'Invalid migration timeout'
            previous_revision = migration.get('previous_revision')
            target_revision = migration.get('target_revision')
            for revision in (previous_revision, target_revision):
                assert revision is None or re.fullmatch(r'[a-f0-9]{12}', revision), 'Invalid migration revision'
        verify_images(record)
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
            time.sleep(30)
        compose = ['docker', 'compose', '--env-file', str(args.env_file.resolve()), '-f', str(compose_path)]
        services = ['dsh-worker-1', 'dsh-worker-2', 'dsh-worker-3', 'dsh-worker-4', 'webui']
        write_json(directory / 'idle-update-status.json', {'state': 'deploying', 'started_at': int(time.time())})
        with (directory / 'deploy.log').open('w') as output:
            try:
                if migration:
                    subprocess.run(['python3', migration['pre_deploy_script']],
                                   stdout=output, stderr=subprocess.STDOUT, check=True, timeout=migration_timeout)
                subprocess.run(compose + ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180'] + services,
                               stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
                version = verify_deployment(record)
                if migration and target_revision:
                    revision = production_schema_revision()
                    assert revision == target_revision, f'Unexpected production schema revision: {revision}'
                    record['verification']['production_schema_revision'] = revision
            except Exception as error:
                rollback = 'not_requested'
                if migration:
                    try:
                        # Old images cannot start against an Alembic revision they do not ship.
                        if previous_revision and production_schema_revision() != previous_revision:
                            rollback = 'schema_changed'
                        else:
                            shutil.copyfile(directory / 'compose.previous.json', compose_path)
                            subprocess.run(compose + ['up', '-d', '--no-deps', '--wait', '--wait-timeout', '180'] + services,
                                           stdout=output, stderr=subprocess.STDOUT, check=True, timeout=240)
                            rollback = 'healthy'
                    except Exception as rollback_error:
                        rollback = type(rollback_error).__name__
                write_json(directory / 'idle-update-status.json', {'state': 'deployment_failed', 'error': type(error).__name__,
                                                                  'rollback': rollback, 'at': int(time.time())})
                raise
        record.update(state='deployed', deployed=True, deployed_at=int(time.time()))
        record['verification']['production_version'] = version
        write_json(directory / 'release.json', record)
        write_json(directory / 'idle-update-status.json', {'state': 'deployed', 'version': version, 'at': int(time.time())})
        print(json.dumps({'state': 'deployed', 'version': version}), flush=True)


if __name__ == '__main__':
    main()
