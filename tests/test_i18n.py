import importlib
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from i18n_catalog import catalog  # noqa: E402

from dlm.ui import i18n  # noqa: E402


@pytest.mark.parametrize("lang", ["ar", "tr"])
def test_every_text_is_translated(lang):
    table = importlib.import_module(f"dlm.ui.lang.{lang}").STRINGS
    missing = [k for k in catalog() if k not in table]
    assert not missing, f"{lang}: {len(missing)} missing, e.g. {missing[:5]}"
    for k, v in table.items():
        names = lambda s: set(re.findall(r"\{(\w+)", s))  # noqa: E731
        assert names(k) == names(v), f"{lang}: placeholders differ in {k!r}"


def test_tr_and_dynamic():
    try:
        i18n.set_language("ar")
        assert i18n.is_rtl()
        assert i18n.tr("{done} of {total}", done="1 MB", total="2 MB") == "1 MB من 2 MB"
        assert i18n.tr_dynamic("Waiting for Main queue (02:00)") == "بانتظار القائمة الرئيسية (02:00)"
        assert i18n.tr_dynamic("HTTP 403 (link may have expired)").startswith("HTTP 403")
        assert i18n.tr("Not in the table") == "Not in the table"
        i18n.set_language("tr")
        assert i18n.tr("Pause") == "Duraklat" and not i18n.is_rtl()
    finally:
        i18n.set_language("en")
    assert i18n.tr("Pause") == "Pause"
