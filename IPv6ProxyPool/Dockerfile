# syntax=docker/dockerfile:1
# 从上游 stmtc233/ipv6-proxy-pool 源码构建；UPSTREAM_REF 由 GitHub Actions 传入 commit SHA
FROM golang:1.27-alpine AS builder

ARG UPSTREAM_REPO=https://github.com/stmtc233/ipv6-proxy-pool.git
ARG UPSTREAM_REF=main

RUN apk add --no-cache git ca-certificates

WORKDIR /src
RUN set -eu; \
    git init -q; \
    git remote add origin "${UPSTREAM_REPO}"; \
    if ! git fetch -q --depth 1 origin "${UPSTREAM_REF}"; then \
      echo "fallback: shallow fetch main"; \
      git fetch -q --depth 1 origin main; \
    fi; \
    git checkout -q FETCH_HEAD; \
    CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o /out/ipv6proxypool .

FROM alpine:3.22

# iproute2 提供完整 ip 命令（ip -batch 批量增删 IPv6 地址）；BusyBox ip 不支持 -batch
RUN apk add --no-cache iproute2 ca-certificates tzdata

WORKDIR /app
COPY --from=builder /out/ipv6proxypool /usr/local/bin/ipv6proxypool
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

ENV TZ=Asia/Shanghai

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD nc -z 127.0.0.1 "${PORT:-1080}" || exit 1

# 必须以 root 运行：需要修改网卡 IPv6 地址 / 添加 local 路由
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
