# build-docker

统一构建并自动发布 Docker 镜像到 Docker Hub（`xigua0123`）的打包仓库。每个组件独立跟踪上游 commit，仅在上游更新或本组件文件变更时重新构建 `linux/amd64` + `linux/arm64` 镜像。

## 目录结构

| 目录 / 文件 | 说明 | 镜像 |
|---|---|---|
| `IPv6ProxyPool/` | IPv6 SOCKS5 代理池，适配 ifox 按 PIN 固定出口 | `xigua0123/ipv6-proxy-pool` |
| `Dirige/Dockerfile` | Dirige `EMBY_CF` 的 `relay/` 加固版（0.3.2-private） | `xigua0123/embyproxy-dirige` |
| `MakkaPakka/Dockerfile` | MakkaPakka `EmbyProxy-VPS` | `xigua0123/embyproxy-makkapakka` |
| `jdbot/` | Telegram 机器人 → 青龙凭据下发（自有代码，无上游；wskey 解析规则与 ifox 同源） | `xigua0123/jdbot` |
| `.github/workflows/build-*.yml` | 各组件独立的检查、构建、推送工作流 | — |
| `.github/workflows/backup-upstream.yml` | 上游源码归档备份工作流，维护 `backup` 分支 | — |
| `.cache/*_sha.txt` | 上游已构建 commit SHA 记录（**必须纳入版本控制**） | — |
| `.gitignore` | 忽略本地 `*/backup/*.tar.gz`，归档由 `backup` 分支统一保存 | — |

## 上游仓库

| 组件 | 上游地址 | 跟踪分支 |
|---|---|---|
| IPv6 Proxy Pool | https://github.com/stmtc233/ipv6-proxy-pool | `main` |
| Dirige EmbyProxy | https://github.com/Dirige/EMBY_CF （`relay/` 目录） | `master` |
| MakkaPakka EmbyProxy | https://github.com/MakkaPakka518/EmbyProxy-VPS | `main` |

本打包仓库：https://github.com/xigua0123/build-docker

## 自动更新机制

- 定时检查：每天北京时间 14:00（Dirige）、14:10（MakkaPakka）、14:20（IPv6 Proxy Pool），错开以避免并发回写冲突。
- 触发方式：上游 commit 变化、本组件 `push`、手动运行工作流（可勾选 `force` 强制重打包）。
- 变更检测：比对上游分支 HEAD 与 `.cache/<组件>_sha.txt`；构建成功后由 `record` job 回写 SHA 并以 `[skip ci]` 提交。
- 镜像标签：`latest`、`YYYYMMDD`（构建当天的北京时间日期，如 `20261228`），按日期便于识别与回滚；此前已推送的 `upstream-*` / `sha-*` 旧标签仍保留在 Docker Hub 上，不再新增。
- 前置条件：仓库 Settings → Secrets and variables → Actions 中配置 `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN`（Read & Write）。

## 上游源码备份（backup 分支）

为防止上游删库，仓库另有独立的 `backup` 分支（孤儿分支，不含 `main` 的文件与历史），由 `.github/workflows/backup-upstream.yml` 自动维护：

- **备份方式**：每天北京时间 14:30 检查三个上游仓库的最新 commit；有变化时下载源码 `tar.gz`，按上游提交日期命名为 `YYYY-MM-DD.tar.gz`，存放于各组件 `<组件>/backup/` 目录，并在同目录 `.sha` 记录已备份的 commit SHA。
- **保留策略**：每个组件仅保留最近 5 个归档，更旧的自动清理；可手动运行该工作流立即备份。
- **本地同步**：`main` 分支不包含归档，本地 `remote.origin.fetch` 已限定为仅跟踪 `main`，GitHub Desktop 日常同步不会下载 `backup` 分支的大文件；本地磁盘上已存在的归档被 `.gitignore` 忽略，仍可留作离线备份。

## IPv6 Proxy Pool 部署（适配 ifox）

提供两套 compose 文件，按网络需求二选一，不可同时运行：

| 文件 | 网络方式 | IPv4 地址 | 适用 |
|---|---|---|---|
| `IPv6ProxyPool/docker-compose.yml` | `network_mode: host` | 无独立 IPv4，与宿主机共用 | 默认方案；ifox 与 Docker 宿主机同机或需宿主机本地访问 |
| `IPv6ProxyPool/docker-compose.macvlan.yml` | macvlan 复用已有 `psyduck` 网络 | 固定 `MACVLAN_IP`（如 `192.168.10.240`） | 已部署 `psyduck`（如 relayPool230），需要容器独立固定 IPv4 |

### 方式一：host 版（`docker-compose.yml`，默认）

使用 `network_mode: host`，容器与宿主机共享网络栈，直接继承宿主机网卡的 `/64` 与默认路由，无需预先创建任何 Docker 网络；ifox 通过宿主机局域网 IP 访问 `1080`。缺点是独占宿主机 1080 端口，且需用防火墙限制来源。

**IPv4 地址**：host 模式没有独立 IPv4，也没有 `ipv4_address` 参数；容器直接使用宿主机 `NETWORK_NAME` 网卡的 IPv4，在宿主机执行 `ip -4 addr show eth0`（或 `hostname -I`）即可确认，`RelayPoolURL` 填该地址与 `PORT`。容器内 `docker exec ipv6-proxy-pool ip -4 addr show eth0` 的输出与宿主机一致。

```bash
cd IPv6ProxyPool
# 如需修改网卡名或端口：cp .env.example .env 后编辑
docker compose up -d
```

#### host 版 compose 说明

- `image: xigua0123/ipv6-proxy-pool:latest`；`restart: unless-stopped` 保证异常退出后自动重启。
- `environment`：仅保留三项常需按机器调整的变量——`TZ`（日志时区）、`NETWORK_NAME`（宿主机持有公网 IPv6 `/64` 的网卡名，非 `eth0` 需改）、`PORT`（SOCKS5 端口，不用 1080 时改）。复制 `.env.example` 为 `.env` 即可覆盖，不改则使用默认值。
- 其余业务参数已内置于镜像 `entrypoint.sh` 默认值：`MODE=nic`、`SELECT=hash`、`IPV4=on`、`REMOVE_OLD_IPS=y`、`ADD_IPS=y`、`ADD_IP_COUNT=50`、`IP_TTL_HOURS=12`、`PREFIX_CHECK_INTERVAL=60`、`LISTEN=0.0.0.0`。如确需覆盖，在服务的 `environment:` 下追加对应变量（键名见 `.env.example` 注释）。若改用 `MODE=anyipv6`，需上游将整个前缀路由到本机；网关位于前缀内时添加 local 路由会导致断网。

#### 地址池自动维护（host 版 `nic` 模式）

镜像入口脚本内置守护循环，无需宿主机额外定时任务：

- **数量与清理**：每次仅生成 50 个 `/128` 出口地址，启动时先删除旧的 `/128`（`REMOVE_OLD_IPS=y`），避免多次重启累积。
- **过期轮换**：默认每 12 小时（`IP_TTL_HOURS`）整池轮换一次——删除全部旧 `/128` 并重新生成 50 个；设为 `0` 可禁用轮换。
- **前缀变动重建**：每 60 秒（`PREFIX_CHECK_INTERVAL`）读取 `NETWORK_NAME` 上第一个公网 `/64` 基准地址，与启动时记录的前缀比对；发现上游前缀变化（宽带重拨等）时，立即删除旧 `/128` 并重建地址池。若 `/64` 基准地址临时缺失，则等待其恢复后再重建。
- **连带影响**：`select=hash` 下出口地址由凭据哈希对池长度取模决定，整池轮换或前缀重建后同一 PIN 对应的出口 IPv6 会变化（单个轮换周期内仍固定）。重建期间代理有秒级中断。
- **前提**：`NETWORK_NAME` 上必须存在一个公网 `/64` 基准地址（通常由上游 RA 下发）；只剩 `/128` 出口地址时程序无法提取前缀。

### 运行权限（两套 compose 通用，默认均已包含）

程序通过 `ip -batch` 往 `NETWORK_NAME` 批量添加 `/128` 地址，需要网络管理权限；Docker 默认不授予 `NET_ADMIN`，且该权限无法写进镜像默认值，因此两套 compose 均默认启用 `privileged: true`：

```yaml
    privileged: true
```

特权模式一次性放开全部内核能力，与常见 IPv6 代理池（如 `relayPool230`）的部署方式一致，确定性最高；容器本身已需要 root 并修改网卡 IPv6 地址。若希望收敛为最小权限，可将上面一行替换为：

```yaml
    cap_add:
      - NET_ADMIN
```

`NET_RAW` 在 Docker 默认 capability 集合中已包含，无需重复声明；若收敛后出现 `RTNETLINK answers: Operation not permitted` 或绑定源地址失败，改回 `privileged: true` 即可。

### 方式二：macvlan 版（`docker-compose.macvlan.yml`，固定 IPv4）

适用于宿主机已存在 `psyduck` macvlan 网络（与 relayPool230 共用）、且需要容器拥有独立固定 IPv4（例如 `192.168.10.240`）的场景。Docker 不允许在同一 parent 网卡上创建子网重叠的第二个 macvlan 网络，因此本方案直接复用 `psyduck`，不再自建网络：

```bash
cd IPv6ProxyPool
# PREFIX 必填：宿主机当前公网 IPv6 /64（ip -6 addr show dev eth0 查看）
PREFIX=240e:331:37e7:b401::/64 docker compose -f docker-compose.macvlan.yml up -d
```

可调项（可直接改 yml 默认值，或写入 `.env` 覆盖）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `MACVLAN_NET` | `psyduck` | 外部 macvlan 网络名，须与宿主机已有网络一致 |
| `MACVLAN_IP` | `192.168.10.240` | 容器固定 IPv4，须在 `psyduck` 子网内且未被占用 |
| `PREFIX` | **必填** | 宿主机当前公网 IPv6 `/64`，如 `240e:331:37e7:b401::/64` |
| `ANYIPV6_LOCAL_ROUTE` | `y` | 是否添加 `ip -6 route replace local <PREFIX> dev lo` 以接收回包 |
| `PORT` | `1080` | SOCKS5 端口，可改为其他端口（如 4567） |

**为何复用 psyduck 时必须用 `MODE=anyipv6` + `PREFIX`**：`psyduck` 的 IPv6 子网是 ULA（`fdfa:5a35:6fce::/64`），而上游 `netif.GlobalIPv6` 只读取 `2000::/4` 的公网地址，容器内网卡没有公网 `/64` 地址时 `nic` 模式会直接报 `no IPv6 address with prefix length < 128 on eth0`。`anyipv6` 模式由 `PREFIX` 显式指定公网前缀，地址池为整个 `/64`，配合 `SELECT=hash` 仍可按 PIN 固定出口；启动时的 local 路由用于接收回包，当前默认网关为链路本地地址（`fe80::...`），不在公网 `/64` 内，不会冲突。

- **限制**：macvlan 容器与宿主机本机默认不互通，ifox 需部署在局域网其他机器上访问 `MACVLAN_IP:PORT`；若 ifox 与 Docker 宿主机在同一台机器上，请改用 host 版。上游仍须将该 `/64` 路由到宿主机所在链路（on-link / NDP 可达）；宽带 IPv6 前缀变动时需同步更新 `PREFIX`。

ifox / ifox-test 后台「系统配置 → IPv6 代理池」填写：

```text
RelayPoolURL           = socks5h://<宿主机局域网IP>:1080
RelayPoolNoAuth        = false
RelayPoolPassword      = ifox
RelayPoolPinUserFormat = {pin}
```

ifox 将京东 PIN 作为 SOCKS5 用户名发送，`select=hash` 使同一 PIN 恒定落到同一 IPv6 出口，无需修改 ifox 代码。host 网络下请通过防火墙限制 1080 端口的来源。

## 其他组件

- **Dirige**：由上游 `relay/` 源码静态编译，首次启动自动生成 0600 权限的 `/etc/emby-relay/config.json` 与随机密钥；配置目录建议挂载持久化卷。
- **MakkaPakka**：以非 root `node` 用户运行，仅 `/app/data` 可写；首次启动会生成默认 `adminToken: changeme_please`，部署后请立即修改。
- **jdbot**：Telegram 长轮询接收 CK / wskey / jskey，按 ifox 同源规则写入青龙 `JD_COOKIE` / `JD_WSCK`；`/ck` 成功入库后可联动运行青龙指定任务/脚本。部署方式、配置项与规则详见 [`jdbot/README.md`](jdbot/README.md)。
