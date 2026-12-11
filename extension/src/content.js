// Barq floating download button.
// Shows a small "Download" button over videos, audio players and large images, and a small icon
// next to links to files. Clicking it sends the media to the Barq app.
(() => {
  if (window.__barqFloat) return;
  window.__barqFloat = true;
  const api = globalThis.browser ?? globalThis.chrome;

  const FILE_EXT = /\.(zip|rar|7z|tar|gz|bz2|xz|iso|exe|msi|apk|dmg|pdf|docx?|xlsx?|pptx?|epub|mp4|mkv|webm|avi|mov|m4v|flv|wmv|mp3|m4a|flac|wav|ogg|opus|aac|torrent|bin|img)(?:$|[?#])/i;
  const BOLT = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path fill="currentColor" d="M13.6 2.2 5.4 13.1h5.3l-1.9 6.6 8.9-11h-5.4l1.7-6.5z"/><rect x="5.5" y="20.4" width="13" height="1.8" rx=".9" fill="currentColor"/></svg>';

  let settings = { floatVideo: true, floatImages: true, floatLinks: true };
  api.runtime.sendMessage({ type: "settings" }).then((r) => { if (r?.settings) settings = r.settings; }).catch(() => {});
  api.storage?.onChanged?.addListener((ch) => {
    for (const k of Object.keys(ch)) if (k in settings || k.startsWith("float")) settings[k] = ch[k].newValue;
  });

  // ------------------------------------------------------------------ UI (shadow DOM, page CSS can't touch it)
  const host = document.createElement("barq-float");
  host.style.cssText = "all:initial;position:fixed;left:0;top:0;width:0;height:0;z-index:2147483647;";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
    <style>
      :host { all: initial; }
      * { box-sizing: border-box; font-family: "Segoe UI", system-ui, sans-serif; }
      .btn { position: fixed; display: none; align-items: center; gap: 6px; height: 30px; padding: 0 12px 0 10px;
        border: 0; border-radius: 15px; cursor: pointer; color: #fff; font-size: 13px; font-weight: 600;
        background: linear-gradient(135deg, #4f8cff, #7c4dff); box-shadow: 0 4px 14px rgba(0,0,0,.35);
        opacity: .94; transition: opacity .15s, transform .15s; pointer-events: auto; white-space: nowrap; }
      .btn:hover { opacity: 1; transform: translateY(-1px); }
      .btn.small { height: 22px; width: 22px; padding: 0; justify-content: center; border-radius: 11px; }
      .btn.small span { display: none; }
      .menu { position: fixed; display: none; min-width: 260px; max-width: 420px; max-height: 320px; overflow: auto;
        background: #1b1e25; color: #e6e8ee; border: 1px solid #2c313c; border-radius: 10px; padding: 6px;
        box-shadow: 0 10px 30px rgba(0,0,0,.45); pointer-events: auto; font-size: 13px; }
      .item { display: flex; justify-content: space-between; gap: 12px; padding: 8px 10px; border-radius: 7px; cursor: pointer; }
      .item:hover { background: #2a3550; }
      .item .sub { color: #8b93a5; font-size: 12px; white-space: nowrap; }
      .head { color: #8b93a5; font-size: 11px; font-weight: 600; letter-spacing: .5px; padding: 6px 10px 4px; text-transform: uppercase; }
      .toast { position: fixed; right: 18px; bottom: 18px; display: none; padding: 10px 14px; border-radius: 10px;
        background: #1b1e25; color: #e6e8ee; border: 1px solid #2c313c; box-shadow: 0 8px 24px rgba(0,0,0,.4); font-size: 13px; }
    </style>
    <button class="btn" part="btn">${BOLT}<span>Download</span></button>
    <div class="menu"></div>
    <div class="toast"></div>`;
  const btn = root.querySelector(".btn");
  const menu = root.querySelector(".menu");
  const toastEl = root.querySelector(".toast");

  function attach() {
    const parent = document.fullscreenElement || document.documentElement;
    if (parent && host.parentNode !== parent) parent.appendChild(host);
  }
  document.addEventListener("fullscreenchange", attach);

  let target = null;      // element the button is showing for
  let targetKind = "";    // video | audio | image | link
  let hideTimer = 0;

  function toast(text) {
    toastEl.textContent = text;
    toastEl.style.display = "block";
    clearTimeout(toast.t);
    toast.t = setTimeout(() => (toastEl.style.display = "none"), 2600);
  }

  function hide() {
    btn.style.display = "none";
    menu.style.display = "none";
    target = null;
  }

  function place(el, kind) {
    const r = el.getBoundingClientRect();
    attach();
    target = el;
    targetKind = kind;
    clearTimeout(hideTimer);
    btn.classList.toggle("small", kind === "link");
    btn.style.display = "flex";
    if (kind === "link") {
      btn.style.left = `${Math.min(window.innerWidth - 26, r.right + 4)}px`;
      btn.style.top = `${r.top + r.height / 2 - 11}px`;
    } else {
      const w = btn.offsetWidth || 110;
      btn.style.left = `${Math.max(4, Math.min(window.innerWidth - w - 4, r.right - w - 10))}px`;
      btn.style.top = `${Math.max(4, r.top + 10)}px`;
    }
  }

  // ------------------------------------------------------------------ finding media under the pointer
  function visibleBox(el, minW, minH) {
    const r = el.getBoundingClientRect();
    if (r.width < minW || r.height < minH) return null;
    if (r.bottom < 0 || r.top > window.innerHeight || r.right < 0 || r.left > window.innerWidth) return null;
    return r;
  }

  function mediaAt(x, y) {
    if (settings.floatVideo !== false) {
      for (const v of document.querySelectorAll("video")) {
        const r = visibleBox(v, 160, 90);
        if (r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return [v, "video"];
      }
      for (const a of document.querySelectorAll("audio")) {
        const r = visibleBox(a, 100, 20);
        if (r && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return [a, "audio"];
      }
    }
    const stack = document.elementsFromPoint(x, y);
    for (const el of stack) {
      if (el === host) continue;
      if (settings.floatLinks !== false) {
        const a = el.closest?.("a[href]");
        if (a && ((FILE_EXT.test(a.href) && /^https?:/i.test(a.href)) || /^magnet:\?/i.test(a.href))) return [a, "link"];
      }
      if (settings.floatImages !== false && el.tagName === "IMG") {
        const r = visibleBox(el, 200, 150);
        if (r && el.naturalWidth >= 300 && el.naturalHeight >= 200) return [el, "image"];
      }
    }
    return null;
  }

  let pending = false;
  document.addEventListener("mousemove", (e) => {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {
      pending = false;
      if (menu.style.display === "block") return;
      const path = e.composedPath ? e.composedPath() : [];
      if (path.includes(host)) { clearTimeout(hideTimer); return; }
      const hit = mediaAt(e.clientX, e.clientY);
      if (hit) {
        if (hit[0] !== target || btn.style.display === "none") place(hit[0], hit[1]);
        else { clearTimeout(hideTimer); place(hit[0], hit[1]); }
      } else if (target) {
        clearTimeout(hideTimer);
        hideTimer = setTimeout(hide, targetKind === "link" ? 600 : 1200);
      }
    });
  }, { passive: true, capture: true });
  window.addEventListener("scroll", () => { if (target && menu.style.display !== "block") place(target, targetKind); }, { passive: true, capture: true });

  // ------------------------------------------------------------------ sending
  async function send(payload) {
    try {
      const r = await api.runtime.sendMessage({ type: "send", payload: { referer: location.href, ...payload } });
      toast(r?.ok ? "Sent to Barq ⚡" : "Barq isn't running. Start the app and try again.");
    } catch {
      toast("Barq extension was updated. Reload this page.");
    }
    hide();
  }

  function fmtSize(n) {
    if (!n || n < 0) return "";
    const u = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(n < 10 && i ? 1 : 0)} ${u[i]}`;
  }

  function pageTitle() {
    return (document.title || "").replace(/\s*[-|–]\s*YouTube\s*$/i, "").trim();
  }

  function directSrc(el) {
    const src = el.currentSrc || el.src || el.querySelector?.("source[src]")?.src || "";
    return /^https?:/i.test(src) ? src : "";
  }

  async function options() {
    const opts = [];
    if (targetKind === "link") return [{ label: "Download this file", url: target.href }];
    if (targetKind === "image") {
      return [{ label: "Download image", sub: `${target.naturalWidth}×${target.naturalHeight}`, url: target.currentSrc || target.src }];
    }
    // Video or audio. The page URL works for YouTube and ~1800 other sites (Barq asks which quality).
    // In an embedded player (iframe), location.href is the embed page (e.g. youtube.com/embed/...), which Barq supports.
    const top = location.href;
    opts.push({ label: targetKind === "audio" ? "Download audio (choose format)" : "Download video (choose quality)",
      sub: location.hostname.replace(/^www\./, ""), url: top, kind: "site" });
    const src = directSrc(target);
    if (src) opts.push({ label: `Download this ${targetKind} file`, sub: "direct", url: src, filename: "" });
    try {
      const { media } = await api.runtime.sendMessage({ type: "media" });
      for (const m of media || []) {
        if (m.url === src) continue;
        opts.push({ label: m.kind, sub: fmtSize(m.size) || (m.url.split("?")[0].split(".").pop() || "").toUpperCase(),
          url: m.url, kind: /stream/i.test(m.kind) ? "site" : undefined, filename: pageTitle(), detected: true });
      }
    } catch {}
    return opts;
  }

  async function openMenu() {
    if (!target) return;
    const opts = await options();
    if (opts.length === 1 && targetKind === "link") return send(opts[0]);
    menu.innerHTML = "";
    let shownDetected = false;
    for (const o of opts) {
      if (o.detected && !shownDetected) {
        shownDetected = true;
        const h = document.createElement("div");
        h.className = "head";
        h.textContent = "Found on this page";
        menu.appendChild(h);
      }
      const it = document.createElement("div");
      it.className = "item";
      const a = document.createElement("span");
      a.textContent = o.label;
      const b = document.createElement("span");
      b.className = "sub";
      b.textContent = o.sub || "";
      it.append(a, b);
      it.title = o.url;
      it.__barqOption = o;
      menu.appendChild(it);
    }
    const r = btn.getBoundingClientRect();
    menu.style.display = "block";
    const w = menu.offsetWidth;
    menu.style.left = `${Math.max(4, Math.min(window.innerWidth - w - 4, r.right - w))}px`;
    menu.style.top = `${Math.min(window.innerHeight - menu.offsetHeight - 4, r.bottom + 6)}px`;
  }

  // Clicks on our button and menu are handled here, on the window, before the page sees them.
  // Pages with pop-up ads (many video hosts) catch every click to open an ad tab or send you back;
  // this script runs before the page's own scripts, so its listener comes first and the page
  // never hears about clicks that are ours.
  const OWN = ["click", "auxclick", "dblclick", "mousedown", "mouseup", "pointerdown", "pointerup",
               "touchstart", "touchend", "contextmenu"];
  for (const type of OWN) {
    window.addEventListener(type, (e) => {
      const path = e.composedPath ? e.composedPath() : [];
      if (!path.includes(host)) return;
      e.stopImmediatePropagation();
      if (type !== "click") {
        if (type === "touchend" || type === "contextmenu") e.preventDefault();
        return;
      }
      e.preventDefault();
      // The shadow root is closed, so the event path stops at the host: look up what was clicked.
      const hit = root.elementFromPoint(e.clientX, e.clientY);
      const item = hit?.closest?.(".item");
      if (item?.__barqOption) send(item.__barqOption);
      else if (hit && btn.contains(hit)) openMenu();
    }, true);
  }
  document.addEventListener("mousedown", (e) => {
    if (!(e.composedPath ? e.composedPath() : []).includes(host)) {
      if (menu.style.display === "block") hide();
    }
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); }, true);
})();
