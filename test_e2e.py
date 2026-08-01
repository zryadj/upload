# -*- coding: utf-8 -*-
"""UpServer 端到端测试：自动启动服务器 -> 全量测试 -> 清理"""
import http.client
import json
import os
import subprocess
import sys
import time
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
PORT = 18081
TOKEN = "testtoken123"
BOUNDARY = "----UpE2EBoundary77"


def start_server(config="test-config.json"):
    proc = subprocess.Popen(
        [PY, os.path.join(ROOT, "upserver.py"), "--config", os.path.join(ROOT, config)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(30):
        try:
            c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
            c.request("GET", "/api/info")
            c.getresponse().read()
            c.close()
            return proc
        except Exception:
            time.sleep(0.3)
    proc.kill()
    raise RuntimeError("服务器启动失败")


def stop_server(proc):
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()


def build_body(files, fields=None):
    parts = []
    for fn, data in files:
        head = [f'Content-Disposition: form-data; name="file"; filename="{fn}"'.encode(),
                b"Content-Type: application/octet-stream", b"", data]
        parts.append(b"\r\n".join(head))
    for k, v in (fields or {}).items():
        head = [f'Content-Disposition: form-data; name="{k}"'.encode(), b"", v.encode()]
        parts.append(b"\r\n".join(head))
    sep = b"\r\n--" + BOUNDARY.encode() + b"\r\n"
    return b"--" + BOUNDARY.encode() + b"\r\n" + sep.join(parts) + b"\r\n--" + BOUNDARY.encode() + b"--\r\n"


def req(method, path, body=None, token=TOKEN, timeout=8, raw=False):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    headers = {}
    if body is not None:
        headers["Content-Type"] = f"multipart/form-data; boundary={BOUNDARY}"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, (data if raw else data.decode("utf-8", "replace"))
    except Exception as e:
        return "EXC", f"{type(e).__name__}: {e}"
    finally:
        conn.close()


def req_socket(body, timeout=30):
    """socket 协议级发送（大 body 场景使用，规避 http.client 大请求兼容问题）。"""
    import socket as _socket
    s = _socket.create_connection(("127.0.0.1", PORT), timeout=timeout)
    s.settimeout(timeout)
    head = (
        "POST /api/upload HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{PORT}\r\n"
        f"Content-Type: multipart/form-data; boundary={BOUNDARY}\r\n"
        f"Authorization: Bearer {TOKEN}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode()
    try:
        s.sendall(head + body)
        resp = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            resp += chunk
        header, _, _ = resp.partition(b"\r\n\r\n")
        return int(header.split(b"\r\n", 1)[0].split()[1])
    except Exception as e:
        return "EXC"
    finally:
        s.close()


def check(no, desc, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {no}. {desc}" + (f"  ({detail})" if detail else ""))
    return cond


results = []
def T(no, desc, cond, detail=""):
    results.append(check(no, desc, cond, detail))

pass_count = lambda: sum(1 for r in results if r)

def main():
    up_dir = os.path.join(ROOT, "test-uploads")
    # 注意：目录由外部预清空（沙箱批量删除保护），此处不再清理

    proc = start_server()
    print("=== UpServer 端到端测试 ===\n")

    try:
        # 1. 页面
        st, body = req("GET", "/", token=None)
        T(1, "首页 200 且含标题", st == 200 and "Upload" in body, f"HTTP {st}")

        # 2. /api/info
        st, body = req("GET", "/api/info", token=None)
        info = json.loads(body)
        T(2, "info 接口正确(未解锁)", st == 200 and info["require_token"]
          and info["authed"] is False and info["max_file_size"] == 1048576)
        st, body = req("GET", "/api/info")
        info2 = json.loads(body)
        T("2b", "info 接口(带口令自动解锁)", st == 200 and info2["authed"] is True, f"HTTP {st}")
        st, body = req("GET", "/api/info", token="wrongtoken")
        info3 = json.loads(body)
        T("2c", "info 接口(错误口令未解锁)", st == 200 and info3["authed"] is False)

        # 3. 鉴权 401
        st, _ = req("POST", "/api/upload", build_body([("a.txt", b"x")]), token=None)
        T(3, "无口令上传 401", st == 401, f"HTTP {st}")

        # 4. 多文件 + 中文 + 空文件 + 字段
        st, body = req("POST", "/api/upload", build_body(
            [("hello.txt", b"hello upserver\n"), ("中文文件.txt", "中文内容".encode("utf-8")), ("empty.bin", b"")],
            {"note": "ignored"}))
        files = json.loads(body).get("files", [])
        names = {f["name"]: f["size"] for f in files}
        T(4, "多文件+中文+空文件上传", st == 200 and names.get("hello.txt") == 15
          and names.get("中文文件.txt") == 12 and names.get("empty.bin") == 0,
          f"HTTP {st} {names}")

        # 4b. 该连接关闭后，新建连接应正常（keep-alive 无残留）
        st, body = req("POST", "/api/upload", build_body([("keepalive.txt", b"ok")]))
        T("4b", "上传后新连接正常", st == 200, f"HTTP {st}")

        # 5. 重名自动改名
        st, body = req("POST", "/api/upload", build_body([("hello.txt", b"dup")]))
        names2 = [f["name"] for f in json.loads(body).get("files", [])]
        T(5, "重名自动改名", names2 and names2[0] != "hello.txt", str(names2))

        # 6. 大小限制 413 (2MB > 1MB) —— socket 层发送大 body
        big = os.urandom(2 * 1024 * 1024)
        st6 = req_socket(build_body([("big.bin", big)]), timeout=30)
        T(6, "超限文件 413", st6 == 413, f"HTTP {st6}")

        # 7. 路径穿越 400
        st, body = req("POST", "/api/upload", build_body([("evil.txt", b"x")]).replace(
            b'filename="evil.txt"', b'filename="../../../etc/evil.txt"'))
        T(7, "穿越文件名 400", st == 400, f"HTTP {st}")

        # 8. 绝对路径文件名 400
        st, _ = req("POST", "/api/upload", build_body([("evil.txt", b"x")]).replace(
            b'filename="evil.txt"', b'filename="/etc/cron.d/evil"'))
        T(8, "绝对路径文件名 400", st == 400, f"HTTP {st}")

        # 9. fakepath 兼容
        st, body = req("POST", "/api/upload", build_body([("legacy.txt", b"x")]).replace(
            b'filename="legacy.txt"', b'filename="C:\\fakepath\\legacy.txt"'))
        T(9, "IE fakepath 兼容 200", st == 200, f"HTTP {st}")

        # 10. 文件列表（public_list=false：无口令 401，有口令 200）
        st, _ = req("GET", "/api/files", token=None)
        T("10a", "列表无口令 401", st == 401, f"HTTP {st}")
        st, body = req("GET", "/api/files")
        data = json.loads(body)
        names_all = [f["name"] for f in data["files"]]
        T("10b", "列表有口令 200", st == 200 and "中文文件.txt" in names_all and "hello.txt" in names_all,
          f"HTTP {st}")

        # 11. 下载（URL 编码中文，无口令 401 / 有口令 200）
        enc = quote("中文文件.txt")
        st, _ = req("GET", f"/files/{enc}", token=None)
        T("11a", "下载无口令 401", st == 401, f"HTTP {st}")
        st, body = req("GET", f"/files/{enc}")
        T("11b", "下载中文文件 200", st == 200 and body == "中文内容", f"HTTP {st}")

        # 12. 下载响应头安全
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
        conn.request("GET", f"/files/{enc}", headers={"Authorization": "Bearer " + TOKEN})
        r = conn.getresponse()
        headers = dict(r.getheaders())
        r.read()
        conn.close()
        T(12, "下载为附件+nosniff", r.status == 200 and "attachment" in headers.get("Content-Disposition", "")
          and headers.get("X-Content-Type-Options") == "nosniff")

        # 13. 下载路径穿越（无口令 401 或非法名 400 均视为被拒）
        st, _ = req("GET", "/files/..%2F..%2Fetc%2Fpasswd", token=None)
        T(13, "下载穿越被拒", st in (400, 401, 404), f"HTTP {st}")

        # 14. 删除无口令 401
        st, _ = req("POST", "/api/delete", json.dumps({"filename": "hello.txt"}).encode(), token=None)
        T(14, "删除无口令 401", st == 401, f"HTTP {st}")

        # 15. 删除有口令 200
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
        conn.request("POST", "/api/delete",
                     json.dumps({"filename": "hello.txt"}).encode(),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN})
        r = conn.getresponse()
        r.read()
        conn.close()
        T(15, "删除有口令 200", r.status == 200, f"HTTP {r.status}")

        # 16. ?token= 参数鉴权
        st, _ = req("POST", "/api/upload?token=" + TOKEN, build_body([("q.txt", b"q")]), token=None)
        T(16, "?token= 参数鉴权", st == 200, f"HTTP {st}")

        # 17. 大文件 20MB 流式（临时放宽限制）
        with open(os.path.join(ROOT, "test-config-big.json"), "w", encoding="utf-8") as f:
            json.dump({"host": "127.0.0.1", "port": PORT, "upload_dir": "./test-uploads",
                       "token": TOKEN, "max_file_size_mb": 100, "unique_name": True}, f)
        stop_server(proc)
        proc = start_server("test-config-big.json")  # 用新配置重启
        data20 = os.urandom(20 * 1024 * 1024)
        st, body = req("POST", "/api/upload", build_body([("large20m.bin", data20)]), timeout=120)
        ok17 = st == 200
        if ok17:
            enc2 = quote("large20m.bin")
            st2, down = req("GET", f"/files/{enc2}", timeout=60, raw=True)
            ok17 = st2 == 200 and down == data20
        T(17, "20MB 大文件上传下载一致", ok17, f"HTTP {st}")

        # 18. 静态资源
        st, _ = req("GET", "/static/style.css", token=None)
        T(18, "静态资源 200", st == 200, f"HTTP {st}")

        # 19. 404
        st, _ = req("GET", "/no-such-page", token=None)
        T(19, "未知路由 404", st == 404, f"HTTP {st}")

        # 20. 覆盖策略（unique_name=false 时覆盖）
        with open(os.path.join(ROOT, "test-config-ow.json"), "w", encoding="utf-8") as f:
            json.dump({"host": "127.0.0.1", "port": PORT, "upload_dir": "./test-uploads",
                       "token": TOKEN, "max_file_size_mb": 100, "unique_name": False}, f)
        stop_server(proc)
        proc = start_server("test-config-ow.json")
        req("POST", "/api/upload", build_body([("ow.txt", b"first")]))
        st, body = req("POST", "/api/upload", build_body([("ow.txt", b"second")]))
        names_ow = [f["name"] for f in json.loads(body).get("files", [])]
        st2, down = req("GET", "/files/ow.txt")
        T(20, "unique_name=false 覆盖模式", st == 200 and names_ow == ["ow.txt"] and down == "second",
          f"HTTP {st} names={names_ow}")

        # ---------- TTL 过期销毁（切回默认配置） ----------
        stop_server(proc)
        proc = start_server("test-config.json")

        # 21. 上传带 expires=60 → 响应与列表均含 expires_at
        st, body = req("POST", "/api/upload", build_body([("ttl1.txt", b"ttl")], {"expires": "60"}))
        f21 = json.loads(body).get("files", [])
        has_exp = bool(f21 and f21[0].get("expires_at", 0))
        _, body2 = req("GET", "/api/files")
        f21l = {f["name"]: f.get("expires_at", 0) for f in json.loads(body2).get("files", [])}
        T(21, "上传带销毁时间(60s)", st == 200 and has_exp and f21l.get("ttl1.txt", 0) > 0,
          f"HTTP {st} has_exp={has_exp}")

        meta_dir = os.path.join(ROOT, "test-uploads", ".meta")
        os.makedirs(meta_dir, exist_ok=True)

        # 22. 已过期文件在列表接口被惰性清理（文件 + meta 一并删除）
        with open(os.path.join(ROOT, "test-uploads", "expired.bin"), "wb") as f:
            f.write(b"x")
        with open(os.path.join(meta_dir, "expired.bin.json"), "w", encoding="utf-8") as f:
            json.dump({"expires_at": int(time.time()) - 10}, f)
        st, body = req("GET", "/api/files")
        names = [f["name"] for f in json.loads(body).get("files", [])]
        gone = "expired.bin" not in names
        meta_gone = not os.path.exists(os.path.join(meta_dir, "expired.bin.json"))
        T(22, "过期文件列表时自动清理", st == 200 and gone and meta_gone,
          f"gone={gone} meta_gone={meta_gone}")

        # 23. 下载已过期文件 → 410 Gone
        with open(os.path.join(ROOT, "test-uploads", "expired2.bin"), "wb") as f:
            f.write(b"x")
        with open(os.path.join(meta_dir, "expired2.bin.json"), "w", encoding="utf-8") as f:
            json.dump({"expires_at": int(time.time()) - 10}, f)
        st, _ = req("GET", "/files/expired2.bin")
        T(23, "下载过期文件 410", st == 410, f"HTTP {st}")

        # 24. 默认永久保存（无 expires 字段）
        st, body = req("POST", "/api/upload", build_body([("perm.txt", b"p")]))
        f24 = json.loads(body).get("files", [])
        T(24, "默认永久保存", st == 200 and f24 and not f24[0].get("expires_at", 0))

        # 25. 删除文件连带清理元数据
        req("POST", "/api/upload", build_body([("delttl.txt", b"d")], {"expires": "3600"}))
        meta_p = os.path.join(meta_dir, "delttl.txt.json")
        existed = os.path.exists(meta_p)
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
        conn.request("POST", "/api/delete", json.dumps({"filename": "delttl.txt"}).encode(),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN})
        r = conn.getresponse(); r.read(); conn.close()
        T(25, "删除连带清理元数据", r.status == 200 and existed and not os.path.exists(meta_p),
          f"HTTP {r.status} existed={existed} meta_left={os.path.exists(meta_p)}")

        # 26. 过期文件下载后确认已销毁（独立文件，避免与 23 冲突）
        with open(os.path.join(ROOT, "test-uploads", "expired3.bin"), "wb") as f:
            f.write(b"x")
        with open(os.path.join(meta_dir, "expired3.bin.json"), "w", encoding="utf-8") as f:
            json.dump({"expires_at": int(time.time()) - 10}, f)
        st, _ = req("GET", "/files/expired3.bin")
        T(26, "过期文件下载后已销毁",
          st == 410 and not os.path.exists(os.path.join(ROOT, "test-uploads", "expired3.bin")), f"HTTP {st}")
    finally:
        stop_server(proc)

    total = len(results)
    passed = sum(1 for r in results if r)
    print(f"\n=== 测试完成: {passed}/{total} 通过 ===")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
