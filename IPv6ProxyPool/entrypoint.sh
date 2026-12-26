#!/bin/sh
# 将环境变量转换为上游 config.ini，并以非交互方式回答上游的启动提问。
# 适配 ifox：默认 select=hash（按 SOCKS5 用户名/PIN 固定 IPv6 出口）、ipv4=on。
set -eu

NETWORK_NAME="${NETWORK_NAME:-eth0}"
PORT="${PORT:-1080}"
LISTEN="${LISTEN:-0.0.0.0}"
MODE="${MODE:-nic}"
SELECT="${SELECT:-hash}"
PREFIX="${PREFIX:-}"
IPV4="${IPV4:-on}"
HOSTS="${HOSTS:-hosts}"

REMOVE_OLD_IPS="${REMOVE_OLD_IPS:-n}"
ADD_IPS="${ADD_IPS:-y}"
ADD_IP_COUNT="${ADD_IP_COUNT:-1000}"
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

if [ "$MODE" = "anyipv6" ]; then
    printf '%s\n' "$ANYIPV6_LOCAL_ROUTE" | /usr/local/bin/ipv6proxypool
elif [ "$ADD_IPS" = "y" ]; then
    printf '%s\n%s\n%s\n' "$REMOVE_OLD_IPS" "$ADD_IPS" "$ADD_IP_COUNT" | /usr/local/bin/ipv6proxypool
else
    printf '%s\n%s\n' "$REMOVE_OLD_IPS" "$ADD_IPS" | /usr/local/bin/ipv6proxypool
fi
