#!/usr/bin/env python3
"""Capture only currently advertised DSH browser URLs, never its runtime tree.

The worker's private gateway cookie is read and used inside that container. It
is never returned to the caller or written into the archive. Run before an
upgrade, then pass the output as the dsh-static-archive Docker build context.
"""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess


CAPTURE = r'''
import base64, html, json, os, re, sys, urllib.request
from pathlib import Path

root = Path('/opt/dsh-runtime/node_modules')
cookie = json.loads((Path(os.environ.get('DSH_HOME', '/home/user/.wangh')) / 'gateway-auth.json').read_text())['cookie']
def get(url):
    request = urllib.request.Request('http://127.0.0.1:8765' + url,
        headers={'Cookie': cookie, 'Accept-Encoding': 'identity'})
    with urllib.request.urlopen(request, timeout=45) as response:
        if response.status != 200 or response.headers.get('Content-Encoding'):
            raise RuntimeError('Expected an unencoded successful static response: ' + url)
        return response.read(), response.headers.get('Content-Type', 'application/octet-stream')

document = get('/')[0].decode('utf-8')
match = re.search(r'(?:globalThis\[["\']__DSH_BOOT__["\']\]|window\.__DSH_BOOT__)\s*=\s*', document)
if not match:
    raise RuntimeError('The running worker did not advertise a boot graph')
graph, _ = json.JSONDecoder().raw_decode(document[match.end():])
print(json.dumps({'kind': 'graph', 'graph': graph}), flush=True)
if cookie in document:
    raise RuntimeError('The static document unexpectedly contains the private cookie')
print(json.dumps({'kind': 'document', 'body': base64.b64encode(document.encode()).decode()}), flush=True)

urls = set()
def combo(url):
    url = '/' + html.unescape(url).lstrip('/')
    if not url.startswith('/plugins/??') or '&rev=' not in url:
        raise RuntimeError('Unexpected advertised combo URL: ' + url)
    urls.add(url)
    resources, tail = url.split('&', 1)
    urls.add(resources.replace('/client.js', '/client.js.map') + '&' + tail)

for batch in graph['batches']:
    combo(batch['url'])
for entry in graph['entries']:
    combo(entry['url'])
    package = root / entry['id']
    metadata = json.loads((package / 'package.json').read_text())
    client = metadata['exports']['./client']
    if isinstance(client, dict):
        client = client.get('default') or client.get('import')
    if not isinstance(client, str):
        raise RuntimeError('Unknown client export: ' + entry['id'])
    directory = (package / client).parent
    for file in sorted(directory.iterdir()):
        # Node factories belong to the runtime and are deliberately excluded.
        if file.name.startswith('client.node') or not re.fullmatch(r'client\.[A-Za-z0-9][A-Za-z0-9._-]*\.js', file.name):
            continue
        url = '/plugins/' + entry['id'] + '/' + file.name + '?rev=' + entry['rev']
        urls.add(url)
        urls.add(url.split('?', 1)[0] + '.map?' + url.split('?', 1)[1])

assets = root / '@deepseek-ai/dsh-web-frontend/dist/assets'
if not assets.is_dir():
    raise RuntimeError('Missing deployed DSH web assets')
for file in sorted(assets.rglob('*')):
    if file.is_file():
        urls.add('/assets/' + file.relative_to(assets).as_posix())

for url in sorted(urls):
    body, content_type = get(url)
    if content_type.split(';', 1)[0].strip().lower() == 'text/html':
        raise RuntimeError('A static URL unexpectedly returned an HTML fallback: ' + url)
    print(json.dumps({'kind': 'resource', 'url': url, 'content_type': content_type,
        'body': base64.b64encode(body).decode()}), flush=True)
'''


def verify(directory):
    manifest = json.loads((directory / 'manifest.json').read_text())
    if manifest.get('version') != 1 or not manifest.get('resources'):
        raise ValueError('Missing or invalid archive manifest')
    total = 0
    for url, resource in manifest['resources'].items():
        if not url.startswith(('/assets/', '/plugins/')):
            raise ValueError('Archive contains a non-static URL')
        digest = resource['sha256']
        if len(digest) != 64 or any(char not in '0123456789abcdef' for char in digest):
            raise ValueError('Invalid archive digest')
        body = (directory / 'blobs' / digest).read_bytes()
        if len(body) != resource['size'] or hashlib.sha256(body).hexdigest() != digest:
            raise ValueError('Archive integrity failure: ' + url)
        total += len(body)
    return {'resources': len(manifest['resources']), 'url_bytes': total,
            'unique_blobs': len({item['sha256'] for item in manifest['resources'].values()})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker-container', action='append', default=[])
    parser.add_argument('--previous-archive', type=Path, action='append', default=[],
                        help='Retain every validated URL already published in this compatibility period')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check:
        print(json.dumps({'verified': True, **verify(args.output)}))
        return
    if not args.worker_container:
        parser.error('At least one --worker-container is required')
    if (args.output / 'manifest.json').exists():
        parser.error('Refusing to replace an existing immutable archive')
    (args.output / 'blobs').mkdir(parents=True, exist_ok=True)
    evidence = args.output.parent / (args.output.name + '-evidence')
    evidence.mkdir(parents=True, exist_ok=True)
    resources, owners, workers = {}, {}, []

    def retain(url, resource, body, source):
        previous = resources.get(url)
        if previous is not None and previous != resource:
            conflict = {'url': url, 'previous': {**owners[url], **previous},
                        'current': {**source, **resource}}
            (evidence / 'conflicts.json').write_text(json.dumps(conflict, indent=2) + '\n')
            raise ValueError('Sources disagree on immutable URL bytes: ' + json.dumps(conflict))
        resources[url] = resource
        owners.setdefault(url, source)
        blob = args.output / 'blobs' / resource['sha256']
        if not blob.exists():
            blob.write_bytes(body)

    retained_from = []
    for previous in args.previous_archive:
        verified = verify(previous)
        manifest_bytes = (previous / 'manifest.json').read_bytes()
        manifest = json.loads(manifest_bytes)
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        source = {'kind': 'previous-archive', 'manifest_sha256': digest}
        for url, resource in manifest['resources'].items():
            body = (previous / 'blobs' / resource['sha256']).read_bytes()
            retain(url, resource, body, source)
        retained_from.append({'manifest_sha256': digest, 'resources': verified['resources']})
        print(json.dumps({'retained_manifest': digest, **verified}), flush=True)

    for container in args.worker_container:
        image = subprocess.check_output(['docker', 'inspect', '--format', '{{.Image}}', container], text=True).strip()
        process = subprocess.Popen(['docker', 'exec', '-i', container, 'python3', '-'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            process.stdin.write(CAPTURE)
            process.stdin.close()
            captured = 0
            for line in process.stdout:
                item = json.loads(line)
                if item['kind'] == 'graph':
                    graph = item['graph']
                    (evidence / (container + '.graph.json')).write_text(json.dumps(graph, indent=2) + '\n')
                    workers.append({'container': container, 'image': image, 'graph_rev': graph['rev'],
                                    'entries': len(graph['entries']), 'batches': len(graph['batches'])})
                elif item['kind'] == 'document':
                    (evidence / (container + '.index.html')).write_bytes(base64.b64decode(item['body']))
                elif item['kind'] == 'resource':
                    body = base64.b64decode(item['body'], validate=True)
                    digest = hashlib.sha256(body).hexdigest()
                    resource = {'sha256': digest, 'size': len(body), 'content_type': item['content_type']}
                    retain(item['url'], resource, body, {'kind': 'worker', 'container': container})
                    captured += 1
            if process.wait() != 0:
                raise RuntimeError('Static capture failed in ' + container)
            print(json.dumps({'container': container, 'captured': captured}), flush=True)
        except BaseException:
            process.kill()
            process.wait()
            raise
    manifest = {'version': 1, 'workers': workers, 'retained_from': retained_from,
                'resources': dict(sorted(resources.items()))}
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps({'verified': True, **verify(args.output)}))


if __name__ == '__main__':
    main()
