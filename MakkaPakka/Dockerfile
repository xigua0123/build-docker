# syntax=docker/dockerfile:1
FROM node:22-alpine

ENV TZ=Asia/Shanghai \
    PORT=3333

WORKDIR /app
COPY . ./

# server.js 仅在 /app/data 下写入 config.json / routes.json / stats.json；
# 使用 node 官方镜像内置的 node 用户运行，仅授予数据目录写权限。
RUN mkdir -p /app/data \
 && chown -R node:node /app/data

USER node
EXPOSE 3333
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD wget -qO- "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || exit 1

CMD ["node", "server.js"]
