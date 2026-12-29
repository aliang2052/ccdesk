#!/bin/sh
set -eu
umask 077
[ "$#" = 2 ] || { echo 'usage: install.sh BINARY CONFIG' >&2; exit 1; }
root=${DESTDIR:-}
case "$root" in /|*..*) exit 1;; ""|/*) ;; *) exit 1;; esac
name=ccdesk-relay
dir=$root/opt/$name
unit=$root/etc/systemd/system/$name.service
sock=$root/etc/systemd/system/$name.socket
src=$(dirname "$0")/$name.service
confdir=$(dirname "$2")
for file in "$1" "$2" "$confdir/relay.key" "$confdir/relay.crt"; do
    [ -f "$file" ] && [ ! -L "$file" ] || { echo 'missing or invalid source file' >&2; exit 1; }
done
addr=$(sed -n 's/.*"listen"[: ]*"\([^"]*\)".*/\1/p' "$2")
case "$addr" in *[!0-9A-Fa-f.:]*|'') case "$addr" in \[*\]:*) ;; *) echo 'bad listen address' >&2; exit 1;; esac;; esac
socket() { sed "s/@LISTEN@/$addr/" "$(dirname "$0")/$name.socket"; }
if [ -n "$root" ]; then
    mkdir -p "$root/opt" "$root/etc/systemd/system"
else
    [ "$(id -u)" = 0 ] || exit 1
fi
if [ -f "$dir/.installed" ] && [ ! -L "$dir" ] && [ ! -L "$unit" ] && [ ! -L "$sock" ] && cmp -s "$src" "$unit" && socket | cmp -s - "$sock"; then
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
    if [ -z "$root" ]; then systemctl start "$name.socket" "$name.service"; else "$dir/relay" check -c "$dir/config.json"; fi
    exit 0
fi
if [ -e "$dir" ] || [ -L "$dir" ] || [ -e "$unit" ] || [ -L "$unit" ] || [ -e "$sock" ] || [ -L "$sock" ]; then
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
            systemctl stop "$name.socket" "$name.service" || :
            systemctl disable "$name.socket" "$name.service" || :
        fi
        rm -f "$unit" "$sock"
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
    switch=su
    if command -v runuser >/dev/null 2>&1; then switch=runuser; fi
    (cd "$dir" && "$switch" -s /bin/sh -c 'exec ./relay check -c config.json' "$name") || {
        echo "$name 配置检查失败" >&2; exit 1
    }
    id -u "$name" > "$dir/.installed"
else
    echo staged > "$dir/.installed"
fi
(set -C; cat "$src" > "$unit")
unit_created=yes
(set -C; socket > "$sock")
chmod 644 "$unit" "$sock"
fail() { echo "$name: $*" >&2; exit 1; }

main_pid() {
    systemctl is-active --quiet "$name.service" || return 1
    value=$(systemctl show -p MainPID "$name.service") || return 1
    value=${value#MainPID=}
    case "$value" in ''|0*|*[!0-9]*) return 1;; esac
    echo "$value"
}

# v1 控制器可能合并挂载，混合模式下按控制器分别选择层级。
group_dir() {
    awk -v ctl="$1" '
        NR == FNR {
            split($0, a, ":")
            path = substr($0, length(a[1]) + length(a[2]) + 3)
            if (index("," a[2] ",", "," ctl ",")) legacy = path
            if ($0 ~ /^0::/) unified = path
            next
        }
        $4 == "/" {
            if (legacy && $(NF-2) == "cgroup" && index("," $NF ",", "," ctl ","))
                dir = $5 legacy
            if (!legacy && unified && $(NF-2) == "cgroup2") dir = $5 unified
        }
        END { if (!dir) exit 1; print dir }
    ' "$proc/cgroup" /proc/self/mountinfo
}

check_limits() {
    # 有的 systemd 编译时不带 seccomp，系统调用过滤不会生效；普通用户加零特权仍挡得住那些调用。
    nosec=0
    if systemctl --version | grep -q -e '-SECCOMP'; then nosec=1; fi
    awk -v uid="$(cat "$dir/.installed")" -v nosec="$nosec" '
        $1 == "Uid:" { user = ($2 == uid && $3 == uid && $4 == uid) }
        $1 == "CapEff:" { caps = ($2 ~ /^0+$/) }
        $1 == "NoNewPrivs:" { nnp = 1; if ($2 != 1) bad = bad " NoNewPrivs" }
        $1 == "Seccomp:" { sec = 1; if ($2 != 2) { if (nosec) sec = 0; else bad = bad " Seccomp" } }
        END {
            if (!user) bad = bad " Uid"
            if (!caps) bad = bad " CapEff"
            if (bad) { print "未生效：" bad; exit 1 }
            if (!nnp) print "提示：内核未提供 NoNewPrivs 字段"
            if (!sec) print "提示：这台机器不支持 Seccomp 过滤"
        }
    ' "$proc/status" >&2 || fail '权限限制检查失败'
    awk '/^Max open files / { ok = ($4 == 1024 && $5 == 1024) }
         END { exit !ok }' "$proc/limits" || fail 'Max open files 应为 1024'

    [ "$(readlink "$proc/ns/net")" != "$(readlink /proc/1/ns/net)" ] || fail '网络没有隔离'
    mem=$(group_dir memory) || fail '找不到 memory 控制组'
    cpu=$(group_dir cpu) || fail '找不到 cpu 控制组'
    limit=$mem/memory.limit_in_bytes
    [ -f "$limit" ] || limit=$mem/memory.max
    memory=$(cat "$limit") || fail '无法读取内存上限'
    awk -v m="$memory" 'BEGIN { exit !(m ~ /^[0-9]+$/ && m > 0 && m <= 134217728) }' ||
        fail "内存上限异常 ($memory)"
    if [ -f "$cpu/cpu.max" ]; then
        read -r quota period < "$cpu/cpu.max" || fail '无法读取 cpu.max'
    else
        quota=$(cat "$cpu/cpu.cfs_quota_us") || fail '无法读取 CPU 配额'
        period=$(cat "$cpu/cpu.cfs_period_us") || fail '无法读取 CPU 周期'
    fi
    percent=$(awk -v q="$quota" -v p="$period" 'BEGIN {
        if (q !~ /^[0-9]+$/ || p !~ /^[0-9]+$/ || q <= 0 || p <= 0 || 10*q > 3*p) exit 1
        printf "%g", 100*q/p
    }') || fail "CPU 上限异常 ($quota/$period)"
}

if [ -z "$root" ]; then
    systemctl daemon-reload
    systemctl enable "$name.socket" "$name.service"
    systemctl start "$name.socket" "$name.service"
    pid=$(main_pid) || fail '服务未运行或 MainPID 无效'
    proc=/proc/$pid
    # systemd 219 没有 NRestarts，用 MainPID 判断重启。
    for i in 1 2 3 4; do
        sleep 1
        [ "$(main_pid)" = "$pid" ] || fail '服务退出或 MainPID 改变'
    done
    check_limits
    [ "$(main_pid)" = "$pid" ] || fail '检查期间服务退出或 MainPID 改变'
fi
trap - EXIT
if [ -z "$root" ]; then
    echo "用户 $name，PID $pid，内存上限 $memory 字节，CPU 上限 $percent%"
fi
