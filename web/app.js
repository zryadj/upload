/* ============ UpServer 前端逻辑 v2（原生 JS，零依赖） ============ */

(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const els = {
    navTitle: $("#navTitle"),
    appTitle: $("#appTitle"),
    subtitle: $("#appSubtitle"),
    lockBtn: $("#lockBtn"),
    lockBtnText: $("#lockBtnText"),
    lockBar: $("#lockBar"),
    lockBarText: $("#lockBarText"),
    tokenInput: $("#tokenInput"),
    unlockBtn: $("#unlockBtn"),
    lockScreen: $("#lockScreen"),
    lockTokenInput: $("#lockTokenInput"),
    lockUnlockBtn: $("#lockUnlockBtn"),
    lockErr: $("#lockErr"),
    lockSub: $("#lockSub"),
    app: $("#app"),
    tabs: document.querySelectorAll(".tab"),
    viewUpload: $("#view-upload"),
    viewFiles: $("#view-files"),
    tabFiles: $("#tabFiles"),
    fileCount: $("#fileCount"),
    fileCount2: $("#fileCount2"),
    dropzone: $("#dropzone"),
    fileInput: $("#fileInput"),
    ttlOptions: document.querySelectorAll('input[name="expires"]'),
    progressWrap: $("#progressWrap"),
    progressLabel: $("#progressLabel"),
    progressPct: $("#progressPct"),
    progressBar: $("#progressBar"),
    cancelUpload: $("#cancelUpload"),
    fileList: $("#fileList"),
    emptyState: $("#emptyState"),
    refreshBtn: $("#refreshBtn"),
    searchInput: $("#searchInput"),
    toast: $("#toast"),
    dzHint: $("#dzHint"),
  };

  const state = {
    info: null,
    token: localStorage.getItem("up_token") || "",
    authed: false,
    uploading: false,
    xhr: null,          // 当前上传的 XHR（用于取消）
    files: [],          // 文件列表缓存（供搜索过滤）
    view: "upload",
  };

  const EXT_TYPE = {
    img: ["jpg", "jpeg", "png", "gif", "webp", "svg", "bmp", "ico", "avif", "heic"],
    vid: ["mp4", "mkv", "webm", "mov", "avi", "flv", "ts", "m4v"],
    aud: ["mp3", "wav", "flac", "aac", "ogg", "m4a", "wma", "mid"],
    arc: ["zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst"],
    doc: ["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "md", "csv", "json", "epub"],
  };

  const API = {
    info: "/api/info",
    files: "/api/files",
    upload: "/api/upload",
    delete: "/api/delete",
  };

  /* ---------------- 工具 ---------------- */

  function fmtSize(bytes) {
    if (bytes === 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    const i = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
    const v = bytes / Math.pow(1024, i);
    return (v >= 100 ? Math.round(v) : v.toFixed(v >= 10 ? 1 : 2)) + " " + units[i];
  }

  function fmtTime(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (d.toDateString() === now.toDateString()) return `今天 ${hm}`;
    const yesterday = new Date(now - 864e5);
    if (d.toDateString() === yesterday.toDateString()) return `昨天 ${hm}`;
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`;
  }

  function fmtRemain(expiresAt) {
    if (!expiresAt) return "";
    const secs = Math.max(0, Math.floor((expiresAt * 1000 - Date.now()) / 1000));
    if (secs <= 0) return "已过期";
    const d = Math.floor(secs / 86400);
    const h = Math.floor((secs % 86400) / 3600);
    const m = Math.floor((secs % 3600) / 60);
    if (d > 0) return d === 1 ? "明天销毁" : `${d} 天后销毁`;
    if (h > 0) return `${h} 小时后销毁`;
    if (m > 0) return `${m} 分钟后销毁`;
    return `${secs} 秒后销毁`;
  }

  function extOf(name) {
    const i = name.lastIndexOf(".");
    return i > 0 ? name.slice(i + 1).toLowerCase() : "";
  }

  function typeOf(name) {
    const e = extOf(name);
    for (const [t, list] of Object.entries(EXT_TYPE)) {
      if (list.includes(e)) return t;
    }
    return "oth";
  }

  function badgeText(name) {
    const e = extOf(name);
    return (e || "file").slice(0, 4);
  }

  let toastTimer = null;
  function toast(msg, kind = "") {
    els.toast.textContent = msg;
    els.toast.className = "toast show" + (kind ? " " + kind : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.className = "toast"; }, 2600);
  }

  function authHeaders(json = false) {
    const h = {};
    if (state.token) h["Authorization"] = "Bearer " + state.token;
    if (json) h["Content-Type"] = "application/json";
    return h;
  }

  function downloadUrl(name) {
    let url = "/files/" + encodeURIComponent(name);
    if (state.info && state.info.require_token && state.token) {
      url += (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(state.token);
    }
    return url;
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      // 降级方案（非 https 环境）
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); return true; } catch (_) { return false; }
      finally { document.body.removeChild(ta); }
    }
  }

  /* ---------------- 解锁 / 锁定 ---------------- */

  async function fetchInfo() {
    const res = await fetch(API.info, { headers: authHeaders() });
    const data = await res.json();
    state.info = data;
    state.authed = !!data.authed;
    if (data.title) document.title = data.title;
    if (data.title) els.navTitle.textContent = data.title;
    if (data.title) els.appTitle.textContent = data.title;
    if (data.subtitle) els.subtitle.textContent = data.subtitle;
    const maxMb = Math.round(data.max_file_size / 1024 / 1024);
    els.dzHint.textContent = `支持批量上传 · 单文件最大 ${maxMb} MB`;
    applyAuthState();
  }

  function applyAuthState() {
    const need = state.info && state.info.require_token;
    if (!need) {
      // 服务器无口令：完全开放，不显示解锁按钮
      state.authed = true;
      els.lockScreen.classList.add("hidden");
      els.lockBar.classList.add("hidden");
      els.app.classList.remove("hidden");
      els.lockBtn.classList.add("hidden");
      return;
    }
    if (state.authed) {
      // 已解锁：隐藏口令输入行，右上角显示「锁定」
      els.lockScreen.classList.add("hidden");
      els.lockBar.classList.add("hidden");
      els.app.classList.remove("hidden");
      els.lockBtn.classList.remove("hidden", "locked");
      els.lockBtn.classList.add("unlocked");
      els.lockBtnText.textContent = "锁定";
      els.lockBtn.setAttribute("aria-label", "锁定");
      loadFiles();
    } else if (state.info.public_list) {
      // 游客模式：口令行可见用于解锁，右上角显示「解锁」
      els.lockScreen.classList.add("hidden");
      els.lockBar.classList.remove("hidden");
      els.app.classList.remove("hidden");
      els.lockBtn.classList.remove("hidden", "unlocked");
      els.lockBtn.classList.add("locked");
      els.lockBtnText.textContent = "解锁";
      els.lockBtn.setAttribute("aria-label", "解锁");
      els.lockBarText.textContent = "游客模式 · 输入口令后可上传";
      loadFiles();
    } else {
      // 完全锁定：口令输入在锁屏，右上角「解锁」点击聚焦锁屏输入
      els.app.classList.add("hidden");
      els.lockBar.classList.add("hidden");
      els.lockScreen.classList.remove("hidden");
      els.lockTokenInput.value = state.token;
      els.lockBtn.classList.remove("hidden", "unlocked");
      els.lockBtn.classList.add("locked");
      els.lockBtnText.textContent = "解锁";
      els.lockBtn.setAttribute("aria-label", "解锁");
      // 锁屏显示后聚焦输入框，方便直接键入口令
      setTimeout(() => els.lockTokenInput.focus(), 60);
    }
  }

  async function doUnlock(tok) {
    if (!tok) return;
    state.token = tok.trim();
    localStorage.setItem("up_token", state.token);
    els.lockErr.classList.add("hidden");
    try {
      await fetchInfo();
      if (!state.authed) {
        els.lockErr.textContent = "口令错误，请重试";
        els.lockErr.classList.remove("hidden");
        toast("口令错误", "err");
        els.lockTokenInput.focus();
        els.lockTokenInput.select();
      } else {
        toast("解锁成功", "ok");
        switchView(state.view);
      }
    } catch (_) {
      toast("无法连接服务器", "err");
    }
  }

  function doLock() {
    state.token = "";
    state.authed = false;
    localStorage.removeItem("up_token");
    els.tokenInput.value = "";
    els.lockTokenInput.value = "";
    els.lockErr.classList.add("hidden");
    fetchInfo();
  }

  /* ---------------- 视图切换 ---------------- */

  function switchView(view) {
    state.view = view;
    els.tabs.forEach((t) => t.classList.toggle("active", t.dataset.view === view));
    els.viewUpload.classList.toggle("hidden", view !== "upload");
    els.viewFiles.classList.toggle("hidden", view !== "files");
    if (view === "files") loadFiles();
  }

  /* ---------------- API ---------------- */

  async function loadFiles() {
    const res = await fetch(API.files, { headers: authHeaders() });
    if (res.status === 401) {
      state.authed = false;
      applyAuthState();
      return;
    }
    const data = await res.json();
    state.files = data.files || [];
    updateFileCount();
    renderFiles();
  }

  function updateFileCount() {
    const n = state.files.length;
    els.fileCount.textContent = n;
    els.fileCount.classList.toggle("hidden", n === 0);
    els.fileCount2.textContent = n ? `· ${n} 个文件` : "";
    // 动态标题：解锁后标签页显示「站点名 · N 个文件」
    const site = window.UP_SITE_TITLE || "UpServer";
    document.title = (state.authed && n > 0) ? `${site} · ${n} 个文件` : site;
    // favicon 书签角标：文件数 > 0 时右上角红点 + 数字
    updateFavicon(n);
  }

  /* ---------- 书签角标（动态 favicon） ---------- */

  let faviconLink = null;
  function updateFavicon(count) {
    if (!faviconLink) {
      faviconLink = document.querySelector('link[rel="icon"]') || document.createElement("link");
      faviconLink.rel = "icon";
      document.head.appendChild(faviconLink);
    }
    const badge = count > 0
      ? `<circle cx="19" cy="5" r="7" fill="#e5484d"/><text x="19" y="5.5" text-anchor="middle" dominant-baseline="central" font-size="9" font-family="Arial,sans-serif" font-weight="700" fill="#fff">${count > 99 ? "99+" : count}</text>`
      : "";
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">' +
      '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#6366f1"/><stop offset="1" stop-color="#a855f7"/></linearGradient></defs>' +
      '<rect width="24" height="24" rx="6" fill="url(#g)"/>' +
      '<path d="M12 5v9m0-9l-3.5 3.5M12 5l3.5 3.5M7 16.5h10" stroke="white" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>' +
      badge + "</svg>";
    faviconLink.href = "data:image/svg+xml," + encodeURIComponent(svg);
  }

  function renderFiles() {
    const kw = els.searchInput.value.trim().toLowerCase();
    const list = kw ? state.files.filter((f) => f.name.toLowerCase().includes(kw)) : state.files;
    els.fileList.innerHTML = "";
    els.emptyState.classList.toggle("hidden", state.files.length > 0);
    if (state.files.length > 0 && list.length === 0) {
      // 搜索无结果
      const li = document.createElement("li");
      li.className = "file-item";
      const meta = document.createElement("div");
      meta.className = "file-meta";
      const nm = document.createElement("div");
      nm.className = "file-name";
      nm.textContent = "没有匹配「" + els.searchInput.value.trim() + "」的文件";
      nm.style.color = "var(--ink-faint)";
      meta.appendChild(nm);
      li.appendChild(meta);
      els.fileList.appendChild(li);
      return;
    }
    const frag = document.createDocumentFragment();
    for (const f of list) {
      frag.appendChild(buildFileRow(f));
    }
    els.fileList.appendChild(frag);
  }

  function buildFileRow(f) {
    const li = document.createElement("li");
    li.className = "file-item";
    li.dataset.name = f.name;

    const badge = document.createElement("span");
    badge.className = "badge " + typeOf(f.name);
    badge.textContent = badgeText(f.name);

    const meta = document.createElement("div");
    meta.className = "file-meta";
    const nm = document.createElement("div");
    nm.className = "file-name";
    nm.textContent = f.name;
    nm.title = f.name;

    const info = document.createElement("div");
    info.className = "file-info";
    info.appendChild(document.createTextNode(fmtSize(f.size) + " · " + fmtTime(f.mtime)));

    // 销毁时间徽章
    if (f.expires_at) {
      const badgeEl = document.createElement("span");
      badgeEl.className = "ttl-badge";
      badgeEl.textContent = "⏳ " + fmtRemain(f.expires_at);
      const dying = f.expires_at * 1000 - Date.now() < 3600 * 1000;
      if (dying) {
        badgeEl.classList.add("dying");
        li.classList.add("expiring");
      }
      info.appendChild(badgeEl);
    } else {
      const badgeEl = document.createElement("span");
      badgeEl.className = "ttl-badge permanent";
      badgeEl.textContent = "永久保存";
      info.appendChild(badgeEl);
    }

    meta.append(nm, info);

    const actions = document.createElement("div");
    actions.className = "file-actions";

    // 复制下载链接
    const cp = document.createElement("button");
    cp.className = "cp-btn";
    cp.title = "复制下载链接";
    cp.setAttribute("aria-label", "复制下载链接 " + f.name);
    cp.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
    cp.addEventListener("click", async () => {
      const ok = await copyText(location.origin + downloadUrl(f.name));
      toast(ok ? "链接已复制" : "复制失败，请手动复制地址", ok ? "ok" : "err");
    });
    actions.appendChild(cp);

    // 下载
    const dl = document.createElement("a");
    dl.className = "dl-btn";
    dl.href = downloadUrl(f.name);
    dl.download = f.name;
    dl.title = "下载";
    dl.setAttribute("aria-label", "下载 " + f.name);
    dl.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v9"/><path d="M5 10l7 7 7-7"/><path d="M4 20h16"/></svg>';
    actions.appendChild(dl);

    // 删除
    if (state.info && state.info.allow_delete) {
      const rm = document.createElement("button");
      rm.className = "rm-btn";
      rm.title = "删除";
      rm.setAttribute("aria-label", "删除 " + f.name);
      rm.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>';
      rm.addEventListener("click", () => handleDelete(f.name, rm, li));
      actions.appendChild(rm);
    }

    li.append(badge, meta, actions);
    return li;
  }

  async function handleDelete(name, btn, li) {
    if (!btn.classList.contains("confirm")) {
      btn.classList.add("confirm");
      btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>';
      setTimeout(() => {
        btn.classList.remove("confirm");
        btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>';
      }, 3000);
      return;
    }
    try {
      const res = await fetch(API.delete, {
        method: "POST",
        headers: authHeaders(true),
        body: JSON.stringify({ filename: name }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "删除失败");
      state.files = state.files.filter((f) => f.name !== name);
      updateFileCount();
      renderFiles();
      toast(`已删除 ${name}`, "ok");
    } catch (e) {
      toast(e.message, "err");
    }
  }

  /* ---------------- 上传 ---------------- */

  function getTtl() {
    for (const r of els.ttlOptions) {
      if (r.checked) return r.value;
    }
    return "0";
  }

  function uploadFiles(fileList) {
    if (!fileList.length) return;
    const files = Array.from(fileList);
    if (state.uploading) {
      toast("已有上传任务进行中", "err");
      return;
    }
    if (state.info && state.info.require_token && !state.authed) {
      toast("请先输入口令解锁", "err");
      return;
    }
    state.uploading = true;
    els.dropzone.classList.add("busy");
    els.progressWrap.classList.remove("hidden");
    els.cancelUpload.classList.remove("hidden");

    const ttl = getTtl();
    let done = 0;
    const total = files.length;

    const next = (i) => {
      if (i >= total) {
        finishAll();
        return;
      }
      const file = files[i];
      uploadOne(file, ttl, (pct) => {
        const overall = (i + pct) / total;
        els.progressLabel.textContent = `正在上传 ${file.name}（${i + 1}/${total}）`;
        els.progressPct.textContent = Math.round(overall * 100) + "%";
        els.progressBar.style.width = Math.round(overall * 100) + "%";
      })
        .then((ok) => { if (ok) done++; next(i + 1); })
        .catch((cancelled) => {
          if (!cancelled) next(i + 1);
        });
    };

    const finishAll = () => {
      state.uploading = false;
      els.dropzone.classList.remove("busy");
      els.fileInput.value = "";
      els.cancelUpload.classList.add("hidden");
      setTimeout(() => {
        els.progressWrap.classList.add("hidden");
        els.progressBar.style.width = "0%";
      }, 600);
      toast(done ? `上传完成，成功 ${done} / ${total} 个文件` : "上传失败，请重试", done ? "ok" : "err");
      loadFiles();
    };

    next(0);
  }

  function uploadOne(file, ttl, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      state.xhr = xhr;
      xhr.open("POST", API.upload);
      if (state.token) xhr.setRequestHeader("Authorization", "Bearer " + state.token);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded / e.total);
      };
      xhr.onload = () => {
        state.xhr = null;
        let data = {};
        try { data = JSON.parse(xhr.responseText); } catch (_) {}
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(true);
        } else {
          toast(data.error || `上传失败（${xhr.status}）`, "err");
          resolve(false);
        }
      };
      xhr.onerror = () => {
        state.xhr = null;
        toast("网络错误，上传中断", "err");
        resolve(false);
      };
      xhr.onabort = () => {
        state.xhr = null;
        reject("cancelled");
      };
      const fd = new FormData();
      fd.append("file", file);
      if (ttl && ttl !== "0") fd.append("expires", ttl);
      xhr.send(fd);
    });
  }

  /* ---------------- 事件绑定 ---------------- */

  function bindEvents() {
    // 解锁
    els.unlockBtn.addEventListener("click", () => doUnlock(els.tokenInput.value));
    els.tokenInput.addEventListener("keydown", (e) => { if (e.key === "Enter") doUnlock(els.tokenInput.value); });
    els.lockUnlockBtn.addEventListener("click", () => doUnlock(els.lockTokenInput.value));
    els.lockTokenInput.addEventListener("keydown", (e) => { if (e.key === "Enter") doUnlock(els.lockTokenInput.value); });

    // 右上角「解锁 / 锁定」动态按钮
    els.lockBtn.addEventListener("click", () => {
      if (state.authed) {
        doLock();
        toast("已锁定", "err");
      } else if (!(state.info && state.info.public_list)) {
        // 锁屏模式：聚焦锁屏口令输入
        els.lockTokenInput.focus();
        els.lockTokenInput.select();
      } else {
        // 游客模式：展开口令行并聚焦
        els.lockBar.classList.remove("hidden");
        els.tokenInput.focus();
      }
    });

    // 切换视图
    els.tabs.forEach((t) => t.addEventListener("click", () => switchView(t.dataset.view)));

    // 上传
    els.dropzone.addEventListener("click", () => { if (!state.uploading) els.fileInput.click(); });
    els.dropzone.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); els.fileInput.click(); }
    });
    els.fileInput.addEventListener("change", () => uploadFiles(els.fileInput.files));
    ["dragenter", "dragover"].forEach((ev) =>
      els.dropzone.addEventListener(ev, (e) => { e.preventDefault(); els.dropzone.classList.add("dragover"); }));
    ["dragleave", "drop"].forEach((ev) =>
      els.dropzone.addEventListener(ev, (e) => { e.preventDefault(); els.dropzone.classList.remove("dragover"); }));
    els.dropzone.addEventListener("drop", (e) => uploadFiles(e.dataTransfer.files));

    // 取消上传
    els.cancelUpload.addEventListener("click", () => {
      if (state.xhr) {
        state.xhr.abort();
        state.uploading = false;
        els.dropzone.classList.remove("busy");
        els.cancelUpload.classList.add("hidden");
        els.progressWrap.classList.add("hidden");
        els.progressBar.style.width = "0%";
        els.fileInput.value = "";
        toast("已取消上传", "err");
      }
    });

    // 文件库
    els.refreshBtn.addEventListener("click", () => loadFiles().catch(() => toast("刷新失败", "err")));
    let searchTimer = null;
    els.searchInput.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(renderFiles, 150);
    });

    // 防止拖入页面其他区域时浏览器直接打开文件
    window.addEventListener("dragover", (e) => e.preventDefault());
    window.addEventListener("drop", (e) => e.preventDefault());
  }

  /* ---------------- 启动 ---------------- */

  async function init() {
    bindEvents();
    try {
      await fetchInfo();
    } catch (_) {
      toast("无法连接服务器", "err");
      els.lockScreen.classList.remove("hidden");
      els.lockSub.textContent = "无法连接服务器";
    }
  }

  init();
})();
