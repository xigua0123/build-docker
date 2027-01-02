# jdbot

自用的 Telegram 机器人，把收到的京东 CK / wskey / jskey 凭据解析后同步到青龙面板环境变量，并提供 `/cron` 置顶任务按钮。无 Web 服务、无数据库、无入站端口，只需出站访问 Telegram 与青龙（可配代理）；Python 3.10+。

源码维护在 `xigua0123/build-docker` 的 `jdbot` 分支（孤儿分支，分支根目录即项目本体）。镜像 `xigua0123/jdbot:latest`（amd64 / arm64）由 `main` 分支的 `.github/workflows/build-jdbot.yml` 与 `jdbot/Dockerfile` 构建；推送到 `jdbot` 分支会通过本分支的轻量工作流自动触发构建。

## 核心功能

- **仅三类回复**：入库成功汇总「青龙凭据处理完成：...」、青龙错误/按钮失效的简短提示、白名单外提示（`TG_ReplyUnauthorized=true`）；闲聊与无法识别的消息全部静默
- Telegram 长轮询 `getUpdates`；启动用 `getMe` 校验 token/代理、`deleteWebhook` 清理 webhook，失败退避（含 429 `retry_after`），offset 原子写入 `data/tg_offset.txt`
- 白名单 `TG_AllowedUsers` 仅显式匹配数字用户 ID 或用户名（可带 `@`，忽略大小写），无通配符；留空启动报错
- 凭据规则：`pin=` 与 `pt_pin=` 均可与 `pt_key=` 或 `wskey=` / `jskey=` 配对；键长度 `<20` 视为无效；支持 JSON 与 `|` 分隔的 `WSKEY_JSKEY_KEYWORDS` 关键字改写（默认空）
  - CK → `JD_COOKIE`：`pt_pin=<urlencoded>;pt_key=...;`
  - wskey/jskey → `JD_WSCK`：`pin=...;wskey=...;` 或 `pin=...;jskey=...;`（命中关键字或原文写 `jskey=` 时改写为 `jskey`）
- 按 pin 匹配已有变量：只覆盖值，保留原备注与标签；禁用变量单独调用 `PUT /open/envs/enable` 启用；未命中才新增（备注写 pin）
- `/cron`：返回青龙**置顶任务**（`isPinned=1`）按钮与「取消」按钮；点击任务后运行（`PUT /open/crons/run`）并把原消息编辑为「已触发任务 X」，点击取消编辑为「已取消」
- 无 pin 凭据：`wskey` / `jskey` 列出可分辨的 `JD_WSCK`，`pt_key` 列出可分辨的 `JD_COOKIE`，并附「取消」按钮
  - 按钮文字优先显示备注，否则显示原变量值中的完整 `pin` / `pt_pin`（不显示变量 ID）
  - 既无备注、值里也无 `pin` / `pt_pin` 的旧裸 token 变量不列出
  - 点击变量按钮仅替换 token，pin 只从原变量值中解析 `pin=` / `pt_pin=`（**不取备注**），保留原键名（命中关键字时改写为 `jskey`）；点选或取消后该批按钮全部失效
  - 回调数据不含 token，按钮 10 分钟内单次有效
- 日志对 `pt_key` / `wskey` / `jskey` 脱敏，并关闭 `httpx` 的 INFO 请求日志（避免打印含 bot token 的 URL）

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

`docker-compose.yml` 仅挂载 `./data:/app/data`（保存 `Config.yaml` 与 `tg_offset.txt`），`logging` 限制 json-file 日志为单文件 10 MB、最多 3 个。青龙如运行在宿主机，`QL_URL` 不要写 `127.0.0.1`，应填宿主机/局域网 IP，如 `http://192.168.10.240:5700`。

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

青龙凭据也可改用静态 `QL_Token`，与 `QL_ClientID` + `QL_ClientSecret` 二选一；两者都填时优先 `QL_Token`（静态 token 过期需手动更新）。青龙应用权限：凭据入库需 `envs`；使用 `/cron` 需 `crons`。启动连通性自检只调用 `GET /open/envs`。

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

## 最小使用示例

发送带 pin 的凭据（`<...>` 为占位符）：

```text
pin=<pin>;pt_key=<token>;
```

写入 `JD_COOKIE`：`pt_pin=<pin>;pt_key=<token>;`，机器人只回复「青龙凭据处理完成：...」。

发送 `pin=<pin>;wskey=<token>;` 写入 `JD_WSCK`：`pin=<pin>;wskey=<token>;`（命中关键字时写为 `jskey`）。

只发送 `wskey=<token>;`（没有 pin）：机器人返回可分辨的 `JD_WSCK` 变量按钮与「取消」按钮，按钮显示备注或值中的完整 pin；点选后仅替换 token，pin 取自原变量值，不取备注。

发送 `/cron`：返回青龙置顶任务按钮与「取消」按钮，点选任务后运行并将消息改为「已触发任务 X」。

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
    ├── telegram.py            # Telegram 长轮询、按钮回调与消息发送
    ├── bot.py                 # 白名单、消息处理与按钮回调
    ├── credentials.py         # 凭据解析、青龙下发与无 pin 替换
    ├── jd_common.py           # CK / wskey / jskey 解析规则
    ├── qinglong.py            # 青龙 OpenAPI 客户端
    ├── security.py            # 白名单判定
    └── http.py                # httpx 客户端工厂
```
