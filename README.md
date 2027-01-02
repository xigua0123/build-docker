# build-docker

统一构建并发布 Docker 镜像到 Docker Hub（`xigua0123`）的打包仓库，支持 `linux/amd64` + `linux/arm64`。三个上游组件按 commit SHA 自动检查更新；`jdbot` 源码在独立 `jdbot` 分支维护，由该分支 push 触发 `main` 上的构建流程。

## 组件与镜像

| 目录 / 文件 | 镜像 | 上游 / 构建方式 |
|---|---|---|
| `IPv6ProxyPool/` | `xigua0123/ipv6-proxy-pool` | 跟踪 `stmtc233/ipv6-proxy-pool`（`main`）；提供 host / macvlan 两套 compose |
| `Dirige/Dockerfile` | `xigua0123/embyproxy-dirige` | 跟踪 `Dirige/EMBY_CF`（`master`，`relay/` 0.3.2-private）；构建前执行 `go test -race` |
| `MakkaPakka/Dockerfile` | `xigua0123/embyproxy-makkapakka` | 跟踪 `MakkaPakka518/EmbyProxy-VPS`（`main`） |
| `jdbot/Dockerfile` | `xigua0123/jdbot` | 源码在 `jdbot` 分支（孤儿分支，分支根目录即项目），push 时经 `workflow_call` 调用本分支构建工作流 |
| `.github/workflows/backup-upstream.yml` | — | 维护 `backup` 分支，归档三个上游源码 |
| `.cache/*_sha.txt` | — | 三个上游已构建 commit SHA（需纳入版本控制） |

## 自动构建

- 触发：上游 HEAD 变化（北京时间 14:00 Dirige、14:10 MakkaPakka、14:20 IPv6 Proxy Pool）、`main` 对应目录变更、手动 Run workflow（可勾选 `force`）；`jdbot` 由分支 push 自动触发。
- 标签：`latest` 与 `YYYYMMDD`（构建当天北京时间日期）；Secrets 需配置 `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN`。
- 备份：每天北京时间 14:30 检查三个上游，有变化则下载源码 `tar.gz` 到 `backup` 分支的 `<组件>/backup/YYYY-MM-DD.tar.gz`，并更新 `.sha`；每组件保留最近 5 份。`main` 分支不含归档。

## IPv6 Proxy Pool 部署（适配 ifox 按 PIN 固定出口）

两套 compose 二选一，不可同时运行；均需 `privileged: true`（操作网卡 IPv6，可按需收敛为 `cap_add: [NET_ADMIN]`）。

**方式一：host 版（默认）**

```bash
cd IPv6ProxyPool
# 如需修改网卡名或端口：cp .env.example .env 后编辑
docker compose up -d
```

- `network_mode: host`，共享宿主机网络；`TZ=Asia/Shanghai`、`NETWORK_NAME=eth0`、`PORT=1080` 可通过 `.env` 覆盖。
- 固定 IPv6 DNS（`2400:3200::1`、`2400:3200:baba::1`、`2402:4e00::`）以避免网关 fake-ip 劫持剥离 AAAA 导致回退 IPv4；可用 `docker exec ipv6-proxy-pool nslookup -type=AAAA api6.ipify.org` 验证。
- host 版无独立 IPv4，直接用宿主机 `NETWORK_NAME` 网卡的 IPv4；1080 端口需用防火墙限制来源。
- 镜像内置守护：`MODE=nic`、`SELECT=hash`、`IPV4=on`、`ADD_IP_COUNT=50`、`IP_TTL_HOURS=12`、`PREFIX_CHECK_INTERVAL=60`；每 12 小时整池轮换，上游 `/64` 变化时自动重建。

**方式二：macvlan 版（复用已有 `psyduck` 网络，固定 IPv4）**

```bash
cd IPv6ProxyPool
PREFIX=240e:331:37e7:b401::/64 docker compose -f docker-compose.macvlan.yml up -d
```

- 必填 `PREFIX`（宿主机当前公网 IPv6 `/64`）；`MODE=anyipv6`、`ANYIPV6_LOCAL_ROUTE=y`、`MACVLAN_IP=192.168.10.240`、`MACVLAN_NET=psyduck`、`PORT=1080` 可在 `.env` 覆盖。
- 容器与宿主机本机默认不互通；ifox 需部署在局域网其他机器上访问 `MACVLAN_IP:PORT`。

**ifox 后台填写：**

```text
RelayPoolURL           = socks5h://<宿主机局域网IP>:1080
RelayPoolNoAuth        = false
RelayPoolPassword      = ifox
RelayPoolPinUserFormat = {pin}
```

## 其他组件

- **Dirige**：由上游 `relay/` 源码静态编译，首次启动自动生成 `0600` 权限的 `/etc/emby-relay/config.json` 与随机密钥；建议挂载持久化目录。
- **MakkaPakka**：以非 root `node` 用户运行，仅 `/app/data` 可写；首次启动生成 `adminToken: changeme_please`，部署后请立即修改。
- **jdbot**：Telegram 凭据下发机器人，详见 `jdbot` 分支的 `README.md`（本地目录 `E:\GitHub\build-docker\jdbot`）。
