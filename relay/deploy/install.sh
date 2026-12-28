#!/bin/sh
set -eu
umask 077
[ "$#" = 2 ] || { echo 'usage: install.sh BINARY CONFIG' >&2; exit 1; }
root=${DESTDIR:-}
case "$root" in /|*..*) exit 1;; ""|/*) ;; *) exit 1;; esac
name=ccdesk-relay
dir=$root/opt/$name
unit=$root/etc/systemd/system/$name.service
src=$(dirname "$0")/$name.service
confdir=$(dirname "$2")
for file in "$1" "$2" "$confdir/relay.key" "$confdir/relay.crt"; do
    [ -f "$file" ] && [ ! -L "$file" ] || { echo 'missing or invalid source file' >&2; exit 1; }
done
if [ -n "$root" ]; then
    mkdir -p "$root/opt" "$root/etc/systemd/system"
else
    [ "$(id -u)" = 0 ] || exit 1
fi
if [ -f "$dir/.installed" ] && [ ! -L "$dir" ] && [ ! -L "$unit" ] && cmp -s "$src" "$unit"; then
    cmp -s "$confdir/relay.key" "$dir/relay.key" &&
    cmp -s "$confdir/relay.crt" "$dir/relay.crt" &&
    cmp -s "$1" "$dir/relay" && cmp -s "$2" "$dir/config.json" || {
        echo "different installation exists" >&2; exit 1
    }
    if [ -z "$root" ]; then
        [ "$(cat "$dir/.installed")" = "$(id -u "$name")" ] || exit 1
        systemctl is-active --quiet "$name.service" && exit 0
    else
        [ "$(cat "$dir/.installed")" = staged ] || exit 1
    fi
    "$dir/relay" check -c "$dir/config.json"
    if [ -z "$root" ]; then systemctl start "$name.service"; fi
    exit 0
fi
if [ -e "$dir" ] || [ -L "$dir" ] || [ -e "$unit" ] || [ -L "$unit" ]; then
    echo 'installation path occupied' >&2; exit 1
fi
"$1" check -c "$2"
if [ -z "$root" ]; then
    if getent passwd "$name" >/dev/null || systemctl cat "$name.service" >/dev/null 2>&1; then
        echo 'user or service exists' >&2; exit 1
    fi
fi
mkdir -m 755 "$dir"
user_created=no
unit_created=no
rollback() {
    if [ "$unit_created" = yes ]; then
        if [ -z "$root" ]; then
            systemctl stop "$name.service" || :
            systemctl disable "$name.service" || :
        fi
        rm -f "$unit"
        if [ -z "$root" ]; then systemctl daemon-reload || :; fi
    fi
    rm -f "$dir/relay" "$dir/config.json" "$dir/relay.key" "$dir/relay.crt" "$dir/.installed"
    rmdir "$dir"
    if [ "$user_created" = yes ]; then userdel "$name"; fi
}
trap rollback EXIT
install -m 755 "$1" "$dir/relay"
install -m 600 "$2" "$dir/config.json"
install -m 600 "$confdir/relay.key" "$dir/relay.key"
install -m 600 "$confdir/relay.crt" "$dir/relay.crt"
"$dir/relay" check -c "$dir/config.json"
if [ -z "$root" ]; then
    useradd -r -M -N -d "$dir" -s /sbin/nologin "$name"
    user_created=yes
    chown "$name" "$dir/config.json" "$dir/relay.key" "$dir/relay.crt"
    id -u "$name" > "$dir/.installed"
else
    echo staged > "$dir/.installed"
fi
(set -C; cat "$src" > "$unit")
unit_created=yes
chmod 644 "$unit"
if [ -z "$root" ]; then
    systemctl daemon-reload
    systemctl enable "$name.service"
    systemctl start "$name.service"
    systemctl is-active --quiet "$name.service"
fi
trap - EXIT
