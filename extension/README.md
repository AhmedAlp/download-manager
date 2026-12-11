# Barq browser extension

Sends your browser's downloads to the Barq app, and adds right-click options:
**Download link with Barq**, **Download this video/audio with Barq**, **Download video on this page with Barq**
(works on YouTube and other video sites) and **Download all links on this page with Barq**.

**Floating button:** hover over any video (YouTube included), audio player or large image and a
**⚡ Download** button appears in its corner. Hover over a link to a file (zip, exe, pdf, mp4, …) and a small
⚡ icon appears next to it. The button's menu also lists video/audio files and streams (HLS `.m3u8`,
DASH `.mpd`) that the page loaded, even when the page has no download link. The toolbar icon shows how many
were found. You can turn each kind of button off in the extension's popup.

![Floating button](../docs/floating-button.png)

If Barq isn't running, downloads stay in the browser as usual.

## Install

The Windows installer puts the extension in `C:\Program Files\Barq\extension\`.
To build it yourself instead: `python tools/build_extension.py` (output in `dist/`).

**Chrome, Brave, Edge**
1. Open `chrome://extensions` (Brave: `brave://extensions`, Edge: `edge://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and choose the `extension-chromium` folder.
4. To update after installing a new Barq version, click the ↻ (reload) button on the extension's card.

**Firefox**
1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on** and choose `barq-firefox.xpi`.
   (Temporary add-ons are removed when Firefox restarts. For a permanent install, the add-on has to be
   signed for free at addons.mozilla.org as an unlisted add-on, then installed from the signed `.xpi`.)

## Privacy and safety

The extension only talks to Barq on your own PC (`127.0.0.1`). Barq refuses requests from web pages,
so a website can't start downloads on its own.
