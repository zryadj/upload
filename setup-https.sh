#!/usr/bin/env bash
# ============================================================
#  UpServer HTTPS 一键配置脚本
#  用法: sudo bash setup-https.sh [--name 实例名] [--domain 域名]
#
#  功能:
#    1. 输入域名（也可 --domain 直接指定）
#    2. 自动安装 nginx 与 certbot（如缺失）
#    3. 通过 Let's Encrypt 签发免费 HTTPS 证书（webroot 验证）
#    4. 生成 Nginx 反代配置：80 → 301 跳转 443，443 反代到本地 UpServer
#    5. 验证 https 访问并输出结果
#
#  前置条件: 域名已解析到本机公网 IP，且 80/443 端口可被外网访问
# ============================================================
set -euo pipefail

INSTALL_DIR="${UP_INSTALL_DIR:-/opt/upserver}"
CERTS_WEBROOT="/var/www/upserver-cert"
NGINX_AVAIL="/etc/nginx/sites-available"
NGINX_ENABLED="/etc/nginx/sites-enabled"
ACME_EMAIL="${ACME_EMAIL:-}"

# ---------- 颜色 ----------
if [[ -t 1 ]]; then
  C_RED=$'\033[0;31m'; C_GREEN=$'\033[0;32m'; C_YELLOW=$'\033[1;33m'
  C_CYAN=$'\033[0;36m'; C_BOLD=$'\033[1m'; C_NC=$'\033[0m'
else
  C_RED=''; C_GREEN=''; C_YELLOW=''; C_CYAN=''; C_BOLD=''; C_NC=''
fi

NAME="default"
DOMAIN=""

usage() {
  cat <<'EOF'
UpServer HTTPS 一键配置脚本
用法: sudo bash setup-https.sh [选项]

选项:
  --name <name>    目标实例名（默认 default）
  --domain <域名>  直接指定域名（否则交互输入）
  --email <邮箱>   证书注册邮箱（可选，用于证书到期提醒）
  -h, --help       显示帮助

示例:
  sudo bash setup-https.sh
  sudo bash setup-https.sh --domain up.example.com
  sudo bash setup-https.sh --name pics --domain pics.example.com
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name) NAME="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    --email) ACME_EMAIL="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "错误: 未知参数 $1" >&2; usage; exit 1 ;;
  esac
done

if [[ $EUID -ne 0 ]]; then
  echo -e "${C_RED}需要 root 权限，请使用: sudo bash setup-https.sh${C_NC}" >&2
  exit 1
fi

# ---------- 读取实例配置 ----------
CONFIG_PATH="$INSTALL_DIR/config-$NAME.json"
if [[ ! -f "$CONFIG_PATH" ]]; then
  echo -e "${C_RED}实例不存在: $NAME （$CONFIG_PATH）${C_NC}" >&2
  exit 1
fi
command -v python3 >/dev/null 2>&1 && PY="$(command -v python3)" || PY="python3"
cfg_get() {
  "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get(sys.argv[2], ""))' "$1" "$2" 2>/dev/null || true
}
UP_PORT="$(cfg_get "$CONFIG_PATH" port)"
UP_DIR="$(cfg_get "$CONFIG_PATH" upload_dir)"
UP_MAX="$(cfg_get "$CONFIG_PATH" max_file_size_mb)"
[[ -z "$UP_MAX" ]] && UP_MAX="2048"
if [[ -z "$UP_PORT" ]]; then
  echo -e "${C_RED}无法读取实例 $NAME 的端口配置${C_NC}" >&2
  exit 1
fi

# ---------- 获取域名 ----------
if [[ -z "$DOMAIN" ]]; then
  echo -e "${C_CYAN}┌──────────────────────────────────────────────┐${C_NC}"
  echo -e "${C_CYAN}│${C_NC}  ${C_BOLD}UpServer HTTPS 一键配置${C_NC}"
  echo -e "${C_CYAN}│${C_NC}  实例: ${NAME} (端口 ${UP_PORT})"
  echo -e "${C_CYAN}└──────────────────────────────────────────────┘${C_NC}"
  echo
  read -r -p "  请输入域名（如 up.example.com）: " DOMAIN
fi
DOMAIN="$(echo "$DOMAIN" | xargs)"
if [[ ! "$DOMAIN" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*\.[a-zA-Z]{2,}$ ]]; then
  echo -e "${C_RED}域名格式不正确: $DOMAIN${C_NC}" >&2
  exit 1
fi
DOMAIN_LOWER="$(echo "$DOMAIN" | tr 'A-Z' 'a-z')"
echo -e "  ${C_GREEN}✔ 目标域名: ${DOMAIN_LOWER}${C_NC}"

# ---------- 预检 ----------
if command -v dig >/dev/null 2>&1; then
  IP_ANS="$(dig +short "$DOMAIN_LOWER" A 2>/dev/null | head -1)"
  IP_LOCAL="$(hostname -I 2>/dev/null | awk '{print $1}')"
  if [[ -n "$IP_ANS" && -n "$IP_LOCAL" && "$IP_ANS" != "$IP_LOCAL" ]]; then
    echo -e "${C_YELLOW}⚠ 提醒: 域名 ${DOMAIN_LOWER} 解析到 ${IP_ANS}，本机公网 IP 为 ${IP_LOCAL}。"
    echo -e "   若本机不在该 IP 上，证书签发将失败（请先改 DNS 解析）。${C_NC}"
  elif [[ -n "$IP_ANS" ]]; then
    echo -e "  ${C_GREEN}✔ DNS 已解析: ${DOMAIN_LOWER} → ${IP_ANS}${C_NC}"
  else
    echo -e "${C_YELLOW}⚠ 无法解析 ${DOMAIN_LOWER}（若未建 DNS 记录，证书签发会失败）${C_NC}"
  fi
fi

# ---------- 安装 nginx / certbot ----------
install_pkg() {
  local pkgs="$*"
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq >/dev/null 2>&1 || true
    apt-get install -y $pkgs
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y $pkgs
  elif command -v yum >/dev/null 2>&1; then
    yum install -y $pkgs
  else
    echo -e "${C_RED}未识别的包管理器（apt/dnf/yum），请手动安装 nginx 与 certbot${C_NC}" >&2
    exit 1
  fi
}

if ! command -v nginx >/dev/null 2>&1; then
  echo "==> 安装 nginx ..."
  install_pkg nginx
fi
if ! command -v certbot >/dev/null 2>&1; then
  echo "==> 安装 certbot ..."
  install_pkg certbot
fi

# ---------- 准备 webroot ----------
mkdir -p "$CERTS_WEBROOT/.well-known/acme-challenge"
chown -R www-data:www-data "$CERTS_WEBROOT" 2>/dev/null || true

# ---------- 第一步：80 端口验证配置 ----------
NGINX_CONF="$NGINX_AVAIL/upserver-$NAME.conf"
echo "==> 写入 Nginx 验证配置 $NGINX_CONF"
cat > "$NGINX_CONF" <<EOF
# UpServer $NAME HTTPS 配置（由 setup-https.sh 生成）
server {
    listen 80;
    server_name $DOMAIN_LOWER;

    location /.well-known/acme-challenge/ {
        root $CERTS_WEBROOT;
    }

    location / {
        return 301 https://\$host\$request_uri;
    }
}
EOF
ln -sf "$NGINX_CONF" "$NGINX_ENABLED/upserver-$NAME.conf"

echo "==> 测试并重载 Nginx"
nginx -t && systemctl reload nginx

# ---------- 第二步：签发证书 ----------
CERT_LIVE="/etc/letsencrypt/live/$DOMAIN_LOWER"
if [[ -f "$CERT_LIVE/fullchain.pem" ]]; then
  echo -e "  ${C_GREEN}✔ 证书已存在，跳过签发（${DOMAIN_LOWER}）${C_NC}"
else
  echo "==> 通过 Let's Encrypt 签发证书（需要 80 端口可被外网访问）..."
  CERT_ARGS=(certonly --webroot -w "$CERTS_WEBROOT" -d "$DOMAIN_LOWER" --non-interactive --agree-tos)
  if [[ -n "$ACME_EMAIL" ]]; then
    CERT_ARGS+=(-m "$ACME_EMAIL")
  else
    CERT_ARGS+=(--register-unsafely-without-email)
  fi
  if ! certbot "${CERT_ARGS[@]}"; then
    echo -e "${C_RED}✘ 证书签发失败：请确认域名已解析到本机、80 端口可外网访问、防火墙已放行。${C_NC}" >&2
    echo -e "${C_RED}  修复后重新运行: sudo bash setup-https.sh --name $NAME --domain $DOMAIN_LOWER${C_NC}" >&2
    exit 1
  fi
  echo -e "  ${C_GREEN}✔ 证书签发成功${C_NC}"
fi

# ---------- 第三步：完整 HTTPS 配置 ----------
echo "==> 写入完整 HTTPS 配置"
cat > "$NGINX_CONF" <<EOF
# UpServer $NAME HTTPS 配置（由 setup-https.sh 生成，重新运行可更新）
server {
    listen 80;
    server_name $DOMAIN_LOWER;
    location /.well-known/acme-challenge/ { root $CERTS_WEBROOT; }
    location / { return 301 https://\$host\$request_uri; }
}

server {
    listen 443 ssl;
    http2 on;
    server_name $DOMAIN_LOWER;

    ssl_certificate     $CERT_LIVE/fullchain.pem;
    ssl_certificate_key $CERT_LIVE/privkey.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    client_max_body_size ${UP_MAX}m;

    location / {
        proxy_pass http://127.0.0.1:$UP_PORT;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 3600s;
        proxy_request_buffering off;
    }
}
EOF
nginx -t && systemctl reload nginx

# ---------- 第四步：验证 ----------
sleep 1
echo "==> 验证 https 访问 ..."
HTTPS_OK=""
if command -v curl >/dev/null 2>&1; then
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "https://$DOMAIN_LOWER/" || true)"
  [[ "$CODE" =~ ^[23] ]] && HTTPS_OK=1
fi

echo ""
echo "=========================================================="
echo -e "  ${C_GREEN}✔ HTTPS 配置完成${C_NC}"
echo "=========================================================="
echo -e "  域名     : ${C_BOLD}https://${DOMAIN_LOWER}${C_NC}"
echo -e "  反代目标 : http://127.0.0.1:${UP_PORT}（实例 ${NAME}）"
echo -e "  证书     : Let's Encrypt（$CERT_LIVE）"
echo -e "  自动续期 : certbot renew（systemd timer 已自动开启）"
if [[ -n "$HTTPS_OK" ]]; then
  echo -e "  访问验证 : ${C_GREEN}✔ 正常（HTTP 200/3xx）${C_NC}"
else
  echo -e "  访问验证 : ${C_YELLOW}⚠ 本机未能验证（请确认防火墙放行 443/80）${C_NC}"
fi
echo "=========================================================="
echo -e "  提示: 卸载 HTTPS 反代请删除 ${NGINX_CONF} 并 systemctl reload nginx"
