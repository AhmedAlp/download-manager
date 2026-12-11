// Barq browser extension: sends downloads from the browser to the Barq app.
// Works in Chrome, Brave, Edge (Manifest V3 service worker) and Firefox (background script).
const api = globalThis.browser ?? globalThis.chrome;

const DEFAULTS = {
  enabled: true,      // catch browser downloads and send them to Barq
  port: 51945,        // must match Barq Settings
  minSizeMB: 0,       // let the browser handle files smaller than this (when size is known)
  skipExts: "",       // e.g. "jpg, png, gif"
  silent: false,      // start immediately, without showing Barq's Add dialog
};

async function getSettings() {
  return { ...DEFAULTS, ...(await api.storage.local.get(DEFAULTS)) };
}

async function appStatus(port) {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/ping`, { signal: AbortSignal.timeout(700) });
    if (!r.ok) return null;
    const j = await r.json();
    return j.app === "dlm" ? j : null;
  } catch {
    return null;
  }
}

async function cookieHeader(url) {
  try {
    const cookies = await api.cookies.getAll({ url });
    return cookies.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch {
    return "";
  }
}

async function sendToApp(payload) {
  const s = await getSettings();
  const urls = payload.urls ?? [payload.url];
  const body = {
    urls,
    referer: payload.referer || "",
    filename: payload.filename || "",
    silent: payload.silent ?? s.silent,
    cookies: urls.length === 1 ? await cookieHeader(urls[0]) : "",
  };
  try {
    const r = await fetch(`http://127.0.0.1:${s.port}/add`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(3000),
    });
    return r.ok;
  } catch {
    return false;
  }
}

function notifyNotRunning() {
  api.action?.setBadgeBackgroundColor?.({ color: "#ff5d6c" });
  api.action?.setBadgeText?.({ text: "off" });
  setTimeout(() => api.action?.setBadgeText?.({ text: "" }), 4000);
}

// ---------------------------------------------------------------- catch downloads
const passThrough = new Set(); // downloads we decided to leave to the browser

function extOf(name) {
  const m = /\.([a-z0-9]{1,6})(?:$|[?#])/i.exec(name || "");
  return m ? m[1].toLowerCase() : "";
}

api.downloads.onCreated.addListener(async (item) => {
  const s = await getSettings();
  const url = item.finalUrl || item.url || "";
  if (!s.enabled || passThrough.has(url) || !/^https?:/i.test(url)) return;
  if (item.state && item.state !== "in_progress") return;
  const name = (item.filename || "").split(/[\\/]/).pop();
  const skip = s.skipExts.split(/[\s,;]+/).filter(Boolean).map((e) => e.replace(/^\./, "").toLowerCase());
  if (skip.length && skip.includes(extOf(name || url))) return;
  const size = item.totalBytes > 0 ? item.totalBytes : item.fileSize > 0 ? item.fileSize : -1;
  if (size > 0 && size < s.minSizeMB * 1024 * 1024) return;

  // Hold the browser's download while we check Barq is running.
  try { await api.downloads.pause(item.id); } catch {}
  const status = await appStatus(s.port);
  if (!status) {
    try { await api.downloads.resume(item.id); } catch {}
    return; // Barq not running: the browser keeps the download
  }
  try { await api.downloads.cancel(item.id); } catch {}
  try { await api.downloads.erase({ id: item.id }); } catch {}
  const ok = await sendToApp({ url, referer: item.referrer || "", filename: name });
  if (!ok) {
    // Something went wrong: give the download back to the browser.
    passThrough.add(url);
    api.downloads.download({ url });
    setTimeout(() => passThrough.delete(url), 60000);
  }
});

// ---------------------------------------------------------------- right-click menu
function createMenus() {
  api.contextMenus.removeAll(() => {
    api.contextMenus.create({ id: "dlm-link", title: "Download link with Barq", contexts: ["link"] });
    api.contextMenus.create({ id: "dlm-media", title: "Download this video/audio with Barq", contexts: ["video", "audio"] });
    api.contextMenus.create({ id: "dlm-page", title: "Download video on this page with Barq", contexts: ["page", "frame"] });
    api.contextMenus.create({ id: "dlm-all", title: "Download all links on this page with Barq…", contexts: ["page"] });
  });
}
api.runtime.onInstalled.addListener(createMenus);
api.runtime.onStartup?.addListener(createMenus);

async function allLinks(tabId) {
  const [res] = await api.scripting.executeScript({
    target: { tabId },
    func: () => [...new Set([...document.querySelectorAll("a[href]")].map((a) => a.href).filter((h) => /^https?:/i.test(h)))],
  });
  return res?.result ?? [];
}

async function handleMenu(info, tab) {
  let ok = false;
  const referer = info.pageUrl || tab?.url || "";
  if (info.menuItemId === "dlm-link") ok = await sendToApp({ url: info.linkUrl, referer });
  else if (info.menuItemId === "dlm-media") {
    // A blob: video (streamed in pieces) can't be fetched directly; send the page so Barq finds the video.
    const src = info.srcUrl && /^https?:/i.test(info.srcUrl) ? info.srcUrl : info.pageUrl;
    ok = await sendToApp({ url: src, referer });
  } else if (info.menuItemId === "dlm-page") ok = await sendToApp({ url: info.frameUrl || info.pageUrl, referer: "" });
  else if (info.menuItemId === "dlm-all" && tab?.id != null) {
    const links = await allLinks(tab.id);
    if (links.length) ok = await sendToApp({ urls: links, referer, silent: false });
  }
  if (!ok) notifyNotRunning();
}
api.contextMenus.onClicked.addListener(handleMenu);

// ---------------------------------------------------------------- popup messages
api.runtime.onMessage.addListener((msg, _sender, reply) => {
  (async () => {
    const s = await getSettings();
    if (msg.type === "status") reply({ status: await appStatus(s.port), settings: s });
    else if (msg.type === "send") reply({ ok: await sendToApp(msg.payload) });
    else if (msg.type === "allLinks") {
      const links = await allLinks(msg.tabId).catch(() => []);
      reply({ ok: links.length ? await sendToApp({ urls: links, referer: msg.referer, silent: false }) : false, count: links.length });
    }
  })();
  return true; // async reply
});
