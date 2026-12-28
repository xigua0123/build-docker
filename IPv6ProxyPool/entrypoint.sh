#!/bin/sh
# 将环境变量转换为上游 config.ini，并以非交互方式回答上游的启动提问。
# 适配 ifox：默认 select=hash（按 SOCKS5 用户名/PIN 固定 IPv6 出口）、ipv4=on。
# nic 模式守护：地址池每 IP_TTL_HOURS 小时整池轮换，上游 /64 前缀变化时自动重建。
set -eu

NETWORK_NAME="${NETWORK_NAME:-eth0}"
PORT="${PORT:-1080}"
LISTEN="${LISTEN:-0.0.0.0}"
MODE="${MODE:-nic}"
SELECT="${SELECT:-hash}"
PREFIX="${PREFIX:-}"
IPV4="${IPV4:-on}"
HOSTS="${HOSTS:-hosts}"

REMOVE_OLD_IPS="${REMOVE_OLD_IPS:-y}"
ADD_IPS="${ADD_IPS:-y}"
ADD_IP_COUNT="${ADD_IP_COUNT:-50}"
IP_TTL_HOURS="${IP_TTL_HOURS:-12}"
PREFIX_CHECK_INTERVAL="${PREFIX_CHECK_INTERVAL:-60}"
ANYIPV6_LOCAL_ROUTE="${ANYIPV6_LOCAL_ROUTE:-y}"
INTERACTIVE="${INTERACTIVE:-false}"

die() { echo "[entrypoint] $*" >&2; exit 1; }

case "$MODE" in nic|anyipv6) ;; *) die "MODE 只能是 nic 或 anyipv6，当前: $MODE" ;; esac
case "$SELECT" in sequential|random|hash) ;; *) die "SELECT 只能是 sequential/random/hash，当前: $SELECT" ;; esac
case "$IPV4" in on|off) ;; *) die "IPV4 只能是 on 或 off，当前: $IPV4" ;; esac
case "$REMOVE_OLD_IPS" in y|n) ;; *) die "REMOVE_OLD_IPS 只能是 y 或 n" ;; esac
case "$ADD_IPS" in y|n) ;; *) die "ADD_IPS 只能是 y 或 n" ;; esac
case "$ANYIPV6_LOCAL_ROUTE" in y|n) ;; *) die "ANYIPV6_LOCAL_ROUTE 只能是 y 或 n" ;; esac
case "$ADD_IP_COUNT" in ''|*[!0-9]*) die "ADD_IP_COUNT 必须是非负整数" ;; esac
case "$IP_TTL_HOURS" in ''|*[!0-9]*) die "IP_TTL_HOURS 必须是非负整数（0 表示禁用轮换）" ;; esac
case "$PREFIX_CHECK_INTERVAL" in ''|*[!0-9]*) die "PREFIX_CHECK_INTERVAL 必须是正整数（秒）" ;; esac
[ "$PREFIX_CHECK_INTERVAL" -gt 0 ] || die "PREFIX_CHECK_INTERVAL 必须大于 0"
case "$INTERACTIVE" in true|false) ;; *) die "INTERACTIVE 只能是 true 或 false" ;; esac

cat > /app/config.ini <<EOF
Networkname = ${NETWORK_NAME}
port = ${PORT}
listen = ${LISTEN}
mode = ${MODE}
select = ${SELECT}
prefix = ${PREFIX}
ipv4 = ${IPV4}
hosts = ${HOSTS}
EOF

echo "[entrypoint] MODE=$MODE SELECT=$SELECT NETWORK_NAME=$NETWORK_NAME LISTEN=$LISTEN PORT=$PORT IPV4=$IPV4"

if [ "$INTERACTIVE" = "true" ]; then
    exec /usr/local/bin/ipv6proxypool
fi

# 启动一次上游程序；remove_old 控制本次是否清理旧 /128 地址
run_pool() {
    remove_old="$1"
    if [ "$MODE" = "anyipv6" ]; then
        printf '%s\n' "$ANYIPV6_LOCAL_ROUTE" | /usr/local/bin/ipv6proxypool
    elif [ "$ADD_IPS" = "y" ]; then
        printf '%s\n%s\n%s\n' "$remove_old" "$ADD_IPS" "$ADD_IP_COUNT" | /usr/local/bin/ipv6proxypool
    else
        printf '%s\n%s\n' "$remove_old" "$ADD_IPS" | /usr/local/bin/ipv6proxypool
    fi
}

# 非 nic 模式（anyipv6）：前缀由 PREFIX 显式指定，无需守护轮换
if [ "$MODE" != "nic" ]; then
    run_pool "$REMOVE_OLD_IPS"
    exit 0
fi

# 读取网卡上第一个公网 /64 基准前缀（2000::/4 且掩码 < 128），忽略 /128 出口地址
current_prefix() {
    ip -6 addr show dev "$NETWORK_NAME" 2>/dev/null | awk '
        /inet6 / {
            split($2, a, "/")
            if (a[2] + 0 < 128 && a[1] ~ /^2[0-9a-f]/) {
                split(a[1], b, ":")
                print b[1] ":" b[2] ":" b[3] ":" b[4] "::/" a[2]
                exit
            }
        }'
}

# nic 模式守护循环：按 TTL 整池轮换，或在上游 /64 前缀变化时重建
pool_pid=
trap 'if [ -n "$pool_pid" ]; then kill "$pool_pid" 2>/dev/null || true; fi; exit 0' TERM INT

ttl_sec=$((IP_TTL_HOURS * 3600))
remove_old_first="$REMOVE_OLD_IPS"

while :; do
    echo "[entrypoint] starting pool (ADD_IP_COUNT=$ADD_IP_COUNT, REMOVE_OLD_IPS=$remove_old_first, TTL=${IP_TTL_HOURS}h)"
    run_pool "$remove_old_first" &
    pool_pid=$!
    start_ts=$(date +%s)
    last_check=$start_ts
    prefix=$(current_prefix)
    [ -n "$prefix" ] && echo "[entrypoint] current prefix: $prefix"

    # reason: 0=程序自行退出，1=TTL 到期，2=前缀变化
    reason=0
    while kill -0 "$pool_pid" 2>/dev/null; do
        sleep 1
        now=$(date +%s)
        if [ $((now - last_check)) -lt "$PREFIX_CHECK_INTERVAL" ] && \
           { [ "$ttl_sec" -eq 0 ] || [ $((now - start_ts)) -lt "$ttl_sec" ]; }; then
            continue
        fi
        last_check=$now
        cur=$(current_prefix)
        if [ -z "$cur" ]; then
            # /64 基准地址临时缺失，暂不重建以免启动失败
            continue
        fi
        if [ -z "$prefix" ]; then
            prefix="$cur"
            echo "[entrypoint] current prefix: $prefix"
            continue
        fi
        if [ "$cur" != "$prefix" ]; then
            echo "[entrypoint] prefix changed: $prefix -> $cur; rebuilding pool"
            reason=2
            break
        fi
        if [ "$ttl_sec" -gt 0 ] && [ $((now - start_ts)) -ge "$ttl_sec" ]; then
            echo "[entrypoint] pool TTL ${IP_TTL_HOURS}h expired; rebuilding pool"
            reason=1
            break
        fi
    done

    kill "$pool_pid" 2>/dev/null || true
    wait "$pool_pid" 2>/dev/null || true
    pool_pid=

    # 重建时强制清理旧 /128，避免地址累积或残留旧前缀
    remove_old_first=y
    if [ "$reason" -eq 0 ]; then
        echo "[entrypoint] proxy exited; retrying in 10s"
        sleep 10
    else
        sleep 2
    fi
done
