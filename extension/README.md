# DLM browser extension

Sends your browser's downloads to the DLM app, and adds right-click options:
**Download link with DLM**, **Download this video/audio with DLM**, **Download video on this page with DLM**
(works on YouTube and other video sites) and **Download all links on this page with DLM**.

If DLM isn't running, downloads stay in the browser as usual.

## Install

The Windows installer puts the extension in `C:\Program Files\DLM\extension\`.
To build it yourself instead: `python tools/build_extension.py` (output in `dist/`).

**Chrome, Brave, Edge**
1. Open `chrome://extensions` (Brave: `brave://extensions`, Edge: `edge://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and choose the `extension-chromium` folder.

**Firefox**
1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on** and choose `dlm-firefox.xpi`.
   (Temporary add-ons are removed when Firefox restarts. For a permanent install, the add-on has to be
   signed for free at addons.mozilla.org as an unlisted add-on, then installed from the signed `.xpi`.)

## Privacy and safety

The extension only talks to DLM on your own PC (`127.0.0.1`). DLM refuses requests from web pages,
so a website can't start downloads on its own.
