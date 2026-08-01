#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UpServer —— 简约唯美的 HTTP 文件上传服务器
==========================================
零第三方依赖，仅使用 Python 标准库（Python >= 3.9）。

核心特性
--------
* 流式 multipart 解析：大文件上传不占内存（2GB 无压力）
* 上传鉴权：Bearer Token / ?token= 双通道，hmac 时序安全比对
* 路径穿越防护：realpath 校验 + 文件名清洗，杜绝越权写盘
* 大小限制：Content-Length 预检 + 流式写入实时熔断（413）
* 原子写入：临时文件 + os.replace，杜绝半截文件
* 下载安全：强制 application/octet-stream 附件，防恶意文件在浏览器执行
* 专用系统用户 + systemd 加固运行（由 install.sh 配置）

API
---
GET  /                上传页面
GET  /static/<file>   静态资源（style.css / app.js）
GET  /api/info        服务信息（公开）
GET  /api/files       文件列表（public_list=true 时公开）
GET  /files/<name>    下载（强制附件）
POST /api/upload      multipart/form-data 上传（需鉴权）
POST /api/delete      {"filename": "x"} 删除（需鉴权）
"""

import argparse
import hmac
import json
import os
import re
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote, unquote

APP_NAME = "UpServer"
APP_VERSION = "1.2.0"
BUF_SIZE = 65536

DEFAULT_CONFIG = {
    "host": "0.0.0.0",
    "port": 8080,
    "upload_dir": "./uploads",
    # 访问口令；留空表示无需口令（不推荐，除非在内网且明确知道风险）
    "token": "",
    # 单文件大小上限（MB）
    "max_file_size_mb": 2048,
    # 是否允许已授权用户删除文件
    "allow_delete": True,
    # 未授权时是否允许浏览列表 / 下载。
    # false（默认）：输入口令后一切可用，类似私人网盘
    # true：未授权也能浏览/下载（上传仍需口令），类似公开分享站
    "public_list": False,
    # 重名策略：true=自动改名 "名字 (1).ext"；false=直接覆盖
    "unique_name": True,
    # 允许的扩展名（小写，不含点）；空数组 = 全部允许，如 ["jpg", "png", "pdf"]
    "allowed_extensions": [],
    # 页面标题与副标题
    "title": "Upload",
    "subtitle": "点击/拖拽 文件到这里，即刻完成上传",
}

# 允许：字母数字、下划线、点、普通空格、括号、中文、连字符；其余（含路径分隔符等）替换为 _
_SAFE_NAME_RE = re.compile(r"[^\w.() \u4e00-\u9fff-]")
_HEADER_LINE_MAX = 8192
_META_DIR = ".meta"          # 过期时间等元数据目录（位于上传目录内）
_CLEANUP_INTERVAL = 60       # 过期文件清理周期（秒）
_MAX_FIELD_VALUE = 4096      # 普通表单字段值上限（字节）
_MAX_SKIP_BODY = 4 * 1024 * 1024  # 跳过非法 part 时的最大读取量（防恶意大 body）
# 保护「查重名 → 落盘 → 写元数据」临界区，避免并发同名上传互相覆盖
_SAVE_LOCK = threading.Lock()


# ---------------------------------------------------------------- config

def load_config(path: str) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    p = Path(path)
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
        except Exception as e:
            print(f"[warn] 配置���件 {path} 解析失败，使用默认配置: {e}", flush=True)
    return cfg


# ---------------------------------------------------------------- helpers

def log(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def clean_filename(raw: str) -> str:
    """清洗文件名：拒绝路径分隔符（防目录穿越），剔除控制字符。

    - 兼容旧 IE 的 "C:\\fakepath\\foo.txt" 格式（仅此一种路径前缀被允许）
    - 其余含 "/" 或 "\\" 的文件名一律拒绝，避免越权写盘
    """
    name = raw.strip()
    if not name:
        return ""
    # IE 风格: C:\fakepath\foo.txt -> foo.txt
    if name.replace("\\", "/").lower().startswith("c:/fakepath/"):
        name = name.replace("\\", "/").rsplit("/", 1)[-1]
    if "/" in name or "\\" in name:
        return ""
    name = name.strip(".")
    if not name or name in (".", ".."):
        return ""
    if any(ord(c) < 32 for c in name):
        return ""
    name = _SAFE_NAME_RE.sub("_", name)
    return name[:255]


def parse_content_disposition(cd: str, key: str):
    """从 Content-Disposition 头提取参数，如 form-data; name="file"; filename="a.txt" """
    m = re.search(key + r'\s*=\s*"((?:[^"\\]|\\.)*)"', cd, re.I)
    if m:
        return m.group(1).replace('\\"', '"')
    m = re.search(key + r"\s*=\s*([^;\s]+)", cd, re.I)
    return m.group(1) if m else None


def _rfc5987(name: str) -> str:
    """RFC 5987 编码，用于 Content-Disposition 中的 UTF-8 文件名。"""
    return quote(name, safe="")


def _decode_header_value(raw: bytes) -> str:
    """解码请求头值：优先 UTF-8，失败时回退 GB18030（兼容 Windows 老客户端）。"""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", "replace")


def boundary_kind(line: bytes, boundary: bytes):
    """判断一行是否为 boundary 行。返回 (是否boundary, 是否结束标记)。"""
    if line.startswith(b"\r\n--"):
        line = line[2:]
    if line.startswith(b"--" + boundary):
        rest = line[2 + len(boundary):]
        if rest.startswith(b"--"):
            return True, True
        return True, False
    return False, False


def purge_expired(upload_dir: Path) -> int:
    """清理 upload_dir 下所有已过期的文件，返回删除数量。"""
    meta_dir = upload_dir / _META_DIR
    if not meta_dir.is_dir():
        return 0
    now = time.time()
    removed = 0
    for mp in meta_dir.glob("*.json"):
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            exp = int(data.get("expires_at", 0) or 0)
            if 0 < exp < now:
                name = mp.name[:-len(".json")]
                try:
                    (upload_dir / name).unlink(missing_ok=True)
                except OSError:
                    pass
                try:
                    mp.unlink(missing_ok=True)
                except OSError:
                    pass
                removed += 1
                log(f"过期文件已销毁: {name}")
        except Exception:
            continue
    return removed


class UploadError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- handler

class UpHandler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{APP_VERSION}"
    protocol_version = "HTTP/1.1"
    cfg: dict = {}
    upload_dir: Path = Path(".")

    # ---------- low level ----------

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8",
              extra: dict = None, keep_alive: bool = True):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        if not keep_alive:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, obj: dict, keep_alive: bool = True):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", keep_alive=keep_alive)

    def _send_error(self, code: int, message: str, keep_alive: bool = True):
        self._send_json(code, {"ok": False, "error": message}, keep_alive=keep_alive)

    # ---------- auth ----------

    def _check_auth(self) -> bool:
        token = self.cfg.get("token") or ""
        if not token:
            return True
        provided = ""
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
        if not provided:
            qs = parse_qs(urlparse(self.path).query)
            provided = (qs.get("token") or [""])[0]
        return bool(provided) and hmac.compare_digest(provided, token)

    # ---------- path safety ----------

    def _safe_dest(self, filename: str) -> Path:
        """将用户文件名映射为上传目录内的安全绝对路径，防穿越。"""
        name = clean_filename(filename)
        if not name:
            raise UploadError(400, "非法文件名")
        dest = (self.upload_dir / name).resolve()
        if not dest.is_relative_to(self.upload_dir):
            raise UploadError(400, "非法路径")
        return dest

    def _unique_dest(self, dest: Path) -> Path:
        if not self.cfg.get("unique_name", True) or not dest.exists():
            return dest
        stem, suffix = dest.stem, dest.suffix
        for i in range(1, 10000):
            cand = dest.with_name(f"{stem} ({i}){suffix}")
            if not cand.exists():
                return cand
        return dest.with_name(f"{stem}-{int(time.time() * 1000)}{suffix}")

    # ---------- 过期元数据（TTL） ----------

    @property
    def meta_dir(self) -> Path:
        return self.upload_dir / _META_DIR

    def _meta_path(self, name: str) -> Path:
        return self.meta_dir / f"{name}.json"

    def _get_expires(self, name: str) -> int:
        """读取文件过期时间戳；0 表示永久。文件不存在返回 None。"""
        mp = self._meta_path(name)
        if not mp.is_file():
            return None
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            return int(data.get("expires_at", 0) or 0)
        except Exception:
            return None

    def _set_expires(self, name: str, expires_at: int) -> None:
        try:
            self.meta_dir.mkdir(parents=True, exist_ok=True)
            mp = self._meta_path(name)
            if expires_at and expires_at > 0:
                mp.write_text(json.dumps({"expires_at": expires_at}),
                              encoding="utf-8")
            else:
                try:
                    mp.unlink()
                except OSError:
                    pass
        except OSError as e:
            # 元数据写入失败不致命：文件已保存（按永久处理），仅记录日志
            log(f"写入元数据失败 {name}: {e!r}")

    def _drop_file(self, name: str) -> None:
        """删除文件及其元数据（不抛异常）。"""
        try:
            (self.upload_dir / name).unlink(missing_ok=True)
        except OSError:
            pass
        try:
            self._meta_path(name).unlink(missing_ok=True)
        except OSError:
            pass

    def _purge_expired(self) -> int:
        """清理所有已过期文件，返回删除数量。"""
        return purge_expired(self.upload_dir)

    def _is_expired(self, name: str) -> bool:
        exp = self._get_expires(name)
        return bool(exp and exp < time.time())

    # ---------- routes ----------

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path in ("/", "/index.html"):
                self._serve_index()
            elif path.startswith("/static/"):
                self._serve_static(path)
            elif path == "/api/info":
                self._api_info()
            elif path == "/api/files":
                self._api_files()
            elif path.startswith("/files/"):
                self._api_download(path)
            elif path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
            else:
                self._send_error(404, "Not Found")
        except UploadError as e:
            self._send_error(e.code, e.message)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path == "/api/upload":
                if not self._check_auth():
                    self._send_error(401, "未授权：请在页面顶部填写正确口令")
                    return
                self._api_upload()
            elif path == "/api/delete":
                if not self._check_auth():
                    self._send_error(401, "未授权：口令错误或已失效")
                    return
                self._api_delete()
            else:
                self._send_error(404, "Not Found")
        except UploadError as e:
            self._send_error(e.code, e.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # 兜底，避免连接悬挂
            log(f"内部错误: {e!r}")
            try:
                self._send_error(500, "服务器内部错误")
            except Exception:
                pass

    # ---------- index / static ----------

    def _serve_index(self):
        index = Path(__file__).parent / "web" / "index.html"
        if not index.exists():
            self._send_error(500, "缺少 web/index.html")
            return
        html = index.read_text(encoding="utf-8")
        html = html.replace("{{TITLE}}", self.cfg.get("title", "Upload"))
        html = html.replace("{{SUBTITLE}}", self.cfg.get("subtitle", ""))
        body = html.encode("utf-8")
        self._send(200, body, "text/html; charset=utf-8",
                   extra={"Cache-Control": "no-cache"})

    def _serve_static(self, path):
        name = os.path.basename(path)
        if name not in ("style.css", "app.js"):
            self._send_error(404, "Not Found")
            return
        f = Path(__file__).parent / "web" / name
        if not f.exists():
            self._send_error(404, "Not Found")
            return
        ctype = "text/css; charset=utf-8" if name.endswith(".css") else "application/javascript; charset=utf-8"
        self._send(200, f.read_bytes(), ctype, extra={"Cache-Control": "max-age=3600"})

    # ---------- api ----------

    def _api_info(self):
        self._send_json(200, {
            "ok": True,
            "name": APP_NAME,
            "version": APP_VERSION,
            "title": self.cfg.get("title"),
            "subtitle": self.cfg.get("subtitle", ""),
            "require_token": bool(self.cfg.get("token")),
            # 当前请求是否已通过口令校验（带 Authorization / ?token=）
            "authed": self._check_auth(),
            "max_file_size": int(self.cfg.get("max_file_size_mb", 2048)) * 1024 * 1024,
            "allow_delete": bool(self.cfg.get("allow_delete", True)),
            "public_list": bool(self.cfg.get("public_list", False)),
        })

    def _api_files(self):
        if not self.cfg.get("public_list", False) and not self._check_auth():
            self._send_error(401, "未授权")
            return
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self._purge_expired()  # 惰性清理，保证列表不含已过期文件
        files = []
        # 收集 (mtime, path) 快照：stat 失败（并发删除）时跳过，避免拖垮整个列表
        entries = []
        for p in self.upload_dir.iterdir():
            if not p.is_file() or p.name.startswith(".up-"):
                continue
            try:
                entries.append((p.stat().st_mtime, p))
            except OSError:
                continue
        for _, p in sorted(entries, key=lambda e: e[0], reverse=True):
            try:
                st = p.stat()
                files.append({
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "expires_at": self._get_expires(p.name) or 0,
                })
            except OSError:
                continue
        self._send_json(200, {"ok": True, "count": len(files), "files": files})

    def _api_download(self, path):
        name = clean_filename(path[len("/files/"):])
        if not name:
            self._send_error(400, "非法文件名")
            return
        if not self.cfg.get("public_list", False) and not self._check_auth():
            self._send_error(401, "未授权")
            return
        dest = (self.upload_dir / name).resolve()
        if not dest.is_relative_to(self.upload_dir) or not dest.is_file():
            self._send_error(404, "文件不存在")
            return
        if self._is_expired(name):
            self._drop_file(name)
            self._send_error(410, "文件已过期销毁")
            return
        # 先打开文件再发响应头：open 失败可在发头前返回错误状态码
        try:
            f = open(dest, "rb")
        except FileNotFoundError:
            self._send_error(404, "文件不存在")
            return
        except OSError:
            self._send_error(500, "读取文件失败")
            return
        try:
            size = os.fstat(f.fileno()).st_size
            # RFC 5987 编码文件名，兼容中文
            ascii_name = name.encode("ascii", "replace").decode("ascii") or "file"
            cd = f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{_rfc5987(name)}'
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", cd)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while True:
                chunk = f.read(BUF_SIZE)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            f.close()
        log(f'{self.client_address[0]} GET /files/{name} 200 ({size} bytes)')

    def _api_upload(self):
        ct = self.headers.get("Content-Type", "")
        clen_raw = self.headers.get("Content-Length")
        if not ct.startswith("multipart/form-data"):
            raise UploadError(400, "仅支持 multipart/form-data 上传")
        m = re.search(r'boundary="?([^";]+)"?', ct)
        if not m:
            raise UploadError(400, "缺少 multipart boundary")
        boundary = m.group(1).encode("utf-8")
        if clen_raw is None:
            raise UploadError(411, "缺少 Content-Length")
        try:
            content_length = int(clen_raw)
        except ValueError:
            raise UploadError(400, "非法 Content-Length")
        max_bytes = int(self.cfg.get("max_file_size_mb", 2048)) * 1024 * 1024
        if content_length > max_bytes + 1024 * 1024:
            # 请求体未读取即超限：必须关闭连接，避免残留数据污染 keep-alive
            self.close_connection = True
            raise UploadError(413, f"上传内容超过限制（最大 {self.cfg.get('max_file_size_mb')} MB）")

        self.upload_dir.mkdir(parents=True, exist_ok=True)
        parts, fields = self._read_multipart(boundary, max_bytes)
        if not parts:
            raise UploadError(400, "未收到任何文件")

        # 解析销毁时间：前端传相对秒数（如 600），0/空 = 永久
        expires_at = 0
        raw_exp = ""
        if fields.get("expires"):
            raw_exp = fields["expires"][0].strip()
        if raw_exp:
            try:
                secs = int(raw_exp)
                if secs > 0:
                    expires_at = int(time.time()) + secs
            except ValueError:
                expires_at = 0

        allowed = [e.lower().lstrip(".") for e in self.cfg.get("allowed_extensions", [])]
        saved, errors = [], []
        for tmp_path, filename, size in parts:
            try:
                ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
                if allowed and ext not in allowed:
                    raise UploadError(400, f"不允许的文件类型 .{ext or '?'}")
                with _SAVE_LOCK:
                    dest = self._safe_dest(filename)
                    dest = self._unique_dest(dest)
                    os.replace(tmp_path, dest)
                    if expires_at:
                        self._set_expires(dest.name, expires_at)
                item = {"name": dest.name, "size": size}
                if expires_at:
                    item["expires_at"] = expires_at
                saved.append(item)
                log(f'{self.client_address[0]} UPLOAD {dest.name} ({size} bytes)'
                    + (f' 销毁@{time.strftime("%m-%d %H:%M", time.localtime(expires_at))}' if expires_at else ''))
            except UploadError as e:
                errors.append({"name": filename, "error": e.message})
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
        self._send_json(200 if not errors else 207,
                        {"ok": not errors, "files": saved, "errors": errors})

    def _api_delete(self):
        if not self.cfg.get("allow_delete", True):
            self._send_error(403, "已禁止删除")
            return
        try:
            clen = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            clen = 0
        if clen > 65536:
            raise UploadError(413, "请求体过大")
        try:
            data = json.loads(self.rfile.read(clen) or b"{}")
        except Exception:
            raise UploadError(400, "请求体必须是 JSON")
        filename = data.get("filename")
        if not filename:
            raise UploadError(400, "缺少 filename 字段")
        dest = self._safe_dest(filename)
        if not dest.is_file():
            raise UploadError(404, "文件不存在")
        self._drop_file(dest.name)
        log(f'{self.client_address[0]} DELETE {dest.name}')
        self._send_json(200, {"ok": True, "deleted": dest.name})

    # ---------- streaming multipart ----------

    def _read_multipart(self, boundary: bytes, max_bytes: int):
        """流式解析 multipart/form-data，返回 ([(tmp_path, filename, size)], {field: [value]}).

        使用 lookahead 算法区分「数据行」与「boundary 行」：
        读到一行时无法确定其行尾 CRLF 属于数据还是分隔符，
        必须预读下一行，若下一行是 boundary，则当前行去掉行尾 CRLF。
        """
        rfile = self.rfile
        # 跳过 preamble 直到第一个 boundary 行
        while True:
            line = rfile.readline()
            if not line:
                raise UploadError(400, "multipart 数据格式错误")
            is_b, is_e = boundary_kind(line, boundary)
            if is_b:
                if is_e:
                    return [], {}  # 空请求
                break
            if len(line) > _HEADER_LINE_MAX:
                raise UploadError(400, "multipart 数据格式错误")

        parts = []
        fields = {}
        total = 0
        finished = False
        while not finished:
            # ---- part headers
            headers = {}
            boundary_in_headers = False
            while True:
                line = rfile.readline()
                if not line:
                    raise UploadError(400, "multipart 未正常结束")
                if line in (b"\r\n", b"\n", b""):
                    break
                if len(line) > _HEADER_LINE_MAX:
                    raise UploadError(400, "请求头过长")
                is_b, is_e = boundary_kind(line, boundary)
                if is_b:
                    # 防御：header 阶段直接遇到 boundary（空 part）
                    boundary_in_headers = True
                    finished = is_e
                    break
                key, _, value = line.partition(b":")
                key_s = key.decode("ascii", "replace").strip().lower()
                if key_s == "content-disposition":
                    headers[key_s] = _decode_header_value(value.strip())
                else:
                    headers[key_s] = value.decode("utf-8", "replace").strip()
            if boundary_in_headers:
                continue

            cd = headers.get("content-disposition", "")
            filename = parse_content_disposition(cd, "filename")
            field_name = parse_content_disposition(cd, "name")
            if filename is None:
                # 非文件字段：读取字段值（限制大小），并判断是否已到结束标记
                if field_name:
                    value, is_e = self._read_field_value(rfile, boundary, 4096)
                    fields.setdefault(field_name, []).append(value)
                    if is_e:
                        finished = True
                else:
                    if self._skip_part(rfile, boundary):
                        finished = True
                continue

            filename = clean_filename(filename)
            if not filename:
                # 跳过无法清洗的文件部分（若已到结束标记则整体结束）
                if self._skip_part(rfile, boundary):
                    finished = True
                continue

            fd, tmp_path = tempfile.mkstemp(prefix=".up-", dir=str(self.upload_dir))
            size = 0
            over = False
            try:
                with os.fdopen(fd, "wb") as out:
                    buf = rfile.readline()
                    while True:
                        nxt = rfile.readline()
                        if not nxt:
                            raise UploadError(400, "multipart 未正常结束")
                        is_b, is_e = boundary_kind(nxt, boundary)
                        if is_b:
                            if not over:
                                if buf.endswith(b"\r\n"):
                                    buf = buf[:-2]
                                elif buf.endswith(b"\n"):
                                    buf = buf[:-1]
                                out.write(buf)
                                size += len(buf)
                                if size > max_bytes:
                                    over = True
                            if is_e:
                                finished = True
                            break
                        if not over:
                            out.write(buf)
                            size += len(buf)
                            if size > max_bytes:
                                # 超限：标记后继续读完剩余 body（预检保证剩余 <= 1MB），
                                # 避免残留数据污染 keep-alive 连接
                                over = True
                        buf = nxt
                if over:
                    raise UploadError(
                        413, f"文件超过大小限制（最大 {self.cfg.get('max_file_size_mb')} MB）")
                parts.append((tmp_path, filename, size))
                total += size
                if total > max_bytes:
                    raise UploadError(413, "上传总量超过限制")
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                if os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                raise
        return parts, fields

    def _read_field_value(self, rfile, boundary: bytes, limit: int):
        """读取普通表单字段的值，返回 (value_bytes, 是否到结束标记)。"""
        chunks = []
        total = 0
        buf = rfile.readline()
        while True:
            nxt = rfile.readline()
            if not nxt:
                raise UploadError(400, "multipart 未正常结束")
            is_b, is_e = boundary_kind(nxt, boundary)
            if is_b:
                if buf.endswith(b"\r\n"):
                    buf = buf[:-2]
                elif buf.endswith(b"\n"):
                    buf = buf[:-1]
                chunks.append(buf)
                total += len(buf)
                if total > limit:
                    # 字段超限：请求体未读完，关闭连接防 keep-alive 残留
                    self.close_connection = True
                    raise UploadError(400, "表单字段过大")
                return b"".join(chunks), is_e
            chunks.append(buf)
            total += len(buf)
            if total > limit:
                # 字段超限：请求体未读完，关闭连接防 keep-alive 残留
                self.close_connection = True
                raise UploadError(400, "表单字段过大")
            buf = nxt

    def _skip_part(self, rfile, boundary: bytes) -> bool:
        """跳过某个 part 的 body（非文件字段或非法文件名）。

        返回 True 表示已消费到结束标记（--boundary--），整体解析应终止。
        为防止恶意超大 body 耗尽带宽，最多读取 _MAX_SKIP_BODY 字节后强制中止。
        """
        total = 0
        buf = rfile.readline()
        while True:
            nxt = rfile.readline()
            if not nxt:
                raise UploadError(400, "multipart 未正常结束")
            is_b, is_e = boundary_kind(nxt, boundary)
            if is_b:
                return is_e
            total += len(nxt)
            if total > _MAX_SKIP_BODY:
                self.close_connection = True
                raise UploadError(400, "请求体过大")
            buf = nxt


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION} —— 简约唯美的文件上传服务器")
    ap.add_argument("-c", "--config", default="config.json", help="配置文件路径（默认 config.json）")
    ap.add_argument("--port", type=int, help="覆盖配置中的端口")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.port:
        cfg["port"] = args.port

    upload_dir = Path(cfg["upload_dir"]).expanduser().resolve()
    try:
        upload_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        print(f"[error] 无法创建上传目录 {upload_dir}: {e}", flush=True)
        sys.exit(1)

    UpHandler.cfg = cfg
    UpHandler.upload_dir = upload_dir

    server = ThreadingHTTPServer((cfg["host"], cfg["port"]), UpHandler)
    server.daemon_threads = True

    # 后台线程：周期清理已过期的文件
    def cleanup_loop():
        while True:
            time.sleep(_CLEANUP_INTERVAL)
            try:
                removed = purge_expired(upload_dir)
                if removed:
                    log(f"清理线程: 已销毁 {removed} 个过期文件")
            except Exception as e:
                log(f"清理线程异常: {e!r}")

    threading.Thread(target=cleanup_loop, daemon=True).start()

    print("=" * 56, flush=True)
    print(f"  {APP_NAME} v{APP_VERSION} 已启动", flush=True)
    print(f"  访问地址 : http://{cfg['host']}:{cfg['port']}", flush=True)
    print(f"  上传目录 : {upload_dir}", flush=True)
    print(f"  访问口令 : {'已启用（见配置文件 token 字段）' if cfg.get('token') else '未启用（公开访问）'}", flush=True)
    print(f"  单文件上限: {cfg.get('max_file_size_mb')} MB", flush=True)
    print("=" * 56, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在退出...", flush=True)
        server.shutdown()


if __name__ == "__main__":
    main()
