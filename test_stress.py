# -*- coding: utf-8 -*-
"""专项：并发上传锁 / 超大字段 / 恶意大 body 拒绝"""
import concurrent.futures
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from urllib.parse import quote

ROOT = r"C:\Users\Administrator\Desktop\projects\UP"
PY = sys.executable
PORT = 18081
TOKEN = "testtoken123"
BOUNDARY = "----UpStressBoundary33"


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


def upload(body, timeout=15):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        conn.request("POST", "/api/upload", body=body,
                     headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
                              "Authorization": "Bearer " + TOKEN})
        r = conn.getresponse()
        data = r.read().decode("utf-8", "replace")
        return r.status, data
    except Exception as e:
        return "EXC", repr(e)
    finally:
        conn.close()


def main():
    for f in os.listdir(os.path.join(ROOT, "test-uploads")):
        if f == ".meta":
            for m in os.listdir(os.path.join(ROOT, "test-uploads", ".meta")):
                os.remove(os.path.join(ROOT, "test-uploads", ".meta", m))
            continue
        os.remove(os.path.join(ROOT, "test-uploads", f))
    proc = subprocess.Popen([PY, os.path.join(ROOT, "upserver.py"),
                             "--config", os.path.join(ROOT, "test-config.json")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2.5)
    try:
        # 1. 并发 8 个同名上传（验证 _SAVE_LOCK 防覆盖）
        def one(i):
            return upload(build_body([("same.txt", f"content-{i}".encode())]))
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            results = list(ex.map(one, range(8)))
        ok1 = all(st == 200 for st, _ in results)
        _, body = upload(build_body([("probe.txt", b"p")]))
        # 列表确认 8 个同名都被唯一化保存
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
        conn.request("GET", "/api/files", headers={"Authorization": "Bearer " + TOKEN})
        r = conn.getresponse()
        files = json.loads(r.read())["files"]
        conn.close()
        names = [f["name"] for f in files]
        same_n = [n for n in names if n.startswith("same")]
        ok2 = len(same_n) == 8 and len(set(same_n)) == 8
        # 内容校验：8 个文件互不相同（未被覆盖）
        distinct = {}
        for n in same_n:
            conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=8)
            conn.request("GET", f"/files/{quote(n)}", headers={"Authorization": "Bearer " + TOKEN})
            r = conn.getresponse()
            body = r.read()
            distinct.setdefault(body, []).append(n)
            conn.close()
        ok3 = len(distinct) == 8
        if not ok3:
            print("  distinct 分组:", {k: v for k, v in distinct.items()})
        print(f"[{'PASS' if ok1 and ok2 and ok3 else 'FAIL'}] 并发8同名上传: 全部成功={ok1} "
              f"唯一化={ok2} 内容互异={ok3} -> {sorted(same_n)}")

        # 2. 超大表单字段（10KB > 4KB 上限）→ 400 且不影响后续连接
        big_field = build_body([("a.txt", b"x")], {"expires": "0" * 10240})
        st, body = upload(big_field)
        st2, body2 = upload(build_body([("after_field.txt", b"ok")]))
        print(f"[{'PASS' if st == 400 and st2 == 200 else 'FAIL'}] 超大字段拒绝400({st}) + 后续连接正常({st2})")

        # 3. 恶意跳过 part：非法文件名 + 10MB body → 应快速拒绝（close）而非占用带宽
        evil = build_body([("x.txt", b"x")]).replace(
            b'filename="x.txt"', b'filename="../../../etc/evil.txt"')
        # 在非法文件名 part 后追加一个 10MB 的普通字段 part，测试 _skip_part 上限
        evil_body = evil[:-len(b"\r\n--" + BOUNDARY.encode() + b"--\r\n")] + \
            build_body([], {"huge": "0" * (10 * 1024 * 1024)})[len(b"--" + BOUNDARY.encode() + b"\r\n"):]
        t0 = time.time()
        st3 = "EXC"
        try:
            conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
            conn.request("POST", "/api/upload", body=evil_body,
                         headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
                                  "Authorization": "Bearer " + TOKEN})
            r = conn.getresponse()
            r.read()
            st3 = r.status
            conn.close()
        except Exception:
            pass
        cost = time.time() - t0
        # 服务器在请求体未读完时直接关闭连接（客户端表现为 EXC 或 400），只要足够快即为拒绝成功
        print(f"[{'PASS' if st3 in (400, 'EXC') and cost < 5 else 'FAIL'}] 恶意大body快速拒绝: HTTP={st3} 耗时={cost:.1f}s")

        # 4. 恶意大 body 之后，服务器仍健康
        st4, _ = upload(build_body([("healthy.txt", b"y")]))
        print(f"[{'PASS' if st4 == 200 else 'FAIL'}] 攻击后服务器健康({st4})")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
