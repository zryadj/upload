# UpServer —— 一键搭建的简约唯美文件上传站

在任意 Linux 服务器上跑一条命令，即可获得一个 **HTTP 文件上传网站**：浏览器打开地址 → 拖拽/选择本地文件 → 上传到服务器指定目录。内置口令鉴权、路径穿越防护、大小限制，页面简约唯美，**零第三方依赖**（仅需 Python 3.9+，标准库实现，无需编译、无需 Docker、无需 pip）。

## ✨ 特性

| 特性 | 说明 |
|------|------|
| 🚀 一键安装 | `sudo bash install.sh`，自动创建 systemd 服务、开机自启；也支持 GitHub 远程一键安装 |
| 🎛️ 管理面板 | 命令行输入 `upfile`：查看信息、启停重启、日志、改口令/端口、卸载 |
| 🔐 全站鉴权 | 上传、下载、列表均需口令（顶部口令栏解锁，浏览器记住登录态）；可切换公开分享模式 |
| ⏳ 销毁时间 | 上传时可选 1分钟/10分钟/半小时/1天/1周/1年/永久，到期自动销毁（后台线程+访问时双保险） |
| 🧭 顶部导航 | 上传 / 文件库双视图，支持搜索文件、复制下载链接、显示剩余销毁时间 |
| 🛡️ 路径穿越防护 | 文件名清洗 + realpath 双重校验，拒绝任何含路径分隔符的文件名 |
| 📦 流式解析 | 大文件上传不占内存（单文件上限默认 2GB，可配置），原子写入防半截文件 |
| 🔻 大小限制 | Content-Length 预检 + 流式熔断，超限返回 413 |
| 🔒 下载安全 | 强制 `application/octet-stream` 附件 + `nosniff`，恶意文件无法在浏览器执行 |
| 🔐 HTTPS 一键配置 | 输入域名自动签发 Let's Encrypt 证书 + Nginx 反代，HTTP 强制跳转 HTTPS |
| 🌙 深色模式 | 跟随系统自动切换明暗主题 |
| 🗂️ 多实例 | 一条命令再跑一次即可为不同目录部署多个独立网站（不同端口） |

## 🚀 快速开始

**方式一：GitHub 一键安装（无需 clone）**

任意 Linux 机器上直接执行：

```bash
curl -fsSL https://raw.githubusercontent.com/zryadj/upload/main/install.sh | sudo bash
```

脚本会自动从 GitHub 下载 `upserver.py`、`web/` 前端、`upfile` 面板等全部文件并完成安装。如果是你自己的 fork，可用环境变量覆盖仓库地址：

```bash
export UP_REPO=https://raw.githubusercontent.com/你的用户名/仓库名/main
curl -fsSL "$UP_REPO/install.sh" | sudo bash
```

**方式二：本地安装（推荐开发调试）**

```bash
# 1. 把项目上传到 Linux 服务器，进入项目目录
cd upserver

# 2. 一键安装（需 root 或 sudo）
sudo bash install.sh

# 3. 浏览器访问安装完成时输出的地址
#    http://<服务器IP>:8080
```

安装完成后会输出：

```
  ✔ UpServer 安装并启动成功！
  访问地址 : http://192.168.1.100:8080
  上传口令 : xK9mP2vR8qL4tW7nY3s
  常用命令: systemctl status upserver-default / restart / stop
```

> 浏览器打开页面后，在顶部口令栏（或锁屏）输入安装时输出的口令即可解锁上传与下载；口令会自动保存在浏览器本地，下次免输。上传时可选择文件销毁时间（1分钟/10分钟/半小时/1天/1周/1年/永久），到期后文件自动删除。

## 🎛️ 命令行管理面板 `upfile`

安装后即可使用 `upfile` 命令管理所有实例（大部分操作需 root）：

```bash
sudo upfile                 # 打开交互式面板
```

面板支持：查看实例信息（地址/口令/目录/状态）、启动/停止/重启、查看最近/实时日志、修改口令、修改端口、卸载实例。

也可以直接使用子命令（适合脚本与快速操作）：

```bash
upfile list                            # 列出所有实例
upfile info [name]                     # 查看实例信息（默认 default）
upfile status [name]                   # 查看运行状态
upfile start|stop|restart [name]       # 启动/停止/重启
upfile log [name]                      # 最近 50 行日志
upfile follow [name]                   # 实时日志（Ctrl+C 退出）
upfile password [name]                 # 修改访问口令（交互：留空回车自动生成 / 输入自定义）
upfile password mynewpass [name]       # 直接指定新口令
upfile port [name]                     # 修改端口（交互输入）
upfile port 9090 [name]                # 直接指定新端口
upfile uninstall [name]                # 卸载实例（输入实例名确认）
upfile https [name]                    # 一键配置 HTTPS（交互输入域名）
```

## ⚙️ 安装参数

```bash
sudo bash install.sh --help

  --name <name>      实例名称（默认 default，可安装多个实例）
  --port <port>      监听端口（默认 8080）
  --dir <path>       上传文件保存目录（默认 /srv/up）
  --token <token>    上传口令（默认自动生成随机口令）
  --title <text>     页面标题
  --subtitle <text>  页面副标题
  --domain <域名>    安装完成后自动配置 HTTPS（签发证书 + Nginx 反代）
  --no-systemd       不注册 systemd 服务，仅安装文件（手动运行）
```

示例：

```bash
# 安装 + 一键 HTTPS（需域名已解析到本机）
sudo bash install.sh --domain up.example.com
```

示例：

```bash
# 自定义端口和目录
sudo bash install.sh --port 9090 --dir /srv/photos --token mysecret

# 部署第二个站点（不同目录、不同端口）
sudo bash install.sh --name pics --port 8081 --dir /srv/pics --title "图片分享"

# 部署第三个站点……
sudo bash install.sh --name docs --port 8082 --dir /srv/docs --title "文档库"
```

## 📁 安装后的目录结构

```
/opt/upserver/            # 程序目录
├── upserver.py           # 主程序（Python 标准库，零依赖）
├── web/                  # 前端页面（index.html / style.css / app.js）
└── config-default.json   # 配置文件（--name 决定文件名）
/srv/up/                  # 上传文件保存目录（--dir 指定）
```

**配置文件字段**（`/opt/upserver/config-default.json`）：

```json
{
  "host": "0.0.0.0",              // 监听地址
  "port": 8080,                   // 端口
  "upload_dir": "/srv/up",        // 上传目录
  "token": "xK9mP2vR8qL4tW7nY3s", // 访问口令（留空 = 无需口令，不推荐）
  "max_file_size_mb": 2048,       // 单文件大小上限（MB）
  "allow_delete": true,           // 是否允许删除文件
  "public_list": false,           // 未解锁时能否浏览/下载（true = 公开分享站；false = 私人网盘，默认）
  "unique_name": true,            // 重名自动改名；false = 覆盖
  "allowed_extensions": [],       // 白名单，如 ["jpg","png","pdf"]；空 = 全部
  "title": "Upload",                 // 页面标题
  "subtitle": "点击/拖拽 文件到这里，即刻完成上传" // 页面副标题
}
```

修改配置后重启生效：`sudo systemctl restart upserver-default`

## 🔐 HTTPS 一键配置

内置脚本可自动完成「安装 nginx/certbot → 签发 Let's Encrypt 证书 → 生成反代配置（HTTP 强制跳转 HTTPS）→ 验证」。

**前置条件**：域名已解析到本机公网 IP，且 80/443 端口可被外网访问。

```bash
# 方式一：安装时直接配置
sudo bash install.sh --domain up.example.com

# 方式二：已安装的实例随时补配/更新（交互输入域名）
sudo upfile https                # 面板选实例后按 h，或：
upfile https default

# 方式三：独立脚本
sudo bash setup-https.sh --name default --domain up.example.com --email you@example.com
```

脚本自动处理：实例端口读取（反代到对应实例）、`client_max_body_size` 与上传限制匹配、证书自动续期（certbot 内置 timer）、多实例独立域名。

## 🛡️ 安全说明

1. **口令即权限**：上传、删除、下载、列表均需口令（`public_list=false` 默认）；页面顶部口令栏解锁，`hmac.compare_digest` 时序安全比对，支持 `?token=` 参数。若想做成公开分享站（仅上传需口令），将 `public_list` 改为 `true` 即可。
2. **路径穿越**：拒绝任何含 `/` 或 `\` 的文件名（仅兼容旧 IE 的 `C:\fakepath\` 前缀），realpath 校验确保写入永远限制在上传目录内。
3. **防恶意执行**：下载强制附件模式 + `nosniff`，上传的 `.html`/`.php` 等文件不会在服务器端被浏览器执行。
4. **销毁时间**：元数据存放于上传目录的 `.meta/` 子目录，后台线程每 60 秒清理过期文件，列表/下载时也会即时校验（过期返回 410 Gone），过期文件从物理层删除。
5. **系统加固**：以专用低权限用户 `upserver` 运行，systemd `ProtectSystem=strict` + `NoNewPrivileges` + `PrivateTmp`，仅放行上传目录可写。
6. **资源保护**：流式写入限制内存占用；超限立即熔断返回 413。
7. **传输安全提示**：内网/局域网使用建议绑定局域网 IP；若暴露公网，强烈建议在前面加一层 Nginx + HTTPS（见下文）。

### 防火墙开放端口（如需局域网访问）

```bash
# firewalld
sudo firewall-cmd --permanent --add-port=8080/tcp && sudo firewall-cmd --reload
# ufw（Ubuntu）
sudo ufw allow 8080/tcp
```

### 建议：Nginx 反向代理 + HTTPS

```nginx
server {
    listen 443 ssl;
    server_name up.example.com;
    # ... ssl 证书配置 ...

    client_max_body_size 2G;   # 需与 max_file_size_mb 匹配

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }
}
```

## 🔌 API 参考

| 方法 | 路径 | 说明 | 鉴权 |
|------|------|------|------|
| GET | `/` | 上传页面 | 公开 |
| GET | `/api/info` | 服务信息（口令要求、当前是否已解锁 authed、大小限制等） | 公开 |
| GET | `/api/files` | 文件列表（含每个文件的 expires_at 销毁时间） | 需要（`public_list=true` 时公开） |
| GET | `/files/<name>` | 下载（强制附件；过期返回 410 Gone） | 需要（`public_list=true` 时公开） |
| POST | `/api/upload` | multipart 上传（多文件 + 可选 `expires` 字段，秒数） | 需要 |
| POST | `/api/delete` | `{"filename": "x"}` 删除（连带清理元数据） | 需要 |

上传带销毁时间示例（`expires` 为相对秒数，如 600 = 10 分钟）：

```bash
curl -H "Authorization: Bearer <token>" \
     -F "file=@photo.jpg" -F "expires=600" \
     http://<服务器IP>:8080/api/upload
```

鉴权方式：请求头 `Authorization: Bearer <token>`，或 URL 参数 `?token=<token>`。

## 🧹 卸载

```bash
sudo upfile uninstall                  # 交互确认后卸载 default 实例（保留上传目录）
sudo bash uninstall.sh --name pics     # 卸载指定实例
sudo bash uninstall.sh --purge         # 连同上传目录里的文件一并删除（谨慎！）
```

## ❓ 常见问题

**Q: 上传大文件很慢或失败？**
A: 检查 `client_max_body_size`（Nginx）或防火墙；`max_file_size_mb` 限制请同步调整。

**Q: 忘记上传口令了？**
A: 查看 `/opt/upserver/config-default.json` 的 `token` 字段。

**Q: 如何更换端口？**
A: 修改配置文件 `port` 字段后 `sudo systemctl restart upserver-default`。

**Q: 系统没有 systemd（如 Alpine）？**
A: 使用 `--no-systemd` 安装，然后手动运行：
   `python3 /opt/upserver/upserver.py --config /opt/upserver/config-default.json`

## 🧪 回归测试

项目自带端到端测试（Windows 开发机与 Linux 均可运行）：

```bash
python3 test_e2e.py    # 31 项用例：鉴权解锁/上传/下载/穿越/超限/大文件/销毁时间/覆盖策略等
```

## 📄 开源参考

- 权限模型与 systemd 加固参考 [filebrowser](https://github.com/filebrowser/filebrowser)
- 一键安装模式参考 [SimpleHttpServer](https://gitee.com/zhao-pengfei2/simple-http-server-new)
- 极简高颜值 UI 参考 [FileCodeBox](https://github.com/vastsa/FileCodeBox)
- multipart 流式解析思路参考 Node.js [busboy](https://github.com/mscdex/busboy)（lookahead 边界算法）

## License

MIT
