"""Interface languages: English (built in), Arabic (right-to-left) and Turkish.

Every text shown to people goes through ``tr("English text {name}", name=value)``. The English text
is the key; the translation tables live in ``dlm/ui/lang/<code>.py`` as ``STRINGS = {english: text}``.
A missing translation falls back to English, so a new string never breaks the app.
"""
from __future__ import annotations

import importlib

LANGUAGES = {"en": "English", "ar": "العربية", "tr": "Türkçe"}
RTL = {"ar"}

_lang = "en"
_table: dict[str, str] = {}


def system_language() -> str:
    try:
        from PySide6.QtCore import QLocale
        code = QLocale.system().name().split("_")[0].lower()
    except Exception:  # noqa: BLE001
        code = "en"
    return code if code in LANGUAGES else "en"


def _load(code: str) -> dict:
    # Plain imports (not importlib), so the Windows build always packs the language tables.
    if code == "ar":
        from .lang import ar as mod
    elif code == "tr":
        from .lang import tr as mod
    else:
        mod = importlib.import_module(f"dlm.ui.lang.{code}")
    return mod.STRINGS


def set_language(code: str) -> str:
    """Switch the interface language ("auto" = the Windows language). Returns the code used."""
    global _lang, _table
    if code in ("", "auto"):
        code = system_language()
    if code not in LANGUAGES:
        code = "en"
    _lang = code
    _table = {} if code == "en" else _load(code)
    global _patterns
    _patterns = None
    return code


def install_qt_translations(app) -> None:
    """Qt's own buttons (Cancel, Yes, No…) in the same language."""
    if _lang == "en":
        return
    from PySide6.QtCore import QLibraryInfo, QTranslator
    t = QTranslator(app)
    if t.load(f"qtbase_{_lang}", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(t)
        app._qt_translator = t  # keep it alive


def language() -> str:
    return _lang


def is_rtl() -> bool:
    return _lang in RTL


def tr(text: str, **values) -> str:
    out = _table.get(text, text)
    if values:
        try:
            return out.format(**values)
        except (KeyError, IndexError, ValueError):
            return text.format(**values)
    return out


_patterns: list | None = None


def _compile():
    """Turn table keys with {placeholders} into regexes, to translate texts made elsewhere
    (e.g. "Waiting for Night (02:00)" from the download engine)."""
    import re
    pats = []
    for key, val in _table.items():
        if "{" not in key:
            continue
        names = re.findall(r"\{(\w+)(?:[:!][^}]*)?\}", key)
        if not names:
            continue
        rx = ""
        pos = 0
        for m in re.finditer(r"\{(\w+)(?:[:!][^}]*)?\}", key):
            rx += re.escape(key[pos:m.start()]) + f"(?P<{m.group(1)}>.+?)"
            pos = m.end()
        rx += re.escape(key[pos:])
        try:
            pats.append((re.compile(rx + r"\Z", re.S), val, key))
        except re.error:
            continue
    pats.sort(key=lambda p: -len(p[2]))  # most specific first
    return pats


def tr_dynamic(text: str) -> str:
    """Translate a finished English text that may contain values (notes, errors)."""
    global _patterns
    if not text or not _table:
        return text
    if text in _table:
        return _table[text]
    if _patterns is None:
        _patterns = _compile()
    for rx, val, _key in _patterns:
        m = rx.match(text)
        if m:
            vals = {k: _table.get(v, v) for k, v in m.groupdict().items()}
            try:
                return val.format(**vals)
            except (KeyError, IndexError, ValueError):
                return text
    return text


def queue_name(q) -> str:
    return tr(q.name) if q.id == "main" else q.name
