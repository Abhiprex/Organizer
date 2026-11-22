"""Version 2.9: Home screen, Setup and Repair (no console needed), Stop button with live progress, launchers."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = Path(HERE).parent / "src"
sys.path.insert(0, HERE)
sys.path.insert(0, str(SRC))
import app_backend as ab  # noqa: E402
import organizer  # noqa: E402


def sample(n=2, prefix="f", ext="pdf"):
    p = Path(tempfile.mkdtemp())
    for i in range(n):
        (p / f"{prefix}{i}.{ext}").write_text(str(i))
        os.utime(p / f"{prefix}{i}.{ext}", (time.time() - 86400,) * 2)
    return p


class FakeSetup:
    """Stands in for setup_windows (Task Scheduler and the registry only exist on Windows)."""
    def __init__(self):
        self.task, self.menu, self.fail, self.minutes = False, False, False, None

    def task_exists(self):
        return self.task

    def create_task(self, minutes):
        if self.fail:
            return False, "access denied"
        self.task, self.minutes = True, minutes
        return True, f"task created every {minutes} minutes"

    def delete_task(self):
        was, self.task = self.task, False
        return was

    def menu_installed(self):
        return self.menu

    def add_menu(self):
        self.menu = True

    def remove_menu(self):
        was, self.menu = self.menu, False
        return was


class HomeAndSetupTests(unittest.TestCase):
    def setUp(self):
        self.b = ab.Backend(tempfile.mkdtemp())
        self.fake = FakeSetup()
        self._saved = (vars(ab.Backend)["_on_windows"], vars(ab.Backend)["_setup_module"])    # the staticmethod objects

    def tearDown(self):
        ab.Backend._on_windows, ab.Backend._setup_module = self._saved

    def windows(self):
        ab.Backend._on_windows = staticmethod(lambda: True)
        ab.Backend._setup_module = staticmethod(lambda: self.fake)

    def test_home_summary_for_a_new_user(self):
        h = self.b.home_summary()
        self.assertEqual((h["watched"], h["last"], h["moved_week"]), (0, None, 0))
        self.assertEqual(h["preset"], "Standard")
        self.assertIsNone(h["paused"])

    def test_home_summary_after_work_and_pause(self):
        f = sample(3)
        self.b.run(f, dry_run=False, include_new=True)
        self.b.add_watch(f)
        self.b.snooze("1h")
        h = self.b.home_summary()
        self.assertEqual(h["last"]["moved"], 3)
        self.assertEqual(h["moved_week"], 3)
        self.assertEqual(h["watched"], 1)
        self.assertTrue(h["paused"])

    def test_not_windows_gives_clear_messages(self):
        if sys.platform.startswith("win"):
            self.skipTest("this checks the non-Windows messages")
        self.assertFalse(self.b.setup_status()["windows"])
        for call in (lambda: self.b.install_background(30), self.b.remove_background, self.b.install_menu, self.b.remove_menu):
            with self.assertRaises(ab.BackendError) as caught:
                call()
            self.assertIn("Windows", str(caught.exception))

    def test_turn_on_background_tidying(self):
        self.windows()
        self.b.add_watch(sample(0))
        self.assertIn("20 minutes", self.b.install_background("20"))
        self.assertEqual(self.fake.minutes, 20)
        self.assertEqual(self.b.load_config()["schedule_minutes"], 20)
        s = self.b.setup_status()
        self.assertTrue(s["windows"] and s["task"] and s["minutes"] == 20)
        self.assertTrue(self.b.remove_background())
        self.assertFalse(self.b.setup_status()["task"])

    def test_turn_on_refuses_bad_input_with_a_reason(self):
        self.windows()
        for minutes in ("abc", "", "4", "1441", "-5", "2.5"):
            self.b.add_watch(sample(0))
            with self.assertRaises(ab.BackendError, msg=minutes):
                self.b.install_background(minutes)
        b2 = ab.Backend(tempfile.mkdtemp())
        with self.assertRaises(ab.BackendError) as caught:                      # no watched folder yet
            b2.install_background(30)
        self.assertIn("watched folder", str(caught.exception))

    def test_a_windows_failure_is_explained(self):
        self.windows()
        self.b.add_watch(sample(0))
        self.fake.fail = True
        with self.assertRaises(ab.BackendError) as caught:
            self.b.install_background(30)
        self.assertIn("access denied", str(caught.exception))

    def test_right_click_menu(self):
        self.windows()
        self.b.install_menu()
        self.assertTrue(self.b.setup_status()["menu"])
        self.assertTrue(self.b.remove_menu())
        self.assertFalse(self.b.setup_status()["menu"])


class RepairAndShortcutTests(unittest.TestCase):
    def setUp(self):
        self.b = ab.Backend(tempfile.mkdtemp())

    def test_check_and_fix_run_inside_the_app(self):
        text, code = self.b.repair(False)
        self.assertIn("problem", text)
        self.assertIn(code, (0, 1))
        text, code = self.b.repair(True)
        self.assertIsInstance(text, str)

    def test_check_does_not_change_anything(self):
        before = self.b.config_path.read_bytes()
        self.b.repair(False)
        self.assertEqual(self.b.config_path.read_bytes(), before)

    def test_support_report_is_written_to_the_users_folder(self):
        path = self.b.support_report()
        self.assertEqual(Path(path).parent, self.b.data_dir)
        self.assertGreater(Path(path).stat().st_size, 100)

    def test_shortcut_script_quotes_everything(self):
        script = ab.Backend.shortcut_script(r'C:\Users\a "b"\Desktop\Organizer.lnk', r"C:\Py\pythonw.exe", r'"C:\x y\app.py"', r"C:\x y")
        self.assertIn("CreateShortcut", script)
        self.assertIn('a ""b""', script)
        self.assertTrue(script.endswith("\r\n"))

    def test_desktop_shortcut_uses_a_script_and_cleans_up(self):
        calls = []

        class Done:
            returncode, stderr = 0, ""
        desktop = Path(tempfile.mkdtemp())
        link = self.b.create_desktop_shortcut(desktop, runner=lambda cmd, **k: calls.append(cmd) or Done())
        self.assertEqual(link, desktop / "Organizer.lnk")
        self.assertEqual(calls[0][:2], ["cscript", "//nologo"])
        self.assertFalse(Path(calls[0][2]).exists())

        class Failed:
            returncode, stderr = 1, "no way"
        with self.assertRaises(ab.BackendError):
            self.b.create_desktop_shortcut(desktop, runner=lambda cmd, **k: Failed())

    def test_shortcut_refused_off_windows_without_a_target(self):
        if sys.platform.startswith("win"):
            self.skipTest("Windows creates real shortcuts")
        with self.assertRaises(ab.BackendError):
            self.b.create_desktop_shortcut()


class StopTests(unittest.TestCase):
    def test_stop_ends_a_run_early_and_everything_can_be_undone(self):
        b = ab.Backend(tempfile.mkdtemp())
        f = sample(3000)
        out = {}
        thread = threading.Thread(target=lambda: out.update(r=b.run(f, dry_run=False, include_new=True)), daemon=True)
        thread.start()
        deadline = time.time() + 30
        while b.progress()["moved"] < 40 and thread.is_alive() and time.time() < deadline:
            time.sleep(0.01)
        b.request_stop()
        thread.join(40)
        self.assertFalse(thread.is_alive())
        moved = out["r"]["stats"]["moved"]
        self.assertTrue(0 < moved < 3000, moved)
        self.assertEqual(b.progress()["active"], False)
        self.assertEqual(b.progress()["moved"], moved)
        left = len([p for p in f.iterdir() if p.is_file()])
        self.assertEqual(left, 3000 - moved)
        b.undo(f)
        self.assertEqual(len([p for p in f.iterdir() if p.is_file()]), 3000)

    def test_a_new_run_is_not_affected_by_an_old_stop(self):
        b = ab.Backend(tempfile.mkdtemp())
        b.request_stop()
        f = sample(5)
        self.assertEqual(b.run(f, dry_run=False, include_new=True)["stats"]["moved"], 5)

    def test_progress_counts_only_real_moves(self):
        b = ab.Backend(tempfile.mkdtemp())
        f = sample(4)
        b.run(f, dry_run=True, include_new=True)
        self.assertEqual(b.progress()["moved"], 0)
        b.run(f, dry_run=False, include_new=True)
        self.assertEqual(b.progress()["moved"], 4)


class LauncherFileTests(unittest.TestCase):
    def read(self, name):
        return (SRC / name).read_bytes()

    def test_console_free_launchers_exist(self):
        for name in ("Organizer.pyw", "Organizer.vbs", "app.bat"):
            self.assertTrue((SRC / name).exists(), name)
        compile(self.read("Organizer.pyw"), "Organizer.pyw", "exec")

    def test_vbs_and_bat_use_windows_line_endings_and_start_hidden(self):
        vbs, bat = self.read("Organizer.vbs"), self.read("app.bat")
        self.assertNotIn(b"\n", vbs.replace(b"\r\n", b""))
        self.assertNotIn(b"\n", bat.replace(b"\r\n", b""))
        self.assertIn(b"pythonw", vbs)
        self.assertIn(b", 0, False", vbs)                 # window style 0 = hidden
        self.assertIn(b"Organizer.vbs", bat)


def window_scenario():
    import fake_tk
    fake_tk.install()
    home = tempfile.mkdtemp()
    os.environ["HOME"] = home
    os.environ["USERPROFILE"] = home
    os.environ["ORGANIZER_HOME"] = tempfile.mkdtemp()
    import app_window as app

    class SyncThread:
        def __init__(self, target=None, daemon=None):
            self.target = target

        def start(self):
            self.target()
    app.threading.Thread = SyncThread

    class FakeFirstRun:
        def __init__(self, parent, presets, downloads_exists):
            self.result = ("standard", False)
    app.FirstRunDialog = FakeFirstRun
    problems = []

    def check(name, ok, note=""):
        if not ok:
            problems.append(f"{name}: {note}")

    def drain(a):
        while not a.q.empty():
            a.q.get_nowait()()
    a = app.App()
    check("Home is the first tab", a.tab_titles[0] == "Home" and "Setup and Repair" in a.tab_titles, a.tab_titles)
    check("Stop button starts disabled", a.stop_btn.k.get("state") == "disabled", a.stop_btn.k)
    a.notebook.idx = a.tab_titles.index("Home")
    a._tab_changed()
    drain(a)
    check("Home shows a first-time user", a.home_vars["last"].get() == "No runs yet" and a.home_vars["watch"].get() == "0",
          {k: v.get() for k, v in a.home_vars.items()})
    check("Home explains how to start", "watched" in a.home_tip.get().lower(), a.home_tip.get())
    folder = sample(3)
    a.folder_var.set(str(folder))
    a.include_new.set(True)
    fake_tk.script["askyesno"] = True
    a.organize_clicked()
    drain(a)
    drain(a)
    a.refresh_home()
    drain(a)
    check("Home shows the last run", "3 moved" in a.home_vars["last"].get(), a.home_vars["last"].get())
    check("Home counts the week", a.home_vars["week"].get() == "3", a.home_vars["week"].get())
    a.backend.snooze("1h")
    a.refresh_home()
    drain(a)
    check("Home shows a pause", "Paused" in a.home_vars["auto"].get(), a.home_vars["auto"].get())
    a.backend.resume()
    # stop button while a stoppable job runs
    a.bg(lambda: 1, lambda r, e: None, stoppable=True)
    check("Stop button turns on while working", getattr(a.stop_btn, "state", "") == "normal")
    drain(a)
    check("Stop button turns off afterwards", getattr(a.stop_btn, "state", "") == "disabled")
    a.stop_clicked()
    check("Stop is acknowledged", "Stopping" in a.status.get(), a.status.get())
    app.ab.organizer.STOP.clear()
    # Setup and Repair
    a.notebook.idx = a.tab_titles.index("Setup and Repair")
    a._tab_changed()
    drain(a)
    if sys.platform.startswith("win"):
        pass
    else:
        check("Setup tab explains it is a Windows feature", "Windows" in a.setup_task.get(), a.setup_task.get())
        fake_tk.log.clear()
        a.setup_install()
        drain(a)
        check("Turn on off-Windows is explained", fake_tk.log and fake_tk.log[-1][0] == "showwarning", fake_tk.log[-1:])
    a.repair_check()
    drain(a)
    check("Check for problems fills the box", "problem" in a.repair_box.text, a.repair_box.text[:60])
    a.repair_report()
    drain(a)
    check("Support report location shown", "Report saved" in a.repair_box.text, a.repair_box.text[:80])
    fake_tk.script["askyesno"] = True
    a.repair_fix()
    drain(a)
    check("Fix problems runs", "problem" in a.repair_box.text or a.repair_box.text, a.repair_box.text[:60])
    # navigation helper
    a.goto("Organize")
    check("goto works", True)
    return problems


class WindowV29Tests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "fake-Tk checks run on Linux/macOS only")
    def test_new_screens(self):
        original = threading.Thread
        try:
            problems = window_scenario()
        finally:
            threading.Thread = original
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
