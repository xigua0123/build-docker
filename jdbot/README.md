# jdbot

极简 Telegram 机器人 → 青龙面板凭据下发工具。从 [ifox-send](../ifox-send)（源自 ifox 本体）拆出，**只保留 Telegram 长轮询渠道与 CK / wskey / jskey 的解析、校验与青龙同步能力**，解析规则与原项目完全一致（`jdbot/jd_common.py` 与原项目逐字节相同）。

仅面向**局域网**使用：无 Web 服务、无数据库、无公网部署要求（Telegram API 出站访问可配代理）。

## 功能

- Telegram 长轮询收消息（`getUpdates`，offset 持久化到 `data/tg_offset.txt`，重启不丢消息）
- `TG_OnlyToday: true`（默认开启）：只处理当天（运行机器本地时区 00:00 起）的消息，离线期间积压的旧消息跳过不处理（offset 照常推进，不会重复拉取）
- 收到的文本 / JSON 按 ifox 同源规则解析 CK / wskey / jskey，自动写入青龙环境变量：
  - CK → `JD_COOKIE`（值 `pt_key=..;pt_pin=<urlencoded>;`）
  - **wskey / jskey 统一写完整文本** → `JD_WSCK`（`pin=..;wskey=..;` 或 `pin=..;jskey=..;`）
  - 按 pin 匹配已有环境变量，命中更新、未命中新增，不产生重复
- 指令只有 `/ck`：解析凭据写入青龙，**成功入库后自动运行青龙内指定定时任务或脚本**（`CK_RunCronIDs` / `CK_RunScript` 配置）；直接发送凭据文本也会入库但不触发联动任务
- 日志脱敏：`pt_key` / `wskey` / `jskey` 自动打码，只保留 pin

## 解析规则（与 ifox 完全一致）

- 独立键名匹配（`TOKEN_RE`），自动过滤 `whwswswws=`、`unionwsws=`、`sdtoken=`、`jmafinger` 等噪声片段
- `pt_key` 与 `pt_pin`、`wskey`/`jskey` 与 `pin`/`pt_pin` 按位置就近配对（间隔 ≤240，超长噪声有兜底配对）
- `pt_key` / `wskey` / `jskey` 长度 `< 20` 视为无效
- `pin` 支持 URL 编解码
- 支持 JSON：`[{"pin":..,"wskey":..}]`、`{"pt_key":..,"pt_pin":..}`、`{"pin":..,"jskey":..}`、`{"pin":..,"ck":..}`
- 青龙变量名可配置（`QL_CKEnvName` / `QL_WSCKEnvName`），默认 `JD_COOKIE` / `JD_WSCK`

## 快速启动

```bash
cd E:\GitHub\jdbot
pip install -r requirements.txt
copy config.example.yaml config.yaml   # 填写 TG_BotToken、QL_URL、QL_ClientID/Secret（或 QL_Token）
python main.py
```

在 Telegram 中给机器人发消息即可：直接粘贴 wskey / CK 文本或 JSON 自动入库；`/ck <内容>` 入库成功后还会联动运行配置的任务/脚本。

环境变量覆盖（可选）：`JDBOT_TG_BOT_TOKEN` / `JDBOT_QL_URL` / `JDBOT_QL_CLIENT_ID` / `JDBOT_QL_CLIENT_SECRET` / `JDBOT_QL_TOKEN`；配置文件路径可用 `JDBOT_CONFIG` 指定。

## Docker 部署

```bash
cp config.example.yaml config.yaml   # 填好配置（或用 -e JDBOT_* 环境变量）
docker compose up -d                 # 本地构建并运行
# 或使用 Docker Hub 镜像（见下一节自动构建）
docker compose up -d                 # compose 里注释 build、打开 image 行
```

- 配置挂载：`./config.yaml:/app/config.yaml:ro`；offset 持久化：`./data:/app/data`
- 时区：默认 `Asia/Shanghai`（影响 `TG_OnlyToday` 的"当天"判定），可用 `-e TZ=...` 覆盖

## 构建与发布（build-docker 仓库规则）

本项目以 `jdbot/` 子目录并入 [build-docker](https://github.com/xigua0123/build-docker) 打包仓库，由根目录的 `.github/workflows/build-jdbot.yml` 统一构建：

- **触发**：`jdbot/**` 或工作流文件变更推送到 `main` / `jdbot` 分支时自动构建，Actions 页也可手动触发
- **产物**：多架构镜像（`linux/amd64` + `linux/arm64`）推送到 Docker Hub `xigua0123/jdbot`
- **标签**：`latest` + `YYYYMMDD`（北京时间构建日期，便于识别与回滚）
- **前置条件**：build-docker 仓库已配置 `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` Secrets（与其他组件共用）

### 代理（Alpine 等无法直连 Telegram 的环境）

长轮询的所有连接都是从本机主动发起的出站 HTTPS，Telegram 不会反向连本机，因此**只有出站代理、无需入站代理**。在 `TG_Proxy`（仅 Telegram）或 `OutboundProxy`（全局兜底）填代理地址即可，支持：

- `http://host:port` / `https://host:port`
- `socks5://host:port`（`socks5h://` 会被自动转换为 `socks5://`，与原项目行为一致）

## 青龙权限

青龙「系统设置 → 应用设置」创建应用：

- 只入库凭据：勾选 **envs** 权限即可
- 需要 `/ck` 联动运行任务/脚本：额外勾选 **crons** / **scripts** 权限

## 目录结构

```
jdbot/
├── main.py               # 入口：校验配置 → 测青龙连通性 → 长轮询
├── config.example.yaml   # 配置示例（复制为 config.yaml）
├── requirements.txt
├── Dockerfile            # python:3.13-slim 生产镜像（构建上下文 = 本目录）
├── docker-compose.yml    # 本地容器编排（挂载 config 与 data）
└── jdbot/                # 构建工作流在仓库根 .github/workflows/build-jdbot.yml
    ├── config.py         # YAML 配置加载与环境变量覆盖
    ├── telegram.py       # Telegram 长轮询渠道（与 ifox-send 同源精简）
    ├── bot.py            # 白名单 + /ck 指令 + 凭据识别入口 + 联动任务
    ├── credentials.py    # CK/wskey/jskey → 青龙下发（解析同源；wskey 写完整文本）
    ├── qinglong.py       # 青龙 OpenAPI 客户端（envs / crons run / scripts run / test）
    ├── jd_common.py      # 解析规则（与 ifox-send / ifox 逐字节一致）
    ├── http.py           # httpx 客户端工厂（原样保留）
    └── security.py       # 白名单判定
```

## 与原项目的差异（按需求精简/调整）

- 只保留 Telegram 渠道（长轮询）；钉钉 / 企业微信渠道、Web 后台、FastAPI、sqlite、消息记录全部移除
- 指令只保留 `/ck`；`/help` `/ping` `/convert` `/cron` `/script` `/env` `/notify` `/cmd` 与普通文本转发青龙系统通知已移除
- **下发调整（应用户要求，与原项目不同）**：wskey 也写完整 `pin=..;wskey=..;` 文本（原项目普通 wskey 只写 token）
- **已移除 AutoConvertWskey**（GenToken 换 CK）及 H5ST 签名相关代码；`jd_wskey.py` / `h5st.py` 不再保留
- 消息不落库，仅输出脱敏日志；轮询 offset 存文本文件
