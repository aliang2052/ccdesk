#!/bin/sh
set -eu
root=${DESTDIR:-}
case "$root" in /|*..*) exit 1;; ""|/*) ;; *) exit 1;; esac
name=ccdesk-relay
dir=$root/opt/$name
unit=$root/etc/systemd/system/$name.service
sock=$root/etc/systemd/system/$name.socket
[ -e "$dir" ] || exit 0
[ ! -L "$dir" ] && [ -f "$dir/.installed" ] && [ ! -L "$unit" ] && [ ! -L "$sock" ] &&
    cmp -s "$(dirname "$0")/$name.service" "$unit" || {
    echo 'unknown installation, refusing to remove' >&2; exit 1
}
if [ -z "$root" ]; then
    [ "$(id -u)" = 0 ] && [ "$(cat "$dir/.installed")" = "$(id -u "$name")" ] || exit 1
    systemctl stop "$name.socket" "$name.service"
    systemctl disable "$name.socket" "$name.service"
    userdel "$name"
else
    [ "$(cat "$dir/.installed")" = staged ] || exit 1
fi
rm -f "$unit" "$sock" "$dir/relay" "$dir/config.json" "$dir/relay.key" "$dir/relay.crt" "$dir/.installed"
rmdir "$dir"
if [ -z "$root" ]; then systemctl daemon-reload; fi
