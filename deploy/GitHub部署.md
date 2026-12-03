# GitHub 发布与 Linux 部署

仓库：https://github.com/720520/xuchuan-fund-operations 。GitHub 保存程序版本；应用与数据库运行在 Linux 服务器上。每台服务器只需要部署一次，同一局域网的员工使用浏览器访问，不需要安装开发环境。

## 1. 服务器准备

安装 Git、OpenSSL、Docker Engine 和 Docker Compose 插件，启动 Docker 服务并设置开机启动。部署账号必须能运行 `docker info`，Compose 必须支持 `docker compose up --wait`。脚本还使用 Linux 常见工具 `flock`、`tar`、`gzip`、`sha256sum` 和 `ip`。不需要在宿主机安装 Python、Node 或 PostgreSQL。

不同发行版的 Docker 安装步骤见 [Docker 官方安装文档](https://docs.docker.com/engine/install/)。安装完成后检查：

```bash
docker info
docker compose version
git --version
openssl version
```

首次构建需要服务器能访问 GitHub、Docker Hub、Debian 软件源、npm 和 PyPI。此方案是源码构建，首次部署和代码更新都可能耗时数分钟；不包含离线安装包或 GitHub 托管镜像。

## 2. 私有仓库访问（每台服务器一次）

推荐为服务器创建只读 SSH Deploy Key：

```bash
ssh-keygen -t ed25519 -f ~/.ssh/xuchuan_deploy -C xuchuan-linux-deploy
cat ~/.ssh/xuchuan_deploy.pub
```

只将 `.pub` 公钥添加到 GitHub 仓库的 **Settings → Deploy keys → Add deploy key**，不要勾选写入权限。私钥留在服务器；如果设置了口令，更新前用 `ssh-add ~/.ssh/xuchuan_deploy` 加入 SSH agent。

在服务器 `~/.ssh/config` 中追加：

```text
Host github-xuchuan
    HostName github.com
    User git
    IdentityFile ~/.ssh/xuchuan_deploy
    IdentitiesOnly yes
```

首次连接核对 [GitHub 官方 SSH 主机指纹](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)，随后克隆：

```bash
git clone git@github-xuchuan:720520/xuchuan-fund-operations.git
cd xuchuan-fund-operations
```

## 3. 一键部署与局域网访问

假设服务器的固定局域网 IP 为 `192.168.10.20`（请替换成实际地址）：

```bash
./一键部署.sh --bind 192.168.10.20 --port 8080
```

脚本生成独立密码和加密密钥，构建前后端，启动 PostgreSQL、执行迁移并等待健康检查。首次在终端创建管理员，密码隐藏输入。局域网员工随后打开 `http://192.168.10.20:8080`，用各自账号登录。

给服务器配置固定地址或 DHCP 保留地址。确保办公网能路由到该地址且网关允许所选 TCP 端口；不要把服务器的 `127.0.0.1` 发给其他员工。Docker 的发布端口可能绕过 UFW 规则，应按 [Docker 防火墙说明](https://docs.docker.com/engine/network/packet-filtering-firewalls/) 配合公司网络策略限制访问。

处理真实投资者资料时，沿用项目的内网 HTTPS 要求。若 HTTPS 网关在同一主机：

```bash
./一键部署.sh --bind 127.0.0.1 --port 8080 --origin https://fundops.intra.example
```

公司网关把该域名转发到 `http://127.0.0.1:8080`，员工访问 HTTPS 域名。如果网关在另一台主机，绑定应用服务器的内网 IP 并仅允许网关访问。证书、DNS 和网关需要独立配置，脚本不会自动申请证书。

上述两种部署方式择一。已有 `.env` 时，修改网络配置请先备份该文件，再修改 `BIND_ADDRESS`、`APP_PORT`、`ALLOWED_ORIGINS`、`COOKIE_SECURE`，然后重跑部署脚本。

## 4. 一键更新

也可使用“设置 → 系统更新”在网页检查版本并触发备份更新。已有服务器需先完成一次[网页更新服务安装](网页更新.md)，之后日常更新无需 SSH。

新版本推送到 GitHub `main` 后，在部署目录执行：

```bash
./一键更新.sh
```

脚本按以下顺序运行：

1. 检查工作区干净、原服务运行，取得更新锁；从 `origin` 拉取当前分支，仅接受快进更新。
2. 保存原版本信息、配置和代码快照，再更新源码和构建镜像；构建期间旧服务继续运行。
3. 停止 Web、API、Worker，保持数据库运行，备份数据库与原件归档；检查备份结构和 SHA-256，成功写入 `COMPLETE` 标记。
4. 执行迁移并重新启动服务，等待健康检查；保留账号、数据库、附件及 `.env` 密钥。

更新会短暂停服，建议在非办公时段操作。默认备份目录为 `runtime/backups/时间-随机后缀/`，也可指定独立存储：

```bash
BACKUP_ROOT=/srv/xuchuan-backups ./一键更新.sh
```

备份包含 `environment.env` 明文密钥，目录和文件仅限部署账号访问；更新成功后应加密复制到另一台受控主机。不会自动清理旧备份，需监控磁盘容量。同机备份无法防止整机故障。

构建失败时旧服务保持运行；备份失败时尝试重启原容器。迁移或启动失败时保持业务服务停止，不自动降级数据库。代码可能已经前移，先检查 `docker compose logs --tail 200`，按 [备份恢复说明](../docs/生产部署与备份恢复.md) 恢复健康状态再重试，勿运行 `down -v` 或盲目回退代码。

## 5. 发布源码与数据边界

服务器工作区只用于部署；业务配置保存在 `.env`，不要直接修改服务器上的源码。开发侧完成验证后向 `main` 发布，服务器再执行更新。

2026-12 首次整理发布采用远程 `main` 为父提交的源码快照，未推送本地尚未发布的开发历史。临时数据库、业务截图、归档、输出报表、运行目录、内部核查报告和手册截图包均不在此次快照中。README 中部分历史工作记录的报告链接仅在内部开发目录可用。原开发目录仍保留旧的本地历史，**不要在该目录直接执行 `git push origin main` 或强制推送**；后续发布应从干净的 GitHub 克隆目录开始，并仅提交审查后的源码改动。

本地 `一键启动.sh` 使用的 SQLite 数据不会随代码推送，也不会自动迁移到新服务器的 PostgreSQL。首次部署得到新数据库；已有业务数据的搬迁需单独规划并验证，不能只复制 SQLite 文件。不同服务器分别部署会得到独立数据；同一团队共享数据应共同访问同一台应用服务器。

GitHub 仓库保持私有。`.gitignore` 只能防止今后误加入文件，不能删除已有 Git 历史中的内容；不要上传 `.env`、密钥、`runtime`、`tmp`、`outputs` 或备份目录。
