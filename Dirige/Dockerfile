# syntax=docker/dockerfile:1
# 直接由上游 Dirige/EMBY_CF 的 relay/ 加固版源码构建（0.3.2-private），
# 不再使用已弃用的 personal/bin/ 历史 0.3.0 预编译二进制。
FROM golang:1.24-alpine AS builder

ARG UPSTREAM_REPO=https://github.com/Dirige/EMBY_CF.git
ARG UPSTREAM_REF=main

RUN apk add --no-cache git ca-certificates

WORKDIR /src
RUN set -eu; \
    git init -q; \
    git remote add origin "${UPSTREAM_REPO}"; \
    if ! git fetch -q --depth 1 origin "${UPSTREAM_REF}"; then \
      echo "fallback: shallow fetch master"; \
      git fetch -q --depth 1 origin master; \
    fi; \
    git checkout -q FETCH_HEAD; \
    cd relay; \
    CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o /out/emby-relay .

FROM alpine:3.22

RUN apk add --no-cache ca-certificates tzdata

ENV TZ=Asia/Shanghai \
    EMBY_RELAY_CONFIG=/etc/emby-relay/config.json

WORKDIR /app
COPY --from=builder /out/emby-relay /usr/local/bin/emby-relay

# 沿用 /etc/emby-relay/config.json：旧版 0.3.0 配置可继续使用；
# 首次启动时程序自动生成 0600 权限配置与随机密钥，不会把密钥打印到日志。
VOLUME ["/etc/emby-relay"]
EXPOSE 2087

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD nc -z 127.0.0.1 2087 || exit 1

ENTRYPOINT ["/usr/local/bin/emby-relay"]
