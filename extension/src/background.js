// Barq browser extension: sends downloads from the browser to the Barq app.
// Works in Chrome, Brave, Edge (Manifest V3 service worker) and Firefox (background script).
const api = globalThis.browser ?? globalThis.chrome;

const DEFAULTS = {
  enabled: true,      // catch browser downloads and send them to Barq
  port: 51945,        // must match Barq Settings
  minSizeMB: 0,       // let the browser handle files smaller than this (when size is known)
  skipExts: "",       // e.g. "jpg, png, gif"
  silent: false,      // start immediately, without showing Barq's Add dialog
  floatVideo: true,   // floating Download button over videos and audio
  floatImages: true,  // ... over large images
  floatLinks: true,   // small icon next to links to files (zip, exe, pdf, mp4, ...)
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
    // "Start right away" only skips the dialog for downloads caught from the browser. When you
    // choose Barq yourself (floating button, right-click, popup), Barq asks about quality and options.
    silent: payload.silent ?? (payload.caught ? s.silent : false),
    kind: payload.kind || "",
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
  const ok = await sendToApp({ url, referer: item.referrer || "", filename: name, caught: true });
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
    ok = await sendToApp({ url: src, referer, kind: src === info.pageUrl ? "site" : "" });
  } else if (info.menuItemId === "dlm-page") ok = await sendToApp({ url: info.frameUrl || info.pageUrl, referer: "", kind: "site" });
  else if (info.menuItemId === "dlm-all" && tab?.id != null) {
    const links = await allLinks(tab.id);
    if (links.length) ok = await sendToApp({ urls: links, referer, silent: false });
  }
  if (!ok) notifyNotRunning();
}
api.contextMenus.onClicked.addListener(handleMenu);

// ---------------------------------------------------------------- media sniffing
// Watch network responses for video/audio files and streams (HLS .m3u8, DASH .mpd), per tab,
// so the floating button can offer them even when the page has no download link.
const MEDIA_TYPES = /^(video|audio)\/|mpegurl|dash\+xml|application\/vnd\.apple|application\/x-mpegurl/i;
const MEDIA_EXT = /\.(mp4|m4v|webm|mkv|mov|flv|mp3|m4a|aac|ogg|opus|flac|wav|m3u8|mpd)(?:$|[?#])/i;
const SEGMENT = /\.(ts|m4s|aac|vtt|webvtt)(?:$|[?#])|[?&](range|bytestart|byteend)=|\/seg-?\d|\/chunk-?\d|\/frag/i;
const SKIP_HOSTS = /(^|\.)(googlevideo\.com|doubleclick\.net|googlesyndication\.com)$/i; // handled via the page URL
const memMedia = new Map();
const store = api.storage.session ?? null;

async function getMedia(tabId) {
  if (store) {
    const k = `media:${tabId}`;
    return (await store.get(k))[k] ?? [];
  }
  return memMedia.get(tabId) ?? [];
}

async function setMedia(tabId, list) {
  if (store) await store.set({ [`media:${tabId}`]: list });
  else memMedia.set(tabId, list);
  const n = list.length;
  api.action?.setBadgeBackgroundColor?.({ color: "#4f8cff", tabId });
  api.action?.setBadgeText?.({ text: n ? String(n) : "", tabId });
}

function header(headers, name) {
  const h = headers?.find((x) => x.name.toLowerCase() === name);
  return h ? h.value : "";
}

api.webRequest.onHeadersReceived.addListener(
  (d) => {
    if (d.tabId < 0 || !/^https?:/i.test(d.url) || d.statusCode >= 400) return;
    let host = "";
    try { host = new URL(d.url).hostname; } catch { return; }
    if (SKIP_HOSTS.test(host)) return;
    const type = header(d.responseHeaders, "content-type").split(";")[0].trim().toLowerCase();
    const isManifest = /mpegurl|dash\+xml/i.test(type) || /\.(m3u8|mpd)(?:$|[?#])/i.test(d.url);
    if (!isManifest && (SEGMENT.test(d.url) || type === "video/mp2t")) return; // pieces of a stream
    if (!MEDIA_TYPES.test(type) && !MEDIA_EXT.test(d.url)) return;
    if (/^(text\/html|application\/json|image\/)/.test(type)) return;
    const range = header(d.responseHeaders, "content-range");
    let size = Number(range ? range.split("/")[1] : header(d.responseHeaders, "content-length")) || -1;
    if (!isManifest && size > 0 && size < 200 * 1024) return; // tiny: sounds, previews
    const kind = isManifest ? (/mpd|dash/i.test(d.url + type) ? "DASH stream" : "HLS stream")
      : type.startsWith("audio") || /\.(mp3|m4a|aac|ogg|opus|flac|wav)/i.test(d.url) ? "Audio" : "Video";
    (async () => {
      const list = await getMedia(d.tabId);
      const key = d.url.split("#")[0];
      const i = list.findIndex((m) => m.url === key);
      const item = { url: key, kind, size, type, ts: Date.now() };
      if (i >= 0) list[i] = { ...list[i], size: Math.max(list[i].size, size) };
      else list.unshift(item);
      await setMedia(d.tabId, list.slice(0, 30));
    })();
  },
  { urls: ["<all_urls>"], types: ["media", "xmlhttprequest", "other", "object", "sub_frame"] },
  ["responseHeaders"],
);

api.tabs.onUpdated.addListener((tabId, info) => {
  if (info.status === "loading" && info.url) setMedia(tabId, []); // new page
});
api.tabs.onRemoved.addListener((tabId) => {
  if (store) store.remove(`media:${tabId}`);
  else memMedia.delete(tabId);
});

// ---------------------------------------------------------------- popup messages
api.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type === "send" && !msg.payload.referer && _sender.tab?.url) msg.payload.referer = _sender.tab.url;
  (async () => {
    const s = await getSettings();
    if (msg.type === "status") reply({ status: await appStatus(s.port), settings: s });
    else if (msg.type === "media") reply({ media: await getMedia(msg.tabId ?? _sender.tab?.id) });
    else if (msg.type === "settings") reply({ settings: s });
    else if (msg.type === "send") reply({ ok: await sendToApp(msg.payload) });
    else if (msg.type === "allLinks") {
      const links = await allLinks(msg.tabId).catch(() => []);
      reply({ ok: links.length ? await sendToApp({ urls: links, referer: msg.referer, silent: false }) : false, count: links.length });
    }
  })();
  return true; // async reply
});
