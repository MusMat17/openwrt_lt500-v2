#!/bin/sh
# sysupgrade restores settings but does not run the package's live postinst.
# Migrate existing official plugins to the signed seed before starting Steer.
set -eu
STATE=/etc/steer/plugins/lt500-migration.sha256
[ -s /etc/steer/spec.json ] || [ -s /etc/steer/spec.yaml ] ||
    [ -s /etc/steer/plugins/state.json ] || [ -s /etc/steer/plugins/migrate.json ] || exit 0
EXPECTED="$(sha256sum /usr/sbin/steerd | awk '{print $1}')"
[ "$(cat "$STATE" 2>/dev/null || true)" != "$EXPECTED" ] || exit 0
# Runtime dependency checks expect both devices to exist.
modprobe tun >/dev/null 2>&1 || true
modprobe amneziawg >/dev/null 2>&1 || true
/usr/sbin/steer plugin migrate >/tmp/lt500-steer-migrate.log 2>&1
mkdir -p /etc/steer/plugins
printf '%s\n' "$EXPECTED" > "$STATE.new"
mv "$STATE.new" "$STATE"
