# jdbot

自用的 Telegram 机器人，把收到的京东 CK / wskey / jskey 凭据解析后同步到青龙面板环境变量。无 Web 服务、无数据库、无入站端口，只需出站访问 Telegram 与青龙（可配代理）；Python 3.10+。

源码维护在 `xigua0123/build-docker` 的 `jdbot` 分支（孤儿分支，分支根目录即项目本体）。Docker 镜像 `xigua0123/jdbot:latest`（amd64 / arm64）由 `main` 分支的 `.github/workflows/build-jdbot.yml` 与 `jdbot/Dockerfile` 构建；推送到 `jdbot` 分支会通过本分支的轻量工作流自动触发构建。

## 核心功能

- Telegram 长轮询 `getUpdates`；启动用 `getMe` 校验 token/代理、`deleteWebhook` 清理 webhook，失败退避（含 429 `retry_after`），offset 原子写入 `data/tg_offset.txt`
- 白名单 `TG_AllowedUsers` 仅显式匹配数字用户 ID 或用户名（可带 `@`，忽略大小写），无通配符；留空拒绝所有并启动报错；白名单外默认静默丢弃
- 识别 `/ck <内容>`（支持 `/ck@机器人名`、行首 `@机器人 /ck`、多行粘贴）与普通凭据消息；`/ck` 入库全部成功后联动运行 `CK_RunCronIDs` / `CK_RunScript`
- 凭据规则：`pin=` 与 `pt_pin=` 均可与 `pt_key=` 或 `wskey=` / `jskey=` 配对；键长度 `<20` 视为无效；支持 JSON 与 `|` 分隔的关键字改写 `WSKEY_JSKEY_KEYWORDS`（默认空）
  - CK → `JD_COOKIE`：`pt_pin=<urlencoded>;pt_key=...;`
  - wskey/jskey → `JD_WSCK`：`pin=...;wskey=...;` 或 `pin=...;jskey=...;`（命中关键字或原文写 `jskey=` 时改写为 `jskey`）
- 按 pin 匹配已有变量：只覆盖值，保留原备注与标签；若变量被禁用则调用 `PUT /open/envs/enable` 启用；未命中才新增（备注写 pin）
- 日志对 `pt_key` / `wskey` / `jskey` 脱敏；`TG_OnlyToday: true` 时跳过当天 00:00 前的积压消息

## 安装与运行

**本地：**

```bash
pip install -r requirements.txt
python main.py   # 首次运行自动生成 data/Config.yaml，填写后重启
```

**Docker Compose：**

```bash
docker compose up -d
docker compose logs -f jdbot
# 首次会在 ./data 生成 Config.yaml；填写后执行 docker compose restart jdbot
```

`docker-compose.yml` 仅挂载 `./data:/app/data`（保存 `Config.yaml` 与 `tg_offset.txt`），不需要映射端口；镜像内已内置 `config.example.yaml`。青龙如运行在宿主机，`QL_URL` 不要写 `127.0.0.1`，应填宿主机/局域网 IP，如 `http://192.168.10.240:5700`。

## 配置

配置只来自 `data/Config.yaml`（容器内 `/app/data/Config.yaml`），不读取环境变量；首次缺失时从 `config.example.yaml` 自动复制模板。修改配置后**需重启生效**。YAML 原生支持 `#` 注释。

最小可用示例（占位值请替换）：

```yaml
TG_BotToken: "123456:YOUR_BOT_TOKEN"
TG_AllowedUsers: "123456789"        # 你的 Telegram 数字 ID 或用户名，逗号分隔
QL_URL: "http://192.168.10.240:5700"
QL_ClientID: "your-client-id"
QL_ClientSecret: "your-client-secret"
```

青龙凭据也可改用静态 `QL_Token`，与 `QL_ClientID` + `QL_ClientSecret` 二选一；两者都填时优先 `QL_Token`（静态 token 过期需手动更新）。

青龙应用权限：凭据入库需 `envs`；使用 `/ck` 联动任务/脚本时额外勾选 `crons` / `scripts`。启动连通性自检只调用 `GET /open/envs`。

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `TG_BotToken` | `""` | Telegram Bot token（必填） |
| `TG_AllowedUsers` | `""` | 白名单，数字 ID / 用户名，逗号分隔（必填，无通配符） |
| `TG_ReplyUnauthorized` | `false` | 白名单外用户是否回复“无权访问” |
| `TG_PollingTimeout` | `10` | `getUpdates` 长轮询时长（1–60 秒） |
| `TG_OnlyToday` | `true` | 只处理当天消息 |
| `TG_Proxy` / `OutboundProxy` | `""` | Telegram 代理 / 全局出站代理，支持 `http://`、`https://`、`socks5://`、`socks5h://` |
| `WSKEY_JSKEY_KEYWORDS` | `""` | wskey → jskey 改写关键字，`\|` 分隔，如 `"特价\|促销\|优惠"`；留空仅 `jskey=` 触发 |
| `QL_URL` | `""` | 青龙地址（必填） |
| `QL_ClientID` / `QL_ClientSecret` / `QL_Token` | `""` | 青龙应用凭据 / 静态 token |
| `QL_Proxy` / `QL_Timeout` | `""` / `15` | 青龙代理 / 超时（2–120 秒） |
| `QL_CKEnvName` / `QL_WSCKEnvName` | `JD_COOKIE` / `JD_WSCK` | CK 与 wskey/jskey 写入的环境变量名 |
| `CK_RunCronIDs` / `CK_RunScript` / `CK_RunScriptPath` | `""` | `/ck` 成功后联动的青龙任务 ID、脚本文件名与目录 |

## 最小使用示例

给机器人发送以下凭据（`<...>` 为省略的敏感值）：

```
pin=<pin>;pt_key=<token>;
```

写入青龙 `JD_COOKIE`：

```
pt_pin=<pin>;pt_key=<token>;
```

发送 `pin=<pin>;wskey=<token>;` 写入 `JD_WSCK`：`pin=<pin>;wskey=<token>;`；若原文写 `jskey=` 或命中 `WSKEY_JSKEY_KEYWORDS`，则写 `pin=<pin>;jskey=<token>;`。使用 `/ck <内容>` 会在入库成功后额外运行配置的联动任务/脚本。

## 目录结构

```
jdbot/
├── main.py                    # 入口：初始化配置 → 自检 → 长轮询
├── config.example.yaml        # 配置模板
├── docker-compose.yml         # 部署配置
├── requirements.txt           # httpx[socks]、PyYAML
├── .github/workflows/build-jdbot.yml  # 推送触发 main 上的镜像构建
└── jdbot/
    ├── config.py              # YAML 加载与校验
    ├── telegram.py            # Telegram 长轮询与消息发送
    ├── bot.py                 # 白名单、/ck 指令与联动任务
    ├── credentials.py         # 凭据解析与青龙下发
    ├── jd_common.py           # CK / wskey / jskey 解析规则
    ├── qinglong.py            # 青龙 OpenAPI 客户端
    ├── security.py            # 白名单判定
    └── http.py                # httpx 客户端工厂
```
