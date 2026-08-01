#!/usr/bin/env bash
# ============================================================
#  UpServer 卸载脚本
#  用法: sudo bash uninstall.sh [--name 实例名] [--purge]
#  注意: --purge 会同时删除上传目录中的所有文件，请谨慎！
# ============================================================
set -euo pipefail

INSTALL_DIR="/opt/upserver"
SERVICE_USER="upserver"

NAME="default"
PURGE=0

usage() {
  cat <<'EOF'
UpServer 卸载脚本
用法: sudo bash uninstall.sh [选项]

选项:
  --name <name>  卸载指定实例（默认 default）
  --purge        同时删除上传目录及其中的全部文件（不可恢复！）
  -h, --help     显示帮助
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name) NAME="$2"; shift 2 ;;
    --purge) PURGE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "错误: 未知参数 $1"; usage; exit 1 ;;
  esac
done

CONFIG_PATH="$INSTALL_DIR/config-$NAME.json"
SERVICE_NAME="upserver-$NAME"
UNIT_FILE="/etc/systemd/system/$SERVICE_NAME.service"

if [[ $EUID -ne 0 ]]; then
  echo "[错误] 请使用 root 或 sudo 运行本脚本" >&2
  exit 1
fi

# 读取上传目录（用于确认与清理）
UPLOAD_DIR=""
if [[ -f "$CONFIG_PATH" ]] && command -v python3 >/dev/null 2>&1; then
  UPLOAD_DIR="$(python3 -c "import json,sys;print(json.load(open('$CONFIG_PATH')).get('upload_dir',''))" 2>/dev/null || true)"
fi

echo "==> 停止并移除服务 $SERVICE_NAME"
if systemctl list-unit-files | grep -q "^$SERVICE_NAME\."; then
  systemctl stop "$SERVICE_NAME" 2>/dev/null || true
  systemctl disable "$SERVICE_NAME" 2>/dev/null || true
fi
rm -f "$UNIT_FILE"
systemctl daemon-reload

echo "==> 删除配置文件 $CONFIG_PATH"
rm -f "$CONFIG_PATH"

if [[ "$PURGE" -eq 1 && -n "$UPLOAD_DIR" && -d "$UPLOAD_DIR" ]]; then
  echo "==> 删除上传目录 $UPLOAD_DIR （--purge）"
  rm -rf "$UPLOAD_DIR"
fi

# 若没有其他实例的配置，则清理安装目录与用户
if ! compgen -G "$INSTALL_DIR/config-*.json" >/dev/null; then
  echo "==> 没有其他实例，清理安装目录 $INSTALL_DIR"
  rm -rf "$INSTALL_DIR"
  echo "==> 移除管理面板 /usr/local/bin/upfile"
  rm -f /usr/local/bin/upfile
  if id "$SERVICE_USER" &>/dev/null; then
    userdel "$SERVICE_USER" 2>/dev/null || true
  fi
fi

echo ""
echo "  ✔ 卸载完成"
[[ -n "$UPLOAD_DIR" ]] && echo "  上传目录: $UPLOAD_DIR （如需彻底删除请手动执行 rm -rf）"
