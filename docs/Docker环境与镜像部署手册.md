# 绿盟升级监控平台 — Docker 环境与镜像部署手册

- 文档日期：2026-12-27
- 适用系统：Ubuntu 22.04 LTS（jammy，x86_64），其他 Linux 发行版可参考第 1.2 节调整包管理命令
- 镜像仓库：`ghcr.io/shenliehuozhi/nsfocus-update-monitor`（GitHub Container Registry，公开可读）
- 应用端口：`9999`（容器内监听 `0.0.0.0:9999`）

---

## 1. Docker 环境安装

### 1.1 前置要求

| 项目 | 要求 |
|---|---|
| 系统 | Ubuntu 22.04 LTS / 20.04 LTS，内核 ≥ 5.10（推荐 5.15+） |
| CPU/内存 | ≥ 1 核 / ≥ 1 GiB（实测 1.6 GiB 内存可正常运行） |
| 磁盘 | ≥ 2 GiB 可用（镜像约 286 MB，另需预留数据库与日志空间） |
| 网络 | 可访问 `ghcr.io`；如拉 Docker Hub 镜像需可访问镜像加速源 |
| 端口 | 9999 未被占用（如已有旧版 systemd 服务，见第 4 节） |

### 1.2 安装 Docker Engine（Ubuntu 22.04，阿里云源）

国内服务器推荐使用阿里云 docker-ce 源；若网络可直接访问 `download.docker.com`，把源地址替换为 `https://download.docker.com/linux/ubuntu` 即可。

```bash
# 1) 安装依赖
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg

# 2) 添加 Docker 官方 GPG 公钥
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://mirrors.aliyun.com/docker-ce/linux/ubuntu/gpg \
  | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# 3) 添加稳定版 apt 源
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://mirrors.aliyun.com/docker-ce/linux/ubuntu $(lsb_release -cs) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# 4) 安装 Docker 引擎、Compose 插件与 Buildx
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
                        docker-buildx-plugin docker-compose-plugin

# 5) 设置开机自启并立即启动
sudo systemctl enable --now docker
```

### 1.3 验证安装

```bash
docker version                 # Client / Server 均应有版本号
docker compose version         # Docker Compose version v5.8.1
systemctl is-active docker     # active
systemctl is-enabled docker    # enabled
docker info                    # 检查 Storage Driver、Cgroup Driver、WARNING
```

本服务器实测版本（2026-12-26）：

| 组件 | 版本 |
|---|---|
| Docker Engine (CE) | 29.10.2 |
| Docker Compose | v5.8.1 |
| containerd | v2.4.3 |
| Buildx | 0.39.1 |
| 存储驱动 / Cgroup 驱动 | overlayfs / systemd |

### 1.4 常用运维命令

```bash
systemctl status docker              # 查看服务状态
systemctl restart docker             # 重启 Docker（会短暂影响运行中的容器）
docker system df                     # 查看镜像/容器/构建缓存占用
docker image prune                   # 清理悬空镜像
docker logs -f <容器名> --tail 100   # 跟踪容器日志
```

---

## 2. 镜像说明与拉取

### 2.1 自动化构建与 tag 策略

`.github/workflows/docker.yml` 在 **push 到 `master`** 或手动触发 `workflow_dispatch` 时自动构建镜像并推送到 GHCR，每次生成 3 个 tag：

| Tag 形式 | 含义 | 用途 |
|---|---|---|
| `latest` | 始终指向最新一次成功构建 | 快速体验、测试环境 |
| `YYYYMMDDTHHMM` | UTC 日期时间，精确到分钟，如 `20261226T1319` | 按发版时间追溯 |
| `sha-<40位commit>` | 精确到提交，如 `sha-7e7be1f234f806eae3267a138ea361787d4ebf84` | **生产环境推荐**，可重现部署与精确回滚 |

构建并行产物：`windows.yml` 生成的 Release tag 使用同样的 UTC 日期时间格式，便于与镜像 tag 对照。

### 2.2 拉取镜像

```bash
# 测试 / 体验
docker pull ghcr.io/shenliehuozhi/nsfocus-update-monitor:latest

# 生产推荐：固定 commit，避免 latest 漂移
docker pull ghcr.io/shenliehuozhi/nsfocus-update-monitor:sha-7e7be1f234f806eae3267a138ea361787d4ebf84

# 查看镜像摘要与大小
docker images --digests ghcr.io/shenliehuozhi/nsfocus-update-monitor
```

`latest` 随 `master` 推送而变化，运行时应以镜像标签为准，不要以文档中的快照为准：

```bash
docker image inspect ghcr.io/shenliehuozhi/nsfocus-update-monitor:latest \
  --format 'revision={{index .Config.Labels "org.opencontainers.image.revision"}} created={{index .Config.Labels "org.opencontainers.image.created"}}'
```

镜像约 291 MB，OCI 标签 `org.opencontainers.image.revision`、`org.opencontainers.image.source`、`org.opencontainers.image.created` 均已写入，可用上面的 `docker image inspect` 命令核对当前 `latest` 对应的源码 commit 与构建时间。

> 网络提示：本服务器访问 `registry-1.docker.io`（Docker Hub）超时，但 `ghcr.io` 正常，因此本项目镜像可直接拉取；如需拉取 Docker Hub 上的其他镜像，需要另外配置 `daemon.json` 的 `registry-mirrors`。

---

## 3. 部署方式

### 3.1 推荐：Docker Compose

建立部署目录：

```bash
sudo mkdir -p /opt/nsfocus-monitor/{data,logs}
cd /opt/nsfocus-monitor
```

`docker-compose.yml`（已移除 Compose V2 中过时的 `version` 字段，并固定到 sha tag；测试环境可改回 `:latest`）：

```yaml
services:
  nsfocus-monitor:
    image: ghcr.io/shenliehuozhi/nsfocus-update-monitor:sha-7e7be1f234f806eae3267a138ea361787d4ebf84
    container_name: nsupdate-monitor
    restart: unless-stopped
    ports:
      - "9999:9999"
    volumes:
      - ./data:/app/data
      - ./logs:/app/logs
    env_file:
      - .env
    healthcheck:
      test: ["CMD", "python3", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:9999/api/health',timeout=5).status==200 else 1)"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 30s
```

`.env`（**务必替换随机强密码**，不要用默认值）：

```dotenv
MONITOR_SECRET_KEY=replace-with-a-long-random-string
MONITOR_JWT_SECRET=replace-with-another-long-random-string
```

可选环境变量（镜像默认值）：`MONITOR_HOST=0.0.0.0`、`MONITOR_PORT=9999`、`MONITOR_DATA_DIR=/app/data`、`MONITOR_LOG_DIR=/app/logs`。若修改 `MONITOR_PORT`，需同步修改 compose 的 `ports` 与 `healthcheck` 中的端口。

> **无需手动拷贝初始产品文件**：镜像已把产品种子额外放到 `/app/seed/initial_sources.json`（挂载点之外），`_init_content_sources()` 在 `/app/data/initial_sources.json` 被空 `./data` 挂载遮蔽时会自动回退读取 `/app/seed/`。直接空目录启动即可自动初始化 SQLite 数据库、`admin` 账号与 80 条内置产品。旧版镜像（commit `cba173f` 之前）仍需手动预拷，建议先升级镜像。

启动与查看：

```bash
docker compose config -q          # 校验配置
docker compose pull               # 拉取镜像
docker compose up -d              # 后台启动
docker compose ps                 # 查看状态（等待 healthy）
docker compose logs -f --tail 100 # 查看日志
```

首次启动会自动初始化 SQLite 数据库、`admin` 账号与内置 80 条产品；**初始密码**打印在启动日志中并写入 `data/initial_password.txt`。查看与找回：

```bash
cat ./data/initial_password.txt                                  # 首次初始密码
docker logs nsupdate-monitor 2>&1 | grep -E "用户名|初始密码"     # 启动日志
docker exec -it nsupdate-monitor python3 /app/scripts/reset_password.py \
  --username admin --password '新密码'                            # 忘记密码时重置
```

首次登录后请立即修改密码，并 `chmod 600` 或删除 `initial_password.txt`。

> **本服务器实际部署参数（2026-12-27 10:25 更新，独立测试环境）**：部署目录 `/opt/nsfocus-monitor`，宿主端口 `8888` 映射到容器 `9999`（`ports: ["8888:9999"]`，避开仍在 9999 运行的 systemd 服务），镜像使用 `:latest`，`.env` 使用随机生成的密钥（权限 600）。这是**全新独立测试库**（不导入生产数据），初始化出 80 条内置产品与全新 `admin` 初始密码（位于 `/opt/nsfocus-monitor/data/initial_password.txt`）。访问地址：`http://<服务器IP>:8888/`，容器 `healthy`、`/api/health` 200。原始生产库副本已移出 Docker 部署目录，归档至 `/root/nsfocus-monitor-prod-copy-backup-20261226/`。

> **两套部署并行测试 · 数据目录严禁混用**（当前目的不是用 Docker 替换 systemd，而是同时验证两种部署方式）：
>
> | 部署方式 | 代码/配置目录 | 数据目录 | 端口 |
> |---|---|---|---|
> | systemd 生产实例 | `/root/nsfocus-monitor` | `/root/nsfocus-monitor/data` | 9999 |
> | Docker 测试实例 | `/opt/nsfocus-monitor` | `/opt/nsfocus-monitor/data` | 8888 |
>
> 两侧数据库各自独立、互不影响；服务器上**不存在 `/opt/nsfocus-update-monitor/data`**，也不要把 systemd 的数据目录挂进容器（`-v /root/nsfocus-monitor/data:/app/data`），否则两套部署就会共用同一份数据库并产生写冲突。可用 `docker inspect nsupdate-monitor --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}'` 随时核对挂载是否仍指向 `/opt/nsfocus-monitor/data`。

### 3.2 单容器方式（docker run）

```bash
docker run -d \
  --name nsupdate-monitor \
  --restart unless-stopped \
  -p 9999:9999 \
  -v /opt/nsfocus-monitor/data:/app/data \
  -v /opt/nsfocus-monitor/logs:/app/logs \
  -e MONITOR_SECRET_KEY="replace-with-a-long-random-string" \
  -e MONITOR_JWT_SECRET="replace-with-another-long-random-string" \
  ghcr.io/shenliehuozhi/nsfocus-update-monitor:latest
```

### 3.3 Nginx 反向代理（如经 80 端口访问）

本服务器已有 Nginx 监听 80 端口，可增加如下 location 转发到本地 9999：

```nginx
location / {
    proxy_pass http://127.0.0.1:9999;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 300s;
}
```

执行 `nginx -t && systemctl reload nginx` 生效。

### 3.4 容器挂载：宿主机与容器目录共用

**可以共用。** Docker 的挂载机制把宿主机（或 Docker 托管的卷）的目录映射到容器内某个路径，容器对该路径的读写直接落到宿主机上，两边实时看到同一份文件。

本项目实际配置（`/opt/nsfocus-monitor/docker-compose.yml`）：

| 宿主机路径 | 容器内路径 | 用途 |
|---|---|---|
| `./data`（即 `/opt/nsfocus-monitor/data`） | `/app/data` | SQLite 数据库、初始密码文件、产品引导文件 |
| `./logs` | `/app/logs` | `app.log`、`access.log`、`audit.log`、`log_scanner.log` |

Compose 中写 `volumes: - ./data:/app/data`；`docker run` 中写 `-v /opt/nsfocus-monitor/data:/app/data`。规则是**左边宿主机路径 : 右边容器内路径**，compose 中的相对路径以 `docker-compose.yml` 所在目录为基准。

**三种挂载方式对比**：

| 类型 | 写法 | 存放位置 | 适用场景 |
|---|---|---|---|
| 绑定挂载 bind mount | `- ./data:/app/data` | 宿主机指定目录 | 配置、日志、需要直接查看/备份的数据（本项目在用） |
| 命名卷 named volume | `- mydata:/app/data` | Docker 托管在 `/var/lib/docker/volumes` | 数据库等不关心物理位置的数据，用 `docker volume ls` 管理 |
| 内存挂载 tmpfs | `--tmpfs /tmp` | 宿主机内存，容器停止即消失 | 临时缓存、敏感会话文件，不需要持久化 |

**核对与验证命令**：

```bash
# 查看容器实际挂载（来源 -> 目标、读写模式）
docker inspect nsupdate-monitor \
  --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} ({{.Mode}}){{"\n"}}{{end}}'

# 在宿主机与容器两侧对照同一份文件
ls -l /opt/nsfocus-monitor/data/
docker exec nsupdate-monitor ls -l /app/data/
```

**五个必须注意的点**：

1. **整目录遮蔽**：挂载会隐藏镜像内该路径下原有的文件。空 `./data` 挂到 `/app/data` 会挡住内置 `initial_sources.json`（即第 7 节「产品管理为空」的根因），首次部署需先按 3.1 节把引导文件拷入 `./data`。
2. **升级镜像不会覆盖挂载目录**：数据库与日志因此能安全持久化，`docker compose pull && up -d` 不会丢数据；想恢复初始状态只能手动清空 `./data`（先备份）。
3. **只读与单文件挂载**：`./config.yaml:/app/config.yaml:ro` 可只挂单个文件并限制容器内只读。
4. **权限匹配**：容器内进程 UID/GID 需与宿主机目录属主兼容；本项目镜像以 root 运行，一般无需额外处理。若改用非 root 镜像，需 `chown` 宿主机目录或（SELinux 环境）加 `:Z`。
5. **不要挂载整个 `/app`**：把宿主机源码目录挂到 `/app` 会用旧代码覆盖镜像内的新代码，导致升级镜像无效。

---

## 4. 未来若要用 Docker 替换 systemd：迁移与回滚参考（当前未执行）

> **重要**：当前服务器是 systemd（9999）与 Docker（8888）**并行对照测试**，两套数据目录完全独立。本节仅作为将来决定「用 Docker 替换 systemd」时的操作预案，**现在不要执行**；执行前需明确确认是否要停掉 systemd 并导入生产数据。

```bash
# 1) 备份现有数据（含 SQLite 数据库与配置）
sudo systemctl stop nsfocus-monitor
sudo cp -a /root/nsfocus-monitor/data /opt/nsfocus-monitor/data-backup-$(date +%Y%m%d)

# 2) 停掉旧服务，释放 9999 端口
sudo systemctl disable --now nsfocus-monitor

# 3) 准备部署目录与 .env（见 3.1），如要沿用旧数据，把生产库导入 ./data
sudo mkdir -p /opt/nsfocus-monitor/{data,logs}
sudo sqlite3 /root/nsfocus-monitor/data/nsfocus_monitor.db \
  ".backup /opt/nsfocus-monitor/data/nsfocus_monitor.db"
sudo cp -a /root/nsfocus-monitor/data/initial_sources.json /opt/nsfocus-monitor/data/

# 若需要直接通过 http://IP:8888 访问（而非仅本机），在容器数据库副本上关闭 localhost-only：
sudo sqlite3 /opt/nsfocus-monitor/data/nsfocus_monitor.db \
  "update system_settings set value='0' where key='api_localhost_only';"

# 4) 启动容器
cd /opt/nsfocus-monitor && docker compose up -d
```

**回滚到 systemd 方式**：

```bash
cd /opt/nsfocus-monitor && docker compose down
sudo systemctl enable --now nsfocus-monitor
```

> 注意：不要删除 `/root/nsfocus-monitor` 代码目录；现有数据库结构升级与采集脚本仍依赖该仓库的代码上下文。实际切换前先确认旧库可正常被新镜像打开。

---

## 5. 验证与验收清单

```bash
# 1) 容器处于 healthy，重启次数为 0
docker compose ps
docker inspect -f "{{.State.Health.Status}} {{.RestartCount}}" nsupdate-monitor

# 2) 健康检查接口
curl -sS -w "\nHTTP=%{http_code}\n" http://127.0.0.1:9999/api/health
# 期望：{"code":0,"data":{"status":"ok"}}   HTTP=200

# 3) 首页可访问
curl -sS -o /dev/null -w "HTTP=%{http_code}\n" http://127.0.0.1:9999/
# 期望：HTTP=200，页面标题「绿盟升级监控」

# 4) 数据卷与日志落盘
ls -l data/ logs/
# 期望：data/nsfocus_monitor.db、data/initial_password.txt、logs/*.log

# 5) 无异常日志
docker logs nsupdate-monitor 2>&1 | grep -iE "traceback|exception|error" || echo "no errors"
```

浏览器打开 `http://<服务器IP>:9999/`（或 Nginx 地址），使用初始密码登录，确认仪表盘、采集、事件等页面正常。

---

## 6. 升级与回滚

```bash
cd /opt/nsfocus-monitor

# 1) 升级前备份数据
cp -a data data-backup-$(date +%Y%m%d)

# 2) 修改 docker-compose.yml 中的镜像 tag（推荐固定新的 sha tag），然后：
docker compose pull
docker compose up -d
docker compose ps            # 等待 healthy

# 3) 回滚：把 tag 改回旧 sha，再次执行
docker compose pull && docker compose up -d
```

数据通过 `./data` 与 `./logs` 绑定挂载持久化，容器重建不会丢失数据；只要数据库结构兼容，可直接升级。

---

## 7. 已知事项与排障

| 现象 | 原因 / 处理 |
|---|---|
| `Bind for 0.0.0.0:9999 failed: port is already allocated` | 旧 `nsfocus-monitor.service` 占用端口；按第 4 节先停 systemd 服务 |
| `the attribute version is obsolete` | compose 文件顶部 `version: '3.8'` 在 Compose V2 已废弃，删除该行即可（不影响运行） |
| 拉取 Docker Hub 镜像超时 | 该服务器无法直连 `registry-1.docker.io`；GHCR 可用，或按需配置 `registry-mirrors` |
| `docker pull` 长时间无进度 | 网络较慢，可重复执行（已下载层会复用）；必要时指定 sha tag 减小重试成本 |
| 容器 unhealthy | 检查 `docker logs`；HEALTHCHECK 通过容器内 Python 请求 `http://localhost:9999/api/health`（该端点免鉴权），若改了 `MONITOR_PORT` 需同步改 healthcheck |
| **Docker 版「产品管理」为空（旧镜像问题，已修复）** | 原因：空 `./data` 绑定挂载到 `/app/data` 会遮蔽镜像内置 `/app/data/initial_sources.json`，导致 `_init_content_sources()` 跳过产品引导。修复：镜像另存一份 `/app/seed/initial_sources.json`，代码按「`MONITOR_SEED_FILE` → 数据目录 → `/app/seed`」回退查找，空目录启动也能自动引导 80 条产品。若仍使用 commit `cba173f` 之前的旧镜像，可先 `docker compose pull` 升级，或从镜像 `docker cp` 种子文件到 `./data/`；仅在做生产迁移时才导入生产库 |
| **导入生产库后 8888 访问 `/api/*` 返回 403「API 仅限本地访问」** | 生产库 `system_settings.api_localhost_only=1`，容器经 docker-proxy 访问时 `request.remote_addr` 非 127.0.0.1。若需直接通过 `http://IP:8888` 访问，在**容器数据库副本**中执行 `sqlite3 ./data/nsfocus_monitor.db "update system_settings set value='0' where key='api_localhost_only';"` 并重启容器；生产库可保持原值 |
| `python:3.10-slim` 基础镜像 | Python 3.10 已于 2026-10 结束安全支持，建议后续将 Dockerfile 升级到 3.11/3.12 并更新 `requirements.txt` |
| GitHub Actions Node 20 弃用提示 | `checkout@v4`、`docker/*-action@v3/v5` 被强制运行在 Node 24，目前构建成功，建议后续升级 action 主版本 |

---

## 8. 本次镜像实测记录（2026-12-26）

测试机：`119.23.152.22`（Ubuntu 22.04.5 LTS，Docker 29.10.2，Compose v5.8.1）

| 检查项 | 结果 |
|---|---|
| 拉取 `ghcr.io/shenliehuozhi/nsfocus-update-monitor:latest` | 成功，digest `sha256:bf06e0ae...`，286 MB |
| OCI 标签核对 | `revision=7e7be1f...`，`source=https://github.com/shenliehuozhi/nsfocus-update-monitor` |
| `docker compose config -q` | 通过（仅有 `version` 过时警告） |
| 按项目 compose 文件启动容器 | 成功，`Health=healthy`，`RestartCount=0` |
| `GET /api/health` | `HTTP 200`，`{"code":0,"data":{"status":"ok"}}` |
| `GET /` 首页 | `HTTP 200`，返回 562 KB HTML，标题「绿盟升级监控」 |
| 数据卷 `/app/data` | 自动生成 `nsfocus_monitor.db`（147 KB）与 `initial_password.txt` |
| 日志卷 `/app/logs` | 自动生成 `access.log`、`app.log`、`audit.log`、`log_scanner.log` |
| 容器日志错误扫描 | 无 Traceback / Exception / ERROR |
| 测试容器清理 | 已删除临时容器与测试目录，仅保留镜像 |

**2026-12-26 23:00 补充验证**：将 `feat/customer-push-card` 快进合并入 `master`（commit `6e45494`）后触发新构建（run `51964771647`，24 秒成功），生成 `:latest`、`:20261226T1459`、`:sha-6e45494...`（digest `sha256:f448b5a0...`）。重建 8888 容器后 `healthy`、`/api/health` 200、首页 200、静态资源 200、无错误日志，数据与日志卷沿用未丢失。

**2026-12-26 23:22 迁移验证（已回退）**：曾将生产库（28 MB，83 个产品）导入容器验证迁移可行性；因本次目的是**独立部署测试**，该副本已移出 Docker 部署目录并归档至 `/root/nsfocus-monitor-prod-copy-backup-20261226/`，生产库本身未改动。

**2026-12-26 23:34 全新独立测试环境验证**：清空 `./data` 并从镜像取出 `initial_sources.json`（80 条）、`default_active_sources.txt` 后启动容器，自动生成全新 `nsfocus_monitor.db`（80 条内置产品、1 个 admin 用户）与新的 `initial_password.txt`；`healthy`、`/api/health` 200、首页 200、无错误日志，且与 9999 端口的 systemd 生产实例完全隔离。

**2026-12-27 10:27 空目录自动引导修复验证（commit `441f608`）**：镜像新增 `/app/seed/initial_sources.json`，代码按「`MONITOR_SEED_FILE` → 数据目录 → `/app/seed`」回退。用**完全空的 `./data` 与 `./logs`** 启动新镜像（不手动拷任何文件），9 秒内 `healthy`，自动生成 `nsfocus_monitor.db`（`content_sources=80`、`users=1`）与 `initial_password.txt`；`POST /api/auth/login` 返回 `code=0`，`GET /api/sources` 返回 80 条产品，`/api/health` 200，无错误日志。测试容器与临时目录已清理，8888 正式容器同步更新到该镜像，数据卷保持不变。

**结论**：由 GitHub 自动化构建的最新镜像功能正常，健康检查、首页、静态资源、空目录首次数据库与产品/账号自动初始化及目录挂载均符合预期，无需用户手动预拷引导文件，可用于独立部署测试。
