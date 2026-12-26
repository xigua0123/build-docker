# build-docker

统一构建并自动发布 Docker 镜像到 Docker Hub（`xigua0123`）的打包仓库。每个组件独立跟踪上游 commit，仅在上游更新或本组件文件变更时重新构建 `linux/amd64` + `linux/arm64` 镜像。

## 目录结构

| 目录 / 文件 | 说明 | 镜像 |
|---|---|---|
| `IPv6ProxyPool/` | IPv6 SOCKS5 代理池，适配 ifox 按 PIN 固定出口 | `xigua0123/ipv6-proxy-pool` |
| `Dirige/Dockerfile` | Dirige `EMBY_CF` 的 `relay/` 加固版（0.3.2-private） | `xigua0123/embyproxy-dirige` |
| `MakkaPakka/Dockerfile` | MakkaPakka `EmbyProxy-VPS` | `xigua0123/embyproxy-makkapakka` |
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
- 镜像标签：`latest`、`upstream-<上游短 SHA>`、`sha-<短 SHA>`，便于回滚。
- 前置条件：仓库 Settings → Secrets and variables → Actions 中配置 `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN`（Read & Write）。

## 上游源码备份（backup 分支）

为防止上游删库，仓库另有独立的 `backup` 分支（孤儿分支，不含 `main` 的文件与历史），由 `.github/workflows/backup-upstream.yml` 自动维护：

- **备份方式**：每天北京时间 14:30 检查三个上游仓库的最新 commit；有变化时下载源码 `tar.gz`，按上游提交日期命名为 `YYYY-MM-DD.tar.gz`，存放于各组件 `<组件>/backup/` 目录，并在同目录 `.sha` 记录已备份的 commit SHA。
- **保留策略**：每个组件仅保留最近 5 个归档，更旧的自动清理；可手动运行该工作流立即备份。
- **本地同步**：`main` 分支不包含归档，本地 `remote.origin.fetch` 已限定为仅跟踪 `main`，GitHub Desktop 日常同步不会下载 `backup` 分支的大文件；本地磁盘上已存在的归档被 `.gitignore` 忽略，仍可留作离线备份。

## IPv6 Proxy Pool 部署（适配 ifox）

```bash
cd IPv6ProxyPool
cp .env.example .env   # 将 NETWORK_NAME 改为宿主机真实网卡名（ip -6 addr 查看）
docker compose up -d
```

### docker-compose.yml 简介

只定义了一个服务 `ipv6-proxy-pool`，关键点：

- `image`：默认 `${IPOOL_IMAGE:-xigua0123/ipv6-proxy-pool:latest}`，可通过 `.env` 覆盖；`restart: unless-stopped` 保证异常退出后自动重启。
- `network_mode: host`：直接共享宿主机网络栈，容器才能操作宿主机网卡上的 IPv6 前缀，ifox 也能通过宿主机局域网 IP 直连 1080 端口；bridge 网络无法做到。
- `cap_add: [NET_ADMIN, NET_RAW]`：批量添加 `/128` 地址、配置 local 路由所需权限；`ulimits.nofile` 提到 1048576 以支撑大地址池。
- `environment`：全部参数由同目录 `.env` 注入，核心为 `NETWORK_NAME`（网卡名）、`PORT`/`LISTEN`（监听地址）、`MODE`（`nic` / `anyipv6`）、`SELECT`（`hash` 固定出口）、`IPV4`、`ADD_IP_COUNT` 等；容器入口脚本据此生成 `config.ini` 并自动回答启动提问，无需交互。

默认 `MODE=nic`、`SELECT=hash`、`IPV4=on`、`LISTEN=0.0.0.0:1080`。若改用 `MODE=anyipv6`，需上游将整个前缀路由到本机；网关位于前缀内时添加 local 路由会导致断网。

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
