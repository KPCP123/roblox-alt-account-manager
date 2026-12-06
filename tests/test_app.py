# tests/test_app.py
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path

from roblox_alt_manager.app import AltManagerApp
from roblox_alt_manager.vault import Vault


def _walk_widgets(widget: tk.Misc) -> list[tk.Misc]:
    out = [widget]
    for child in widget.winfo_children():
        out.extend(_walk_widgets(child))
    return out


class TestApp(unittest.TestCase):
    def test_ui_has_no_set_cookie_or_tag_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = tk.Tk()
            root.withdraw()
            try:
                app = AltManagerApp(root, vault=Vault(Path(tmp) / "v.json"), auto_load_adapters=False)
                root.update_idletasks()
                self.assertEqual(tuple(app._tree["columns"]), ("name", "status"))
                texts = []
                for w in _walk_widgets(root):
                    try:
                        t = str(w.cget("text"))
                        if t:
                            texts.append(t.lower())
                    except tk.TclError:
                        pass
                for forbidden in ("set cookie", "set tag", "tag"):
                    self.assertNotIn(forbidden, texts)
                self.assertFalse(hasattr(app, "_on_set_cookie"))
                self.assertFalse(hasattr(app, "_on_tag_account"))
            finally:
                app._on_close()

    def test_on_close_with_active_bg_updates_exits_cleanly(self):
        code = (
            "import ctypes, tempfile, threading, time, tkinter as tk\n"
            "from pathlib import Path\n"
            "from roblox_alt_manager.app import AltManagerApp\n"
            "from roblox_alt_manager.vault import Vault\n"
            "WM_CLOSE = 0x0010\n"
            "tmp = tempfile.TemporaryDirectory()\n"
            "r = tk.Tk()\n"
            "app = AltManagerApp(r, vault=Vault(Path(tmp.name)/'v.json'), auto_load_adapters=False)\n"
            "def spam():\n"
            "    for i in range(60):\n"
            "        app._post_ui(lambda i=i: app._log_line(f'msg {i}'))\n"
            "        time.sleep(0.005)\n"
            "threading.Thread(target=spam, daemon=True).start()\n"
            "app._start_session_watcher()\n"
            "def trigger_close():\n"
            "    hwnd = ctypes.windll.user32.GetParent(r.winfo_id()) or r.winfo_id()\n"
            "    ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)\n"
            "r.after(80, trigger_close)\n"
            "r.mainloop()\n"
            "print('CLEAN_EXIT')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=6)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stderr.strip(), "")
        self.assertIn("CLEAN_EXIT", proc.stdout)


if __name__ == "__main__":
    unittest.main()
