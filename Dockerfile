# UpServer 本地运行镜像
# 构建: docker build -t upserver-demo .
# 运行: docker run -d --name upserver-demo -p 18080:8080 -v upserver-data:/srv/up upserver-demo
# 说明: 口令固定 demo123，便于本地体验；生产环境请使用 install.sh 部署（自动随机口令）
FROM python:3.11-slim

WORKDIR /app

# 复制程序与前端
COPY upserver.py /app/upserver.py
COPY web/ /app/web/

# 默认配置（标题与 install.sh 原版一致；本地演示口令固定 demo123）
RUN printf '{\n  "host": "0.0.0.0",\n  "port": 8080,\n  "upload_dir": "/srv/up",\n  "token": "demo123",\n  "max_file_size_mb": 1024,\n  "allow_delete": true,\n  "public_list": false,\n  "unique_name": true,\n  "title": "Upload",\n  "subtitle": "点击/拖拽 文件到这里，即刻完成上传"\n}\n' > /app/config.json

VOLUME ["/srv/up"]
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/info', timeout=2)" || exit 1

CMD ["python", "/app/upserver.py", "--config", "/app/config.json"]
