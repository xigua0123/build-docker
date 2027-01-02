# jdbot

jdbot 项目的长期维护位置：托管于 [xigua0123/build-docker](https://github.com/xigua0123/build-docker) 仓库的 **`jdbot` 分支**（孤儿分支，分支根目录即项目本体，与 main 历史无关）。jdbot 为纯 Python 代码项目；镜像构建逻辑与 Dockerfile 位于 main 分支的 `.github/workflows/build-jdbot.yml` / `jdbot/Dockerfile`，jdbot 分支仅保留一个轻量触发工作流 `.github/workflows/build-jdbot.yml`：推送到 `jdbot` 分支时自动调用 main 上的构建流程（多架构镜像推送 Docker Hub），也可在 Actions 页手动触发；main 分支不含本项目源码。

极简 Telegram 机器人 → 青龙面板凭据下发工具。从 ifox-send（源自 ifox 本体）拆出，**只保留 Telegram 长轮询渠道与 CK / wskey / jskey 的解析、校验与青龙同步能力**，解析规则与原项目一致（原本内置的“特价”关键字规则已移除，改为配置文件项 `WSKEY_JSKEY_KEYWORDS` 控制，详见下文）。

仅面向**局域网**使用：无 Web 服务、无数据库、无公网部署要求（Telegram API 出站访问可配代理）。运行环境要求 Python 3.10+。

## 功能

- Telegram 长轮询收消息（`getUpdates`，offset 原子持久化到 `data/tg_offset.txt`，处理完一条落盘一条）
- 轮询失败自动退避：网络异常 / API 返回 `ok:false`（token 错误 401、webhook 冲突 409、限流 429 等）指数退避 2s→60s，429 遵循 `retry_after`，不会空转刷请求
- 启动自检：`getMe` 校验 token 与代理连通性（失败直接退出并提示），`deleteWebhook` 清理已有 webhook 避免 `getUpdates` 409
- `TG_OnlyToday: true`（默认开启）：只处理当天（运行机器本地时区 00:00 起）的消息，离线期间积压的旧消息跳过不处理（offset 照常推进，不会重复拉取）。设为 `false` 时首次启动会处理 Telegram 保留的约 24 小时历史消息
- 白名单 `TG_AllowedUsers`：支持 Telegram 数字用户 ID 或用户名（可带 `@`，忽略大小写），逗号分隔；仅显式匹配、无通配符；留空 = 拒绝所有人（启动校验报错）。白名单外用户默认静默丢弃（仅记日志），可用 `TG_ReplyUnauthorized: true` 打开“无权访问”提示回复
- 指令只有 `/ck`：支持群聊 `/ck@机器人名 <内容>`、行首 `@机器人 /ck <内容>`，也支持 `/ck` 后直接换行粘贴多行凭据；解析凭据写入青龙，**成功入库后自动运行青龙内指定定时任务或脚本**（`CK_RunCronIDs` / `CK_RunScript` 配置）；入库摘要与联动执行结果（含失败原因）会一起回复，联动失败不会掩盖入库结果
- 直接发送凭据文本 / JSON（不含 `/ck` 前缀）也会入库但不触发联动任务；群聊里的非凭据闲聊不回复，避免刷屏
- 收到的文本 / JSON 按 ifox 同源规则解析 CK / wskey / jskey，自动写入青龙环境变量：
  - CK → `JD_COOKIE`：输入 `pt_pin=...;pt_key=...;` 或 `pin=...;pt_key=...;`（任意顺序）统一识别为 CK，输出 `pt_pin=<urlencoded>;pt_key=...;`
  - **wskey / jskey 统一写完整文本** → `JD_WSCK`：输入 `pin=...;wskey=...;` 或 `pt_pin=...;wskey=...;` 统一识别为 wskey，按规则输出 `pin=...;wskey=...;` 或 `pin=...;jskey=...;`
  - **wskey → jskey 关键字改写**：由配置 `WSKEY_JSKEY_KEYWORDS`（`|` 分隔）控制；命中关键字或原文写成 `jskey=` 时改写为 `pin=xxx;jskey=xxx;`，见下文
  - 按 pin 匹配已有环境变量：命中时**只覆盖变量值**（`PUT /open/envs` 仅提交 `id/name/value`，原有备注 remarks、标签 labels 保持不变）；若原变量处于禁用状态，再调用 `PUT /open/envs/enable`（请求体为 ID 数组）将其重新启用，同样不动备注与标签；未命中才新增（新变量备注写 pin），不产生重复。旧版只存裸 token 的 `JD_WSCK` 也会按 token 相等识别并只更新值
- 日志脱敏：`pt_key` / `wskey` / `jskey` 自动打码（普通 `key=value` 与 JSON `"key":"value"` 两种写法均覆盖），只保留 pin

## 解析规则（与 ifox 同源）

- 独立键名匹配（`TOKEN_RE`），自动过滤 `whwswswws=`、`unionwsws=`、`sdtoken=`、`jmafinger` 等噪声片段
- `pt_key` 与 `pt_pin`、`wskey`/`jskey` 与 `pin`/`pt_pin` 按位置就近配对（间隔 ≤240，超长噪声有兜底配对）
- `pt_key` / `wskey` / `jskey` 长度 `< 20` 视为无效
- `pin` 支持 URL 编解码
- 支持 JSON：`[{"pin":..,"wskey":..}]`、`{"pt_key":..,"pt_pin":..}`、`{"pin":..,"jskey":..}`、`{"pin":..,"ck":..}`
- 青龙变量名可配置（`QL_CKEnvName` / `QL_WSCKEnvName`），默认 `JD_COOKIE` / `JD_WSCK`

### wskey → jskey 关键字改写：`WSKEY_JSKEY_KEYWORDS`

代码中**不再内置任何关键字**（原内置的“特价”规则已移除），是否改写完全由配置文件 `data/Config.yaml` 中的 `WSKEY_JSKEY_KEYWORDS` 决定。

| 项目 | 规则 |
|---|---|
| 配置项 | `WSKEY_JSKEY_KEYWORDS`，位于 `data/Config.yaml`（示例见 `config.example.yaml`） |
| 读取方式 | 启动时随 `Config` 加载；`jdbot/credentials.py` 的 `jskey_keywords_from_cfg(cfg)` 在每个入口（`/ck`、普通凭据消息、`ingest_to_qinglong`）读取并解析，无需重启外的手工操作 |
| 配置格式 | 关键字词用 `\|` 分隔（兼容全角 `｜`），例如 `"特价|促销|优惠"`；首尾空白忽略、空项丢弃、大小写不敏感去重（保序） |
| 默认值 | `""`（空）= 不按关键字触发；`config.example.yaml` 里给出示例值 `"特价"` |
| 匹配规则 | 对收到的整段消息文本（含 JSON 文本）做**子串匹配、忽略大小写**；任一所配关键字词出现在文本中即视为命中（对本次提取到的所有 wskey 条目生效） |
| 触发条件 | ① 文本命中任一关键字词；或 ② 条目原始写法是 `jskey=`（`jskey=` 识别与改写行为保留，不依赖关键字配置） |
| 输出格式 | 命中时统一输出 `pin=<pin>;jskey=<token>;`（`key_name="jskey"`）；未命中且原写法非 `jskey=` 时保持 `pin=<pin>;wskey=<token>;`（`key_name="wskey"`） |
| 去重/不重复前缀 | 输出值始终由 `pin` + 纯 `token` 重新拼装（若 token 本身是完整文本会先抽出纯 token），不会叠成 `pin=xxx;jskey=pin=xxx;...`；同一 `(类型, pin)` 只保留一条（先出现 `wskey=` 后又出现 `jskey=` 时优先保留 `jskey`）；写入青龙按 pin 命中更新，不重复新增变量 |

示例（`data/Config.yaml` 片段）：

```yaml
WSKEY_JSKEY_KEYWORDS: "特价|促销|优惠"
```

- 文本 `促销 pin=jd_a;wskey=WWW...;` → 命中“促销” → 输出 `pin=jd_a;jskey=WWW...;`
- 文本 `pin=jd_b;wskey=WWW...;`（不含任何关键字）→ 不命中 → 保持 `pin=jd_b;wskey=WWW...;`
- 文本 `pin=jd_c;jskey=WWW...;`（即使不含关键字）→ 按 `jskey=` 写成 `pin=jd_c;jskey=WWW...;`
- `WSKEY_JSKEY_KEYWORDS` 留空时，包含“特价”的普通 `wskey=` 文本也不会被改写（仅 `jskey=` 写法触发）

## 快速启动

```bash
git clone -b jdbot https://github.com/xigua0123/build-docker.git   # 或直接使用本地目录
cd build-docker
pip install -r requirements.txt
python main.py   # 首次运行会在 data/ 下自动复制生成 Config.yaml（必填项为空会提示后退出）
# 编辑 data/Config.yaml 填写 TG_BotToken、TG_AllowedUsers、QL_URL、QL_ClientID/Secret（或 QL_Token）
python main.py
```

首次启动若 `data/Config.yaml` 不存在，程序会自动从 `config.example.yaml` 复制一份模板；也可以手动复制：`copy config.example.yaml data\Config.yaml`（Linux / macOS：`cp config.example.yaml data/Config.yaml`）。

在 Telegram 中给机器人发消息即可：直接粘贴 wskey / CK 文本或 JSON 自动入库；`/ck <内容>` 入库成功后还会联动运行配置的任务/脚本。处理结果会回复到发起会话（含 pin 与环境变量名），建议在私聊中发送凭据，避免在群聊暴露。

## 配置来源

配置**只来自 `data/Config.yaml`**（程序不读取任何环境变量、没有路径覆盖开关）：默认位于项目根目录下的 `data/Config.yaml`，容器内固定为 `/app/data/Config.yaml`；轮询 offset 也存在同一目录的 `data/tg_offset.txt`。

### Docker Compose 部署

仓库根目录已包含 `docker-compose.yml`，使用 Docker Hub 镜像 `xigua0123/jdbot:latest`（支持 amd64 / arm64）。数据卷 `./data` 同时保存 `Config.yaml` 与 `tg_offset.txt`，**无需预先准备配置文件**：

```bash
docker compose up -d
docker compose logs -f jdbot
```

- 首次启动若 `data/Config.yaml` 不存在，镜像内的 `config.example.yaml` 会自动复制一份到 `/app/data/Config.yaml`（宿主机即 `./data/Config.yaml`）；此时必填项为空，容器会提示“已生成默认配置 ... 请填写后重新启动”并退出，属正常现象
- 编辑宿主机的 `data/Config.yaml` 填写 `TG_BotToken`、`TG_AllowedUsers`、`QL_URL`、青龙凭据后，执行 `docker compose restart jdbot`（或 `docker compose up -d`）即可
- 只挂载 `./data → /app/data`（保存 `Config.yaml` 与 `tg_offset.txt`），不再单独挂载配置文件；容器内默认读取 `/app/data/Config.yaml`
- 不需要映射任何端口（Telegram 长轮询只出站）；代理在 `data/Config.yaml` 的 `TG_Proxy` / `OutboundProxy` 配置
- 更新镜像：`docker compose pull && docker compose up -d`；`./data` 保留 `Config.yaml` 与 offset 不丢失
- `data/Config.yaml` 里的 `QL_URL` 不要写 `127.0.0.1`（容器内指向容器自己），应填宿主机/局域网 IP，如 `http://192.168.10.240:5700`

### data/Config.yaml 配置项参考

`config.example.yaml` 是配置模板，只保留简短的关键注释与示例值（YAML 原生支持 `#` 注释）；每个配置项的详细说明见下表与下方「配置细节」。示例中 `WSKEY_JSKEY_KEYWORDS` 为 `"特价"`，代码默认值为空：

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `TG_BotToken` | `""` | @BotFather 创建机器人的 token（必填） |
| `TG_AllowedUsers` | `""` | 入站白名单：Telegram 数字用户 ID 或用户名（可带 `@`），逗号分隔；仅显式匹配，无通配符；留空 = 拒绝所有人（启动校验报错） |
| `TG_ReplyUnauthorized` | `false` | 白名单外用户发消息时是否回复“无权访问”（默认静默丢弃） |
| `TG_PollingTimeout` | `10` | `getUpdates` 长轮询挂住时长（秒，1–60） |
| `TG_OnlyToday` | `true` | 只处理当天（本地时区 00:00 起）的消息，跳过离线积压的旧消息 |
| `TG_Proxy` | `""` | 访问 Telegram API 的代理；留空沿用 `OutboundProxy`；支持 `http://`、`https://`、`socks5://`、`socks5h://` |
| `OutboundProxy` | `""` | 全局出站代理 |
| `WSKEY_JSKEY_KEYWORDS` | `""` | wskey → jskey 改写关键字词，`\|` 分隔；留空则仅 `jskey=` 写法触发 |
| `QL_URL` | `""` | 青龙地址，如 `http://192.168.10.240:5700`（必填） |
| `QL_ClientID` / `QL_ClientSecret` | `""` | 青龙「系统设置 → 应用设置」创建应用获得，与 `QL_Token` 二选一 |
| `QL_Token` | `""` | 青龙静态 token（与 client_id/secret 二选一） |
| `QL_Proxy` | `""` | 访问青龙的代理（默认直连） |
| `QL_Timeout` | `15` | 青龙请求超时（秒，2–120） |
| `QL_CKEnvName` | `"JD_COOKIE"` | CK 写入的青龙环境变量名 |
| `QL_WSCKEnvName` | `"JD_WSCK"` | wskey / jskey 写入的青龙环境变量名 |
| `CK_RunCronIDs` | `""` | `/ck` 入库成功后联动运行的青龙定时任务 ID，逗号分隔（正整数），如 `"1,2"` |
| `CK_RunScript` | `""` | `/ck` 入库成功后联动运行的青龙脚本文件名，如 `"jd_ck.js"` |
| `CK_RunScriptPath` | `""` | 联动脚本所在目录（可选，默认青龙 scripts 根目录） |

**配置细节**

- **必填项**：`TG_BotToken`、`TG_AllowedUsers`、`QL_URL` 以及青龙凭据（`QL_ClientID` + `QL_ClientSecret` 或 `QL_Token`）；缺失时启动直接报错退出。`data/Config.yaml` 不存在时，首次启动会自动从 `config.example.yaml` 复制模板（父目录自动创建），随后因必填项为空报错退出并提示配置文件路径；填写后重新启动即可。
- **`TG_AllowedUsers`**：数字用户 ID 与用户名（忽略大小写、可带 `@`）都可写，支持逗号 / 分号 / 空白分隔（如 `123456789,@alice`）；仅按显式列出的值匹配，不支持任何通配符；留空 = 拒绝所有人（启动报错）。白名单外用户默认静默丢弃，仅记日志；`TG_ReplyUnauthorized: true` 时回复“无权访问”。
- **`TG_OnlyToday`**：按运行机器本地时区当天 00:00 判断，只处理当天消息，离线积压的旧消息跳过但 offset 照常推进，不会重复拉取；跨天 00:00 前一刻发出、稍晚到达的消息也可能被跳过；设为 `false` 时首次启动会处理 Telegram 保留的约 24 小时历史消息。
- **`TG_PollingTimeout` / `QL_Timeout`**：超出范围自动钳制（1–60 秒 / 2–120 秒），非数字回落默认值。
- **代理**：`TG_Proxy` 仅作用于 Telegram，留空回退 `OutboundProxy`；`QL_Proxy` 仅作用于青龙（留空直连）。`socks5h://` 会被自动转成 `socks5://` 交给 httpx；`TG_Proxy` / `OutboundProxy` 支持 `http://`、`https://`、`socks5://`、`socks5h://`。
- **`WSKEY_JSKEY_KEYWORDS`**：代码默认 `""`（不按关键字触发，仅 `jskey=` 写法触发改写）；示例配置写 `"特价"` 保留旧行为。匹配规则、输出格式与防重复说明见上文《wskey → jskey 关键字改写》。
- **青龙凭据**：`QL_ClientID` + `QL_ClientSecret` 来自青龙「系统设置 → 应用设置」；只入库凭据勾选 `envs` 权限，需要 `/ck` 联动任务/脚本再勾 `crons` / `scripts`。`QL_Token` 为静态 token，二选一；两者都填时优先使用 `QL_Token`。
- **`QL_CKEnvName` / `QL_WSCKEnvName`**：默认 `JD_COOKIE` / `JD_WSCK`。写入时按 pin 匹配已有环境变量：命中时只提交 `id / name / value` 覆盖值（不携带 `remarks` / `labels` / `status`，保留原备注与标签）；若原变量被禁用（`status != 0`），再调用 `PUT /open/envs/enable` 启用（`status=0`），仍不动备注与标签；未命中则新增（备注写 pin），不产生重复。旧版只存裸 token 的 `JD_WSCK` 也会按 token 相等识别并只更新值。
- **`CK_RunCronIDs` / `CK_RunScript` / `CK_RunScriptPath`**：只在 `/ck` 入库成功（所有解析条目都写入成功）后触发；直接发送凭据（不带 `/ck`）只入库不触发。`CK_RunCronIDs` 仅接受正整数，非法值会被忽略并在回复中提示；`CK_RunScriptPath` 留空用青龙 scripts 根目录；都不填则仅入库。
- **配置来源**：只读取 `data/Config.yaml`（容器内 `/app/data/Config.yaml`），不读取环境变量、不支持通过环境变量覆盖配置或改变配置/数据目录路径。
- **未知配置项与错误处理**：未识别的键（如拼写错误）启动时打印提示并忽略，不会报错退出；YAML 语法错误或顶层不是键值映射时报错退出。

### 代理（Alpine 等无法直连 Telegram 的环境）

长轮询的所有连接都是从本机主动发起的出站 HTTPS，Telegram 不会反向连本机，因此**只有出站代理、无需入站代理**。在 `TG_Proxy`（仅 Telegram）或 `OutboundProxy`（全局兜底）填代理地址即可，支持：

- `http://host:port` / `https://host:port`
- `socks5://host:port`（`socks5h://` 会被自动转换为 `socks5://`，与原项目行为一致）

启动时会用 `getMe` 实际走一遍代理验证连通性，失败会打印原因并以退出码 1 退出。

## 青龙权限

青龙「系统设置 → 应用设置」创建应用：

- 只入库凭据：勾选 **envs** 权限即可
- 需要 `/ck` 联动运行任务/脚本：额外勾选 **crons** / **scripts** 权限

## 运行与消息可靠性说明

- 每条 Telegram update 处理完成后，offset 以“临时文件 + 原子替换”写入 `data/tg_offset.txt`（at-least-once）；正常重启不会漏消息。极端情况下处理中崩溃、该条 update 会重放，凭据入库幂等，但 `/ck` 联动任务可能重复触发一次
- offset 文件损坏/丢失时按 0 处理，会重新拉取 Telegram 保留的近期更新（默认 `TG_OnlyToday: true` 会跳过当天之前的旧消息）
- `/ck` 入库成功的判定是“所有解析出的条目都写入成功”，存在失败条目时不触发联动任务
- 启动时青龙连通性检查失败**不会阻止**机器人启动（会打印 ERROR 日志），收到凭据时再返回具体青龙错误

## 目录结构

```
jdbot/
├── .github/workflows/
│   └── build-jdbot.yml   # 推送到 jdbot 分支时自动调用 main 上的镜像构建（workflow_call）
├── docker-compose.yml    # Docker Compose 部署（只挂载 data/，Config.yaml 自动生成其中）
├── main.py               # 入口：校验/生成配置 → Telegram 连通性检查 → 青龙测试 → 长轮询
├── config.example.yaml   # 默认配置模板（首次启动自动复制为 data/Config.yaml）
├── requirements.txt
└── jdbot/
    ├── config.py         # YAML 配置加载（支持 # 注释）、数值钳制与未知键检测
    ├── telegram.py       # Telegram 长轮询渠道（退避、启动检查、原子 offset、连接复用）
    ├── bot.py            # 白名单 + /ck 指令 + 凭据识别入口 + 联动任务
    ├── credentials.py    # CK/wskey/jskey → 青龙下发（解析同源；wskey 写完整文本；脱敏含 JSON）
    ├── qinglong.py       # 青龙 OpenAPI 客户端（envs / crons run / scripts run / test）
    ├── jd_common.py      # 解析规则（与 ifox-send / ifox 同源；关键字改写由配置传入）
    ├── http.py           # httpx 客户端工厂（原样保留）
    └── security.py       # 白名单判定（仅显式数字 ID / 用户名，无通配符）
```

## 与原项目的差异（按需求精简/调整）

- 只保留 Telegram 渠道（长轮询）；钉钉 / 企业微信渠道、Web 后台、FastAPI、sqlite、消息记录全部移除
- 指令只保留 `/ck`；`/help` `/ping` `/convert` `/cron` `/script` `/env` `/notify` `/cmd` 与普通文本转发青龙系统通知已移除
- **下发调整（应用户要求，与原项目不同）**：wskey 也写完整 `pin=..;wskey=..;` 文本（原项目普通 wskey 只写 token）
- **已移除 AutoConvertWskey**（GenToken 换 CK）及 H5ST 签名相关代码；`jd_wskey.py` / `h5st.py` 不再保留
- **已移除内置的“特价”关键字规则**：wskey → jskey 关键字改写完全由 `WSKEY_JSKEY_KEYWORDS` 配置控制（`|` 分隔、子串忽略大小写；留空则仅 `jskey=` 写法触发）；`jskey=` 的识别与改写行为保留
- 消息不落库，仅输出脱敏日志；轮询 offset 存文本文件
- 新增：启动 `getMe`/`deleteWebhook` 检查、轮询失败退避（含 429 `retry_after`）、用户名白名单、`/ck@bot` 与多行 `/ck` 支持、JSON 凭据日志脱敏、`TG_ReplyUnauthorized` 开关；配置只读 `data/Config.yaml`（已移除全部 `JDBOT_*` 环境变量覆盖与路径覆盖）；已有环境变量更新仅覆盖值（保留备注与标签，禁用变量单独调用 enable 接口启用）
