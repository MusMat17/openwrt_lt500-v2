#!/usr/bin/env python3
"""Exercise genuine MIPS seed verification, dependency checks and RC9 plugin migration."""
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

root, original = [pathlib.Path(x).resolve() for x in sys.argv[1:]]
with tempfile.TemporaryDirectory(prefix='lt500-seed-test-') as d:
    f = pathlib.Path(d) / 'root'
    shutil.copytree(root, f, symlinks=True, ignore=shutil.ignore_patterns('console'))
    qemu = f / 'usr/bin/qemu-mipsel-static'
    shutil.copy2(shutil.which('qemu-mipsel-static'), qemu)
    # Prerequisite placeholders solely for testing the plugin manager.
    (f / 'dev/net').mkdir(parents=True, exist_ok=True)
    (f / 'dev/net/tun').touch()
    (f / 'sys/module/amneziawg').mkdir(parents=True, exist_ok=True)
    (f / 'dev/null').touch(exist_ok=True)
    old = f / 'tmp/steer246'
    with tarfile.open(original) as pkg:
        with tarfile.open(fileobj=io.BytesIO(pkg.extractfile('./data.tar.gz').read())) as body:
            body.extractall(old, filter='data')
    for path in ('tmp/pm/etc/repos.d', 'tmp/pm/plugins', 'tmp/pm/run', 'tmp/pm/tmp'):
        (f / path).mkdir(parents=True, exist_ok=True)
    protocols = ['vless', 'hysteria2', 'proxy', 'xsteer', 'obfs', 'warpbox']
    (f / 'tmp/pm/etc/migrate.json').write_text(json.dumps({'packages': ['steer-' + p for p in protocols]}))
    # No configured remote: install only from the signed seed embedded in each package.
    env = dict(os.environ, STEER_PLUGIN_ETC='/tmp/pm/etc', STEER_PLUGIN_DIR='/tmp/pm/plugins',
               STEER_PLUGIN_RUN='/tmp/pm/run', STEER_PLUGIN_TMP='/tmp/pm/tmp',
               STEER_PLUGIN_KEEPD='/tmp/pm/keep', STEER_PLUGIN_ARCH='mipsel_24kc', STEER_PLUGIN_SYSROOT='/')
    base = ['chroot', str(f), '/usr/bin/qemu-mipsel-static', '-cpu', '24Kc']
    old_command = base + ['-E', 'LD_LIBRARY_PATH=/tmp/steer246/usr/lib', '/tmp/steer246/usr/sbin/steerd']
    new_command = base + ['/usr/sbin/steerd']
    def run(command, *args, **extra):
        r = subprocess.run(command + list(args), env=dict(env, **extra), capture_output=True, text=True, timeout=160)
        print(r.stdout, r.stderr, flush=True)
        assert not r.returncode, (command, args, r.returncode)
        return r.stdout
    def state():
        return json.loads((f / 'tmp/pm/etc/state.json').read_text())['plugins']
    assert '2.4.6' in run(old_command, '--version')
    run(old_command, 'plugin', 'migrate', STEER_PLUGIN_SEED='/tmp/steer246/usr/share/steer/seed',
        STEER_PLUGIN_KEYS='/tmp/steer246/usr/share/steer/keys')
    assert state()['warpbox']['version'] == '2.4.6'
    assert '2.8.1' in run(new_command, '--version')
    run(new_command, 'plugin', 'migrate')
    assert (f / 'usr/lib/libs2p-net.so.1').is_file()
    for plug in protocols[:4] + ['awg']:
        item = state()[plug]
        assert item['state'] == 'enabled' and item['from'] == 'seed', item
        assert item['version'] == '2.8.1', item
        assert (f / 'tmp/pm/plugins' / plug / 'plugin.json').is_file(), plug
    run(new_command, 'plugin', 'status', '--json')
    print('MIPS: signed seed migrated from Steer 2.4.6 to 2.8.1; AWG and protocol plugins enabled, net1 in core')
