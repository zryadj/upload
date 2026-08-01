#!/usr/bin/env bash
# ============================================================
#  UpServer 一键安装脚本
#  用法: sudo bash install.sh [选项]
#  详情: bash install.sh --help
# ============================================================
set -euo pipefail

APP_NAME="UpServer"
INSTALL_DIR="/opt/upserver"
SERVICE_USER="upserver"
DEFAULT_UPLOAD_DIR="/srv/up"

NAME="default"
PORT="8080"
UPLOAD_DIR=""
TOKEN=""
TITLE="Upload"
SUBTITLE="点击/拖拽 文件到这里，即刻完成上传"
WITH_SYSTEMD=1
DOMAIN=""

usage() {
  cat <<'EOF'
UpServer 一键安装脚本
用法: sudo bash install.sh [选项]

选项:
  --name <name>      实例名称（默认 default，可安装多个实例对应不同目录）
  --port <port>      监听端口（默认 8080）
  --dir <path>       上传文件保存目录（默认 /srv/up）
  --token <token>    上传口令（默认自动生成随机口令）
  --title <text>     页面标题
  --subtitle <text>  页面副标题
  --domain <域名>    安装完成后自动配置 HTTPS（签发证书 + Nginx 反代）
  --no-systemd       不注册 systemd 服务，仅安装文件（需手动启动）
  -h, --help         显示帮助

示例:
  sudo bash install.sh
  sudo bash install.sh --port 9090 --dir /srv/photos --token mysecret
  sudo bash install.sh --domain up.example.com
  sudo bash install.sh --name pics --port 8081 --dir /srv/pics --domain pics.example.com
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name) NAME="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --dir) UPLOAD_DIR="$2"; shift 2 ;;
    --token) TOKEN="$2"; shift 2 ;;
    --title) TITLE="$2"; shift 2 ;;
    --subtitle) SUBTITLE="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --no-systemd) WITH_SYSTEMD=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "错误: 未知参数 $1"; usage; exit 1 ;;
  esac
done

if [[ -z "$UPLOAD_DIR" ]]; then
  if [[ "$NAME" == "default" ]]; then
    UPLOAD_DIR="$DEFAULT_UPLOAD_DIR"
  else
    UPLOAD_DIR="/srv/up-$NAME"
  fi
fi

CONFIG_PATH="$INSTALL_DIR/config-$NAME.json"
SERVICE_NAME="upserver-$NAME"
UNIT_FILE="/etc/systemd/system/$SERVICE_NAME.service"

# ---------- 环境检查 ----------

if [[ $EUID -ne 0 ]]; then
  echo "[错误] 请使用 root 或 sudo 运行本脚本" >&2
  exit 1
fi

PYTHON="$(command -v python3 || true)"
if [[ -z "$PYTHON" ]]; then
  echo "[错误] 未找到 python3，请先安装: apt install -y python3 / yum install -y python3" >&2
  exit 1
fi
if ! "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>/dev/null; then
  echo "[错误] 需要 Python >= 3.9，当前版本过低" >&2
  exit 1
fi

if [[ "$WITH_SYSTEMD" -eq 1 ]] && ! command -v systemctl >/dev/null 2>&1; then
  echo "[警告] 未检测到 systemd，将退化为直接安装文件（可加 --no-systemd 消除本提示）"
  WITH_SYSTEMD=0
fi

# ---------- 生成随机口令 ----------

if [[ -z "$TOKEN" ]]; then
  TOKEN="$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(18))')"
fi

# ---------- 安装文件 ----------

# 定位程序文件：支持「本地目录」与「GitHub 远程一键安装」两种模式
# 远程模式示例（管道执行时 $BASH_SOURCE 不可用，自动切换为远程下载）:
#   curl -fsSL https://raw.githubusercontent.com/你的用户名/仓库名/main/install.sh | sudo bash
# 默认仓库地址可修改下方 UP_REPO，或用环境变量覆盖:
#   export UP_REPO=https://raw.githubusercontent.com/zryadj/upload/main
UP_REPO="${UP_REPO:-https://raw.githubusercontent.com/zryadj/upload/main}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
REMOTE_MODE=0
if [[ ! -f "$SCRIPT_DIR/upserver.py" || ! -d "$SCRIPT_DIR/web" ]]; then
  REMOTE_MODE=1
  SRC_DIR="$(mktemp -d)"
  echo "==> 远程一键安装模式：正在从 $UP_REPO 下载程序文件..."
  DL=""
  command -v curl >/dev/null 2>&1 && DL="curl"
  [[ -z "$DL" ]] && command -v wget >/dev/null 2>&1 && DL="wget"
  if [[ -z "$DL" ]]; then
    echo "[错误] 未找到 curl 或 wget，无法下载程序文件" >&2
    exit 1
  fi
  for f in upserver.py web/index.html web/style.css web/app.js upfile uninstall.sh setup-https.sh; do
    mkdir -p "$SRC_DIR/$(dirname "$f")"
    if [[ "$DL" == "curl" ]]; then
      curl -fsSL "$UP_REPO/$f" -o "$SRC_DIR/$f" \
        || { echo "[错误] 下载失败: $UP_REPO/$f（请检查 UP_REPO 仓库地址）" >&2; exit 1; }
    else
      wget -qO "$SRC_DIR/$f" "$UP_REPO/$f" \
        || { echo "[错误] 下载失败: $UP_REPO/$f（请检查 UP_REPO 仓库地址）" >&2; exit 1; }
    fi
  done
  echo "==> 程序文件下载完成"
else
  SRC_DIR="$SCRIPT_DIR"
fi
# 远程模式退出时清理临时目录
if [[ "$REMOTE_MODE" -eq 1 ]]; then
  trap 'rm -rf "$SRC_DIR"' EXIT
fi

echo "==> 安装程序文件到 $INSTALL_DIR"
mkdir -p "$INSTALL_DIR/web"
cp "$SRC_DIR/upserver.py" "$INSTALL_DIR/upserver.py"
if [[ -d "$SRC_DIR/web" ]]; then
  cp -f "$SRC_DIR"/web/* "$INSTALL_DIR/web/"
else
  echo "[错误] 未找到 web/ 目录，请确保在项目目录下运行本脚本" >&2
  exit 1
fi
chmod 755 "$INSTALL_DIR/upserver.py"

# ---------- 安装管理面板 upfile 与卸载脚本 ----------

echo "==> 安装管理面板 /usr/local/bin/upfile"
if [[ -f "$SRC_DIR/upfile" ]]; then
  cp -f "$SRC_DIR/upfile" /usr/local/bin/upfile
  chmod 755 /usr/local/bin/upfile
else
  echo "[警告] 未找到 upfile 管理面板文件（可忽略，仅影响命令行面板）"
fi
if [[ -f "$SRC_DIR/uninstall.sh" ]]; then
  cp -f "$SRC_DIR/uninstall.sh" "$INSTALL_DIR/uninstall.sh"
  chmod 755 "$INSTALL_DIR/uninstall.sh"
fi
if [[ -f "$SRC_DIR/setup-https.sh" ]]; then
  cp -f "$SRC_DIR/setup-https.sh" "$INSTALL_DIR/setup-https.sh"
  chmod 755 "$INSTALL_DIR/setup-https.sh"
fi

# ---------- 创建系统用户 ----------

if ! id "$SERVICE_USER" &>/dev/null; then
  echo "==> 创建系统用户 $SERVICE_USER"
  useradd --system --no-create-home --home-dir "$INSTALL_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi

# ---------- 创建上传目录 ----------

echo "==> 创建上传目录 $UPLOAD_DIR"
mkdir -p "$UPLOAD_DIR"
chown "$SERVICE_USER:$SERVICE_USER" "$UPLOAD_DIR"
chmod 750 "$UPLOAD_DIR"

# ---------- 写入配置（保留已有字段） ----------

echo "==> 写入配置 $CONFIG_PATH"
export UP_CFG_PATH="$CONFIG_PATH" UP_PORT="$PORT" UP_DIR="$UPLOAD_DIR" \
       UP_TOKEN="$TOKEN" UP_TITLE="$TITLE" UP_SUBTITLE="$SUBTITLE"
"$PYTHON" - <<'PY'
import json, os
p = os.environ["UP_CFG_PATH"]
cfg = {}
if os.path.exists(p):
    try:
        cfg = json.load(open(p, encoding="utf-8"))
    except Exception:
        cfg = {}
cfg.update({
    "host": "0.0.0.0",
    "port": int(os.environ["UP_PORT"]),
    "upload_dir": os.environ["UP_DIR"],
    "token": os.environ["UP_TOKEN"],
    "title": os.environ["UP_TITLE"],
    "subtitle": os.environ["UP_SUBTITLE"],
})
json.dump(cfg, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
chown "$SERVICE_USER:$SERVICE_USER" "$CONFIG_PATH"
chmod 600 "$CONFIG_PATH"

# ---------- systemd 服务 ----------

if [[ "$WITH_SYSTEMD" -eq 1 ]]; then
  echo "==> 注册 systemd 服务 $SERVICE_NAME"
  cat > "$UNIT_FILE" <<EOF
[Unit]
Description=${APP_NAME} ${NAME} - Simple file upload server
After=network.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${INSTALL_DIR}
ExecStart=${PYTHON} ${INSTALL_DIR}/upserver.py --config ${CONFIG_PATH}
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=${INSTALL_DIR} ${UPLOAD_DIR}

[Install]
WantedBy=multi-user.target
EOF
  chmod 644 "$UNIT_FILE"

  systemctl daemon-reload
  systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
  systemctl restart "$SERVICE_NAME"
  sleep 1

  if systemctl is-active --quiet "$SERVICE_NAME"; then
    echo ""
    echo "=========================================================="
    echo "  ✔ $APP_NAME 安装并启动成功！"
    echo "=========================================================="
    echo ""
    IP_ADDR="$(hostname -I 2>/dev/null | awk '{print $1}')"
    if [[ -z "$IP_ADDR" ]]; then
      IP_ADDR="$("$PYTHON" -c 'import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80)); print(s.getsockname()[0])' 2>/dev/null || echo "<服务器IP>")"
    fi
    echo "  访问地址 : http://${IP_ADDR}:${PORT}"
    echo "  上传口令 : ${TOKEN}"
    echo "  上传目录 : ${UPLOAD_DIR}"
    echo ""
    echo "  常用命令:"
    echo "    sudo upfile                    # 打开管理面板"
    echo "    upfile status ${NAME}          # 查看运行状态"
    echo "    systemctl status ${SERVICE_NAME}"
    echo "    systemctl restart ${SERVICE_NAME}"
    echo "    systemctl stop ${SERVICE_NAME}"
    echo ""
    echo "  卸载: sudo upfile uninstall ${NAME}  或  sudo bash uninstall.sh --name ${NAME}"
    echo "=========================================================="
    # 可选：一键配置 HTTPS
    if [[ -n "$DOMAIN" ]]; then
      echo ""
      echo "==> 检测到 --domain 参数，开始配置 HTTPS（nginx + Let's Encrypt 证书）..."
      bash "$INSTALL_DIR/setup-https.sh" --name "$NAME" --domain "$DOMAIN"
    fi
  else
    echo "[错误] 服务启动失败，请查看日志: journalctl -u ${SERVICE_NAME} -n 50" >&2
    exit 1
  fi
else
  echo ""
  echo "=========================================================="
  echo "  ✔ $APP_NAME 文件安装完成（未注册 systemd 服务）"
  echo "=========================================================="
  echo "  手动启动:"
  echo "    $PYTHON $INSTALL_DIR/upserver.py --config $CONFIG_PATH"
  echo "  上传口令: $TOKEN"
  echo "=========================================================="
fi
