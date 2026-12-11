const api = globalThis.browser ?? globalThis.chrome;
const $ = (id) => document.getElementById(id);
const FIELDS = ["enabled", "silent", "floatVideo", "floatImages", "floatLinks", "minSizeMB", "skipExts", "port"];

function msg(text) { $("msg").textContent = text; }

async function currentTab() {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  return tab;
}

function fill(settings) {
  for (const k of FIELDS) {
    const input = $(k);
    if (input.type === "checkbox") input.checked = !!settings[k];
    else input.value = settings[k];
  }
}

async function refresh(fillFields = false) {
  const { status, settings } = await api.runtime.sendMessage({ type: "status" });
  const el = $("status");
  el.className = "status " + (status ? "on" : "off");
  $("status-text").textContent = status
    ? `Connected · ${status.active || 0} downloading`
    : "Barq isn't running. Start the app to catch downloads.";
  if (fillFields) fill(settings);
}

for (const k of FIELDS) {
  $(k).addEventListener("change", async (e) => {
    const t = e.target;
    let v = t.type === "checkbox" ? t.checked : t.type === "number" ? Number(t.value) || 0 : t.value;
    await api.storage.local.set({ [k]: v });
    if (k === "port") refresh();
    msg("Saved.");
  });
}

$("send-page").addEventListener("click", async () => {
  const tab = await currentTab();
  const { ok } = await api.runtime.sendMessage({ type: "send", payload: { url: tab.url, referer: "", kind: "site" } });
  msg(ok ? "Sent to Barq." : "Couldn't reach Barq. Is it running?");
  if (ok) setTimeout(() => window.close(), 700);
});

$("grab").addEventListener("click", async () => {
  const tab = await currentTab();
  msg("Looking for images and videos…");
  const { ok, count } = await api.runtime.sendMessage({ type: "grab", tabId: tab.id });
  msg(ok ? `Found ${count}. Pick the ones you want in Barq.` : count === 0 ? "No images or videos found on this page." : "Couldn't reach Barq. Is it running?");
  if (ok) setTimeout(() => window.close(), 900);
});

$("send-links").addEventListener("click", async () => {
  const tab = await currentTab();
  const { ok, count } = await api.runtime.sendMessage({ type: "allLinks", tabId: tab.id, referer: tab.url });
  msg(ok ? `Sent ${count} links. Review the list in Barq before adding.` : count === 0 ? "No links found on this page." : "Couldn't reach Barq. Is it running?");
});

// Show the saved choices straight away (not after checking whether Barq is running), so a quick
// click can't be undone by a late refresh.
api.runtime.sendMessage({ type: "settings" }).then(({ settings }) => fill(settings)).then(() => refresh());
