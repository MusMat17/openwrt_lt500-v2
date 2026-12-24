#!/usr/bin/env python3
"""Build a testable LT500 RC10 from the published RC8, without rebuilding its kernel."""
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import stat
import struct
import subprocess
import tarfile
import urllib.request
import zipfile
import zlib

REPO = pathlib.Path(__file__).resolve().parents[2]
os.chdir(REPO)
WORK = REPO / 'tmp/rc10'
OUT = WORK / 'release'
WORK.mkdir(parents=True, exist_ok=True)
OUT.mkdir(exist_ok=True)
INPUT = pathlib.Path(os.environ.get('LT500_INPUTS', WORK / 'inputs'))
INPUT.mkdir(exist_ok=True)
BASE = 'https://github.com/MusMat17/openwrt_lt500-v2/releases/download/v2.0-zapret-rc8/'
TAG = 'v2.0-zapret-rc10'
PANEL = '5.125'
PKG_VERSION = PANEL + '-1'
STEER_VERSION = '2.8.1'
COMMIT = 'f1552c1131f9896304591b2cbfc4db9dd7ea2b16'
STEER = f'steer-core-{STEER_VERSION}-1_mipsel_24kc.ipk'
S = REPO / 'scripts/lt500'
BASE_IMAGE = 'Cudy-LT500v2-OpenWrt-23.05.5-v2.0-zapret-rc8-sysupgrade.bin'
BASE_SHA = 'cce02ede19bebd3c2470aa8e9476ae8db16972962c4a970350c365d265e17fb2'

def run(*a, **kw):
    return subprocess.run(list(map(str, a)), check=True, **kw)

def sha(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

def download(name, url, expected):
    p = INPUT / name
    if not p.exists():
        with urllib.request.urlopen(url, timeout=60) as response, p.with_suffix('.partial').open('wb') as f:
            shutil.copyfileobj(response, f)
        p.with_suffix('.partial').rename(p)
    assert sha(p) == expected, p
    return p

def extract_pkg(pkg, kind, output):
    with tarfile.open(pkg) as outer:
        blob = next(member for member in outer if member.name.endswith(kind + '.tar.gz'))
        with tarfile.open(fileobj=io.BytesIO(outer.extractfile(blob).read())) as body:
            body.extractall(output, filter='data')

def read_payloads(source):
    blocks = {}
    pattern = r"(?m)^(?:cat > ['\"]([^'\"]+)['\"]|sed [^\n]+ > \"\$_zmi_st/backend\.sh\") << 'ZM_INSTALLER_EOF'\n([\s\S]*?)^ZM_INSTALLER_EOF\n"
    for m in re.finditer(pattern, source):
        path = (m[1] or '/opt/zapret-manager-luci/backend.sh').replace('$_zmi_st/', '/opt/zapret-manager-luci/')
        assert path.startswith('/') and path not in blocks and '..' not in pathlib.PurePosixPath(path).parts
        blocks[path] = m[2]
    assert len(blocks) == len(re.findall(r"^ZM_INSTALLER_EOF$", source, re.M)) and len(blocks) >= 57, len(blocks)
    blocks['/usr/libexec/rpcd/zapret-manager'] = blocks.pop('/opt/zapret-manager-luci/rpcd-plugin.zm-new')
    return blocks

def stage_panel(destination, installer, timestamp):
    blocks = read_payloads(installer.read_text())
    suffix = str(timestamp)
    files = {}
    for name, body in blocks.items():
        path = destination / name.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = 0o755 if name in ('/opt/zapret-manager-luci/backend.sh', '/usr/libexec/rpcd/zapret-manager', '/usr/libexec/rpcd/podkoplite', '/usr/libexec/podkoplite/core.sh') else 0o644
        path.write_text(body.replace('@ZM_VERSION@', PANEL).replace('__ZM_BUILD__', suffix).replace('__ZMW_BUILD__', suffix))
        path.chmod(mode)
        if path.suffix == '.sh' or mode == 0o755:
            run('sh', '-n', path)
        elif path.suffix == '.json':
            json.loads(path.read_text())
        elif path.suffix == '.js':
            run('node', '--check', input='(function(){\n' + path.read_text() + '\n});', text=True)
        if name != '/www/zm-webui.html':
            files[name.lstrip('/')] = mode
    resources = sorted(n.removeprefix('/www/luci-static/resources/') for n in blocks if n.startswith('/www/luci-static/resources/') and n.endswith(('.js', '.css')))
    cache = 'www/luci-static/resources/zapret-manager/build.txt'
    (destination / cache).write_text(suffix + '\n' + '\n'.join(resources) + '\n')
    files[cache] = 0o644
    for cmd in ('zms', 'zmw'):
        name = f'usr/bin/{cmd}'
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\nexec /usr/libexec/lt500-panel-apply "$@"\n')
        path.chmod(0o755)
        files[name] = 0o755
    support = destination / 'usr/share/lt500'
    support.mkdir(parents=True, exist_ok=True)
    (support / 'panel-installer.sha256').write_text(sha(installer) + '\n')
    (support / 'panel-rom.files').write_text(''.join(f'{sha(destination / n)} {mode:o} {n}\n' for n, mode in sorted(files.items())))
    return files

def fingerprint(root):
    files = {}
    for p in root.rglob('*'):
        st = p.lstat()
        if stat.S_ISDIR(st.st_mode):
            continue
        data = str(p.readlink()) if p.is_symlink() else sha(p) if p.is_file() else str(st.st_rdev)
        files[str(p.relative_to(root))] = (st.st_mode, st.st_uid, st.st_gid, data)
    return files

def pkg_versions(root):
    s = (root / 'usr/lib/opkg/status').read_text()
    return dict(re.findall(r'^Package: (.+)\nVersion: (.+)$', s, re.M))

archive = download('RC8.zip', BASE + 'LT500v2-OpenWrt-23.05.5-RC8-zapret-bundle.zip',
                   'f9ef8c5723e531e50c67f701718cdc5bf8724943907b8503c662dd13b95bf63e')
source = download('manager.sh', f'https://raw.githubusercontent.com/StressOzz/Zapret-Manager/{COMMIT}/ZapretManager_LuCI.sh',
                  '3f315bf3767afdd851203a63174554f3fb18b4c1f317b1043c71fbf4275547d5')
steer = download('steer.ipk', f'https://github.com/splify2/steer/releases/download/v{STEER_VERSION}/{STEER}',
                 '871e4b9226f3784f486c705ca04d09fe8c05a3baa01d8ce996e53c6664f05563')
original = WORK / 'original'
with zipfile.ZipFile(archive) as z:
    assert all(pathlib.Path(n).name == n for n in z.namelist())
    z.extractall(original)
for line in (original / 'SHA256SUMS').read_text().splitlines():
    digest, name = line.split('  ', 1)
    assert pathlib.Path(name).name == name and sha(original / name) == digest, name
old = original / BASE_IMAGE
assert sha(old) == BASE_SHA
data = old.read_bytes()
magic, hcrc, stamp, size, _, _, dcrc = struct.unpack('>7I', data[:28])
offset = 64 + size
assert magic == 0x27051956 and offset == 2303512 and data[offset:offset+4] == b'hsqs'
assert zlib.crc32(data[:4] + b'\0'*4 + data[8:64]) == hcrc and zlib.crc32(data[64:offset]) == dcrc
root = WORK / 'root'
local_check = os.environ.get('LT500_LOCAL_CHECK') == '1'
if local_check:
    assert root.is_dir(), 'Unpack the verified base outside the user namespace for local checks'
else:
    run('unsquashfs', '-no-progress', '-o', offset, '-d', root, old, stdout=subprocess.DEVNULL)
before = fingerprint(root)
versions_before = pkg_versions(root)
old_panel = (root / 'usr/share/lt500/panel-rom.files').read_text().splitlines()
allowed = {line.split(' ', 2)[2] for line in old_panel}
allowed.update(p.lstrip('/') for p in (root / 'usr/lib/opkg/info/steer-core.list').read_text().splitlines())
steer_asset = WORK / STEER
shutil.copyfile(steer, steer_asset)
conf = WORK / 'opkg.conf'
conf.write_text('dest root /\narch all 1\narch noarch 1\narch mipsel_24kc 10\n')
# RC8 has symlinks /var -> /tmp and /tmp is empty; keep all lock writes in the image tree.
for n in ('lock', 'opkg-lists'):
    (root / 'tmp' / n).mkdir(exist_ok=True)
run('qemu-mipsel-static', '-cpu', '24Kc', '-L', root, root / 'bin/opkg.real',
    '--offline-root', root, '--conf', conf, 'install', steer_asset,
    env=dict(os.environ, IPKG_NO_SCRIPT='1', IPKG_INSTROOT=str(root)))
for n in ('lock', 'opkg-lists'):
    shutil.rmtree(root / 'tmp' / n, ignore_errors=True)
shutil.copyfile(source, WORK / 'ZapretManager_LuCI.sh')
run('patch', '--batch', '--fuzz=0', '-p1', '-i', S / 'panel-5.125-lt500.patch', cwd=WORK)
installer = root / 'usr/libexec/zapret-manager-installer'
run('node', S / 'slim-panel-rc9.cjs', WORK / 'ZapretManager_LuCI.sh', installer)
run('sh', '-n', installer)
assert '# Version: 5.125\n' in installer.read_text()
assert not re.search(r'UI_RADIO|ui_radio_|zmwRadio|var RADIO|hostingradio', installer.read_text())
run('node', S / 'check-panel-lite-rc7.cjs', installer, source)
files = stage_panel(root, installer, 1798110000)
allowed.update(files)
allowed.update(('www/zm-webui.html', 'usr/libexec/zapret-manager-installer',
                'usr/share/lt500/panel-rom.files', 'usr/share/lt500/panel-installer.sha256',
                'etc/lt500-allinone', 'etc/lt500-capabilities', 'usr/lib/opkg/status',
                'usr/libexec/lt500-panel-update', 'usr/libexec/lt500-panel-rom-ready',
                'usr/libexec/lt500-steer-migrate', 'lib/upgrade/keep.d/steer-core'))
new_paths = set(n.lstrip('/') for n in (root / 'usr/lib/opkg/info/steer-core.list').read_text().splitlines())
allowed.update(new_paths)
# Drop only retired panel files; keep all user/configuration paths as in RC8.
for name in set(line.split(' ', 2)[2] for line in old_panel) - files.keys():
    (root / name).unlink()
for name in ('lib/upgrade/keep.d/steer-core', 'usr/libexec/lt500-steer-migrate'):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if name.startswith('lib/'):
        p.write_text('/etc/steer/\n')
    else:
        shutil.copyfile(S / 'lt500-steer-migrate-rc9.sh', p)
        p.chmod(0o755)
    new_paths.add(name)
(root / 'usr/lib/opkg/info/steer-core.list').write_text(''.join('/' + n + '\n' for n in sorted(new_paths)))
init = root / 'etc/init.d/steer'
t = init.read_text()
assert t.count('start_service() {\n') == 1
init.write_text(t.replace('start_service() {\n', 'start_service() {\n    /usr/libexec/lt500-steer-migrate || logger -t steer-plugins "LT500 seed migration failed; see /tmp/lt500-steer-migrate.log"\n'))
(root / 'usr/libexec/lt500-panel-update').write_text('''#!/bin/sh
case "${1:-status}" in
 status) printf '{"current":"5.125-1","latest":"","newer":false}\\n' ;;
 *) printf '{"error":"Панель LT500v2 обновляется вместе с прошивкой"}\\n'; exit 1 ;;
esac
''')
rom = root / 'usr/libexec/lt500-panel-rom-ready'
assert rom.read_text().count('|usr/libexec/rpcd/zapret-manager|') == 1
rom.write_text(rom.read_text().replace('|usr/libexec/rpcd/zapret-manager|', '|usr/libexec/rpcd/zapret-manager|usr/libexec/rpcd/podkoplite|usr/libexec/podkoplite/core.sh|').replace('rom-rc8-configured', 'rom-rc10-configured').replace('RC8 panel 5.064-3', 'RC10 panel 5.125-1'))
(root / 'etc/lt500-allinone').write_text('LT500v2 v2.0-zapret-rc10 all-in-one; panel ready in ROM\n')
(root / 'etc/lt500-capabilities').write_text('awg2-i1-tun-steer281-panel5-lite\n')
for name in ('usr/lib/opkg/status', 'usr/lib/opkg/info/zapret-manager-lt500.control'):
    p = root / name
    t = p.read_text()
    m = 'Package: zapret-manager-lt500\nVersion: 5.064-3\n'
    assert t.count(m) == 1, name
    p.write_text(t.replace(m, f'Package: zapret-manager-lt500\nVersion: {PKG_VERSION}\n'))
p = root / 'usr/lib/opkg/info/zapret-manager-lt500.list'
owned = set(p.read_text().splitlines())
owned.difference_update('/' + line.split(' ', 2)[2] for line in old_panel)
owned.update('/' + n for n in files)
owned.add('/www/zm-webui.html')
p.write_text(''.join(n + '\n' for n in sorted(owned)))
after = fingerprint(root)
for p in before.keys() | after.keys():
    if before.get(p) != after.get(p):
        assert p in allowed or p.startswith(('usr/lib/opkg/info/steer-core.', 'usr/lib/opkg/info/zapret-manager-lt500.')), p
versions = pkg_versions(root)
assert versions.keys() == versions_before.keys()
assert {n for n in versions if versions[n] != versions_before[n]} == {'steer-core', 'zapret-manager-lt500'}
assert versions['steer-core'] == STEER_VERSION + '-1' and versions['zapret-manager-lt500'] == PKG_VERSION
run('python3', S / 'check-module-abi.py', root)
run('python3', S / 'test-zapret-rc7.py', root)
run('python3', S / 'test-panel-rom-rc10.py', root)
run('python3', S / 'test-warp-rc9.py', installer)
run('python3', S / 'test-steer-seed-rc10.py', root, download('old.ipk', 'https://github.com/splify2/steer/releases/download/v2.4.6/steer-core-2.4.6-1_mipsel_24kc.ipk', '781a47a8209a2aa8fdc9b9423a4103ed6bd557a1113e00e8963531f49c38e423'))
if local_check:
    print('Local validation complete; final packaging runs in CI with the original device node', flush=True)
    raise SystemExit(0)
fs = WORK / 'rootfs.squashfs'
run('mksquashfs', root, fs, '-nopad', '-noappend', '-no-sparse', '-no-xattrs', '-comp', 'xz',
    '-b', '256K', '-processors', '2', '-mkfs-time', stamp, '-all-time', stamp, '-no-progress', stdout=subprocess.DEVNULL)
image = OUT / f'Cudy-LT500v2-OpenWrt-23.05.5-{TAG}-sysupgrade.bin'
image.write_bytes(data[:offset] + fs.read_bytes())
run(WORK / 'padjffs2', image, '64')
meta = WORK / 'metadata.json'
run(WORK / 'fwtool', '-i', meta, old)
run(WORK / 'fwtool', '-I', meta, image)
run(WORK / 'fwtool', '-i', WORK / 'metadata-roundtrip.json', image)
assert meta.read_bytes() == (WORK / 'metadata-roundtrip.json').read_bytes() and image.read_bytes()[:offset] == data[:offset]
assert 'cudy,lt500-v2' in json.loads(meta.read_text())['supported_devices']
assert image.stat().st_size <= 15872 * 1024
check = WORK / 'roundtrip'
run('unsquashfs', '-no-progress', '-o', offset, '-d', check, image, stdout=subprocess.DEVNULL)
assert fingerprint(check) == after
(out_manifest := OUT / 'openwrt-ramips-mt76x8-cudy_lt500-v2.manifest').write_text(''.join(f'{n} - {versions[n]}\n' for n in sorted(versions)))
profiles = json.loads((original / 'profiles.json').read_text())
profile = profiles['profiles']['cudy_lt500-v2']
profile['images'] = [x for x in profile['images'] if x['type'] == 'sysupgrade']
assert len(profile['images']) == 1
profile['images'][0].update(name=image.name, sha256=sha(image), size=image.stat().st_size)
(OUT / 'profiles.json').write_text(json.dumps(profiles, indent=2) + '\n')
info = dict(release=TAG, build_commit=os.environ['GITHUB_SHA'], base='v2.0-zapret-rc8', openwrt='23.05.5',
            kernel=versions['kernel'], unchanged_kernel_bytes=offset,
            unchanged_kmods=sum(n.startswith('kmod-') for n in versions), firmware_sha256=sha(image),
            firmware_bytes=image.stat().st_size, manager=PKG_VERSION, manager_source=COMMIT,
            steer=versions['steer-core'], steer_package_sha256=sha(steer_asset),
            warp='AmneziaWG I1 via Zapret Manager', awg='2.8.1', net1='1.19.2 (core)', hardware_tested=False,
            checks=['kernel ABI', 'SquashFS roundtrip', 'ROM first boot', 'LuCI payload and Web UI', 'WARP state recovery', 'MIPS signed seed migration'])
(OUT / 'BUILD-INFO.json').write_text(json.dumps(info, indent=2) + '\n')
notes = (REPO / 'docs/LT500v2-RC10-INSTALL-RU.md').read_text().replace('@SHA256@', sha(image)).replace('@BYTES@', str(image.stat().st_size))
(OUT / 'INSTALL-RC10-RU.md').write_text(notes)
(OUT / 'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in sorted(OUT.iterdir())))
bundle = OUT / 'LT500v2-OpenWrt-23.05.5-RC10-zapret-bundle.zip'
with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for p in sorted(OUT.iterdir()):
        if p != bundle:
            z.write(p, p.name)
(OUT / (bundle.name + '.sha256')).write_text(f'{sha(bundle)}  {bundle.name}\n')
print(json.dumps(info, indent=2))
