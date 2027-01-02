# qB Loop

在浏览器里选择一个 qBittorrent 任务，按已完成的数据量自动重置下载。例如给 1 TB 的种子设置 100 GB，每次达到阈值，qB Loop 会停止任务、删除任务和数据，用已校验的种子备份重新添加，再从头下载。

**新装默认关闭循环。开启后将反复删除选中任务的数据。** 只选择可以丢弃、使用独立路径的下载。先确认站点规则、VPS 流量和磁盘配额。

![中文控制台，使用模拟任务展示](docs/dashboard.png)

## 安装到 Linux VPS

需要 Docker、Compose v2、curl 和已启用 WebUI 的 qBittorrent。镜像支持 Linux amd64 和 arm64。实际重置测试使用 qBittorrent 4.4.1、4.6.3 和 5.1.0，数据来自隔离环境生成的测试种子。

在 VPS 的终端执行以下命令。新装无需准备 `.env`。命令保留 `~/qb-loop` 中已有的 Compose 文件、环境变量文件和数据卷。已部署在其他目录时，请在原部署目录执行本文的更新命令。

```bash
mkdir -p ~/qb-loop && cd ~/qb-loop && (test -f compose.yaml || curl -fsSL https://raw.githubusercontent.com/sundxfansky/qb-loop/main/compose.yaml -o compose.yaml) && docker compose up -d --pull always
```

控制台默认仅监听 VPS 的 `127.0.0.1:8787`。在自己电脑上建立 SSH 隧道，替换用户名和主机地址，保持终端打开。

```bash
ssh -N -L 8787:127.0.0.1:8787 user@your-vps
```

打开 <http://127.0.0.1:8787>，首次输入两次管理密码（至少 12 个字符）并保存。**请在开放公网反向代理前完成设置，首个提交密码的人会成为管理员。** 之后如需使用域名，请使用 HTTPS 反向代理并给容器设置 `SECURE_COOKIE=1`。不要直接把 HTTP 管理端口暴露到公网。

页面右上角「改密」可验证当前密码并修改管理密码，其他登录会话随即失效。网页设置的管理密码以加盐哈希保存在 `/data/admin.json`。旧版升级请保留原 `ADMIN_PASSWORD` 登录，网页改密后以新密码为准。旧版 Compose 文件可能仍要求填写该环境变量。旧数据卷没有网页密码且缺少环境变量时，程序会停止启动，避免已有控制台被他人重新初始化。

## 配置和操作

1. 打开「连接设置」。Compose 使用 Linux 主机网络，填写 VPS 上能访问的 qB WebUI 地址。例如 qB 端口映射为 `9090:8080`，填写 `http://127.0.0.1:9090`。「自动检测」会先尝试免登录，若 qB 要求认证，会显示用户名和密码输入框。选择「无需登录」时只填写地址，连接成功后会清除原有 qB 凭据。请只对可信的本机或内网地址开放免登录。qB Loop 控制台仍需管理密码。
2. 在 qB 中添加种子，等待元数据就绪并勾选全部文件。页面一次只管理一个未完成任务。选择任务并核对保存路径。
3. 默认 100 GiB。若要 100,000,000,000 字节，选择 100 GB。点击「检查并开启循环」，核对删除提示并输入哈希末六位。qB 4.3、4.4 需要为每个任务提供一次匹配的原始 `.torrent` 文件（最大 32 MiB），反向代理也需允许上传对应大小的文件。较新版本自动从 qB 导出备份。校验失败时不会开启循环。活动任务已经达到阈值时会立即触发。
4. 正常情况下每 5 秒读取 qB 的 `completed`，包括开启前已完成的部分。暂停或完成的任务不触发。点击「关闭循环」仅关闭后续重置，qB 中的下载继续。

### 最大轮次

开启前可填写「最大轮次」。留空或填 `0` 表示不限，旧版升级默认沿用不限轮次。每次成功删除数据、重新添加任务并恢复下载后计为一轮。失败或暂停不计数。

例如设置 **100 GB、最多 3 轮**，页面显示已重置次数和上限（如 `2 / 3`）。第三次重置成功后循环自动关闭，**qB 会继续下载，之后即使再到 100 GB 也不会删除数据**。请预留足够空间。

重启容器会保留计数。中途手动关闭后，以同一任务、路径、阈值和最大轮次重新开启会接着计数。修改规则，或达到上限后手动重新开启，都会从 0 计数。

触发量可能因轮询和网络延迟超出阈值。它不能限制实际磁盘占用。如需节省空间，请检查 qB 的预分配、回收站和临时目录设置。

## 数据与恢复

- 容器使用非 root 用户，无需挂载下载目录或 Docker 套接字。删除由 qB WebUI API 执行。应用检查哈希、内容路径、大小及其他任务的路径重叠，无法识别所有符号链接、跨容器别名或外部共用文件。
- 数据卷 `/data` 包含连接凭据、循环设置、最近 100 条日志和种子备份。WebUI 密码以明文保存在卷中，种子也可能含站点密钥。仅允许可信管理员读取。不要提交这些文件。
- 重加使用手动管理和原始布局，会尝试保留保存路径、分类、标签和限速。自定义改名、文件优先级、手动追加的 Tracker、排队位置及历史统计等可能重置。建议使用原始布局且未改名的任务。
- 重置中断会保留 `reset.pending` 并关闭循环。若 qB 中已无任务，可用下述命令复制种子，然后在 qB 中手动添加。备份仅包含种子元数据，无法恢复已删除的下载内容。检查完成后，在控制台确认已人工检查，再按需开启。

```bash
docker exec qb-loop ls /data
docker cp qb-loop:/data/替换为完整哈希.torrent ./restore.torrent
```

## 更新和维护

```bash
cd ~/qb-loop
docker compose pull
docker compose up -d
docker compose logs --tail=50
```

主分支通过测试后自动发布 `ghcr.io/sundxfansky/qb-loop:latest`。发布 `v*` 标签会生成同名镜像和 [GitHub Release](https://github.com/sundxfansky/qb-loop/releases)，包含两种架构的离线镜像、Compose 文件和 SHA256SUMS。

如需离线安装，下载对应架构的压缩包、compose.yaml 和 SHA256SUMS。在同一目录校验后导入。例如在 amd64 上执行以下命令。

```bash
sha256sum --ignore-missing -c SHA256SUMS
docker load -i qb-loop-linux-amd64.tar.gz
docker compose up -d --pull never
```

用 `docker compose stop` 停止服务，保留数据卷。更新前请确认当前没有执行重置。

## 开发

应用仅使用 Python 标准库。运行 `python3 -m unittest discover -s tests -v` 进行本地测试，使用 `docker build -t qb-loop:dev .` 构建。GitHub Actions 中的 **Real qB and public image check** 可手动执行真实重置及匿名拉取测试。

浏览器回归测试使用本机 Chrome 和模拟接口，覆盖手机和桌面。安装 Node.js 和 Chrome 后，在项目目录执行以下命令。

```bash
ui="$(mktemp -d)"
npm install --prefix "$ui" --ignore-scripts playwright-core@1.66.1
NODE_PATH="$ui/node_modules" node tests/ui.cjs
```
