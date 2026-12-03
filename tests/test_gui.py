"""Real Tk + C DLL integration checks, runnable with python -m unittest."""
import ctypes
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gui.app import Console, Editor
from gui.bridge import CoreError, Kernel, application_root


@unittest.skipUnless((ROOT / "build" / "os_core.dll").exists(), "Build the C kernel first")
class GuiIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="os-gui-")
        self.kernel = Kernel(Path(self.temporary.name) / "磁盘" / "disk")
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = Console(self.root, self.kernel)
        self.root.update_idletasks()

    def tearDown(self):
        self.app.close()
        self.temporary.cleanup()

    def test_view_projects_real_state_and_paused_clock(self):
        self.assertEqual(self.app.metrics["clock"].get(), "0")
        self.assertEqual(len(self.app.devices.get_children()), 8)
        self.assertEqual(len(self.app.disk_canvas.find_all()), 512)  # one rectangle and label per block
        self.app.select_file("/bin/p01.e")
        self.app.run_selected()
        self.assertGreater(len(self.app.processes.get_children()), 0)
        self.app.single_step()
        self.assertEqual(int(self.app.metrics["clock"].get()), 1)
        self.app.toggle_running()
        self.assertTrue(self.app.timer)
        self.app.pause()
        self.assertFalse(self.app.running)
        self.assertIsNone(self.app.timer)
        self.root.update()
        self.assertEqual(self.kernel.snapshot()["sim"]["clock"], 1)
        self.kernel.check()

    def test_editor_compiles_and_bad_edit_keeps_disk_contents(self):
        editor = Editor(self.app, "/usr/edt.e", "x=12\nx++\nend\n", create=True)
        editor.save()
        self.assertFalse(editor.creating)
        saved = self.kernel.read("/usr/edt.e")
        self.assertIn("x=12", saved)
        entry = next(e for e in self.kernel.snapshot()["fs"]["entries"] if e["path"] == "/usr/edt.e")
        self.assertEqual(entry["size"], 3)
        editor.text.delete("1.0", "end")
        editor.text.insert("1.0", "x=999\nend\n")
        with patch("gui.app.messagebox.showerror") as dialog:
            editor.save()
            self.assertTrue(dialog.called)
        self.assertEqual(self.kernel.read("/usr/edt.e"), saved)
        editor.destroy()

    def test_readonly_action_protects_content_and_command_seed_syncs(self):
        self.app.select_file("/usr/msg.t")
        before = self.kernel.read("/usr/msg.t")
        self.app.toggle_readonly()
        with self.assertRaises(CoreError):
            self.kernel.command("write /usr/msg.t", "replacement")
        self.assertEqual(self.kernel.read("/usr/msg.t"), before)
        self.app.command_var.set("seed 314")
        self.app.execute_command()
        self.assertEqual(self.app.seed_var.get(), "314")
        self.assertEqual(self.kernel.snapshot()["sim"]["seed"], 314)
        self.kernel.check()

    def test_simulation_reset_preserves_utf8_disk_and_ui_selection(self):
        self.kernel.command("create /usr/utf.t", "中文文本 # 保留\n")
        self.app.refresh()
        self.app.select_file("/usr/utf.t")
        self.app.refresh()
        self.assertEqual(self.app.selected_path(), "/usr/utf.t")
        self.kernel.command("run /bin/p01.e")
        self.kernel.step()
        self.app.refresh()
        with patch("gui.app.messagebox.askyesno", return_value=True):
            self.app.reset()
        self.assertEqual(self.kernel.read("/usr/utf.t"), "中文文本 # 保留\n")
        self.assertEqual(self.app.metrics["clock"].get(), "0")
        self.assertEqual(self.app.processes.get_children(), ())
        self.kernel.check()

    def test_nul_input_and_invalid_seed_are_rejected_before_core_call(self):
        with self.assertRaises(CoreError):
            self.kernel.command("create /usr/a.t", "before\x00after")
        self.app.seed_var.set("-1")
        with patch("gui.app.messagebox.showerror") as dialog:
            self.app.apply_seed()
            self.assertTrue(dialog.called)
        self.assertEqual(self.kernel.snapshot()["sim"]["seed"], 42)
        self.assertEqual(application_root(), ROOT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
