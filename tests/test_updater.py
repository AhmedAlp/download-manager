import os
import subprocess
import sys
import textwrap


def test_newer_downloaded_ytdlp_wheel_wins(tmp_path):
    """A yt-dlp wheel in %APPDATA%\\Barq\\lib that's newer than the bundled one is the one imported."""
    script = textwrap.dedent(f"""
        import os, zipfile, importlib.util
        os.environ["DLM_HOME"] = {str(tmp_path)!r}
        from dlm.core import updater
        src = os.path.dirname(importlib.util.find_spec("yt_dlp").origin)
        whl = updater.lib_dir() / "yt_dlp-2099.1.1-py3-none-any.whl"
        with zipfile.ZipFile(whl, "w") as z:
            for root, _, files in os.walk(src):
                for f in files:
                    if f.endswith(".pyc"):
                        continue
                    full = os.path.join(root, f)
                    data = open(full, "rb").read()
                    if f == "version.py" and root == src:
                        data += b"\\n__version__ = '2099.1.1'\\n"
                    z.writestr(os.path.relpath(full, os.path.dirname(src)), data)
        assert updater.bootstrap_ytdlp()
        import yt_dlp
        from yt_dlp.version import __version__
        assert ".whl" in yt_dlp.__file__, yt_dlp.__file__
        assert __version__ == "2099.1.1", __version__
        print("ok")
    """)
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr


def test_older_wheel_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("DLM_HOME", str(tmp_path))
    from dlm.core import updater
    (updater.lib_dir() / "yt_dlp-2000.1.1-py3-none-any.whl").write_bytes(b"")
    script = f"import os; os.environ['DLM_HOME']={str(tmp_path)!r}; from dlm.core import updater; print(updater.bootstrap_ytdlp())"
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       cwd=os.path.dirname(os.path.dirname(__file__)))
    assert r.stdout.strip() == "None", r.stderr


def test_update_installs_over_the_running_copy(monkeypatch):
    from dlm.core.updater import install_target_args
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    assert install_target_args(r"C:\Program Files\Barq\Barq.exe") == ["/ALLUSERS", r"/DIR=C:\Program Files\Barq"]
    assert install_target_args(r"C:\Users\a\AppData\Local\Programs\Barq\Barq.exe")[0] == "/CURRENTUSER"
