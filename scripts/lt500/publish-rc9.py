#!/usr/bin/env python3
"""Upload once, verify every release asset, keep v2.0-stable latest."""
import hashlib
import json
import os
import pathlib
import subprocess
import time

REPO = 'MusMat17/openwrt_lt500-v2'
TAG = 'v2.0-zapret-rc9'
OUT = pathlib.Path('tmp/rc9/release')
API = f'repos/{REPO}/releases'

def gh(*args):
    return subprocess.check_output(['gh', *map(str, args)], text=True)

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def releases():
    return json.loads(gh('api', API + '?per_page=50'))

def find():
    return next((r for r in releases() if r['tag_name'] == TAG), None)

assert os.environ['GITHUB_REPOSITORY'] == REPO
info = json.loads((OUT / 'BUILD-INFO.json').read_text())
assert info['release'] == TAG and info['build_commit'] == os.environ['GITHUB_SHA']
files = sorted(p for p in OUT.iterdir() if p.is_file())
assert len(files) == 8, files
for sums in (OUT / 'SHA256SUMS', next(OUT.glob('*.zip.sha256'))):
    for line in sums.read_text().splitlines():
        digest, n = line.split('  ', 1)
        assert pathlib.Path(n).name == n and sha(OUT / n) == digest
assert json.loads(gh('api', API + '/latest'))['tag_name'] == 'v2.0-zapret-rc8'
if not find():
    gh('release', 'create', TAG, '--repo', REPO, '--target', info['build_commit'],
       '--title', 'Cudy LT500v2 — OpenWrt 23.05.5 — v2.0 RC9',
       '--notes-file', OUT / 'INSTALL-RC9-RU.md', '--draft', '--prerelease', *files)

def verify():
    for _ in range(10):
        r = find()
        assets = {a['name']: a for a in r['assets']}
        if set(assets) == {p.name for p in files} and all(a.get('digest') for a in assets.values()):
            break
        time.sleep(2)
    assert set(assets) == {p.name for p in files}
    for p in files:
        a = assets[p.name]
        assert a['size'] == p.stat().st_size and a['digest'] == 'sha256:' + sha(p), p
    return r

r = verify()
if r['draft']:
    gh('api', '--method', 'PATCH', f"{API}/{r['id']}", '-F', 'draft=false',
       '-F', 'prerelease=true', '-f', 'make_latest=false')
r = verify()
assert not r['draft'] and r['prerelease']
assert json.loads(gh('api', API + '/latest'))['tag_name'] == 'v2.0-zapret-rc8'
print(r['html_url'])
