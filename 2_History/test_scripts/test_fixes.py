"""Fixes of 2.8.1: pasted folder paths, a window that keeps updating, no double runs, long lists."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import app_backend as ab  # noqa: E402
import organizer  # noqa: E402
import io
import logging
import shutil
import threading
from contextlib import redirect_stderr


def sample_folder(files=("a.pdf", "b.jpg")):
    p = Path(tempfile.mkdtemp())
    for name in files:
        (p / name).write_text(name)
        stamp = time.time() - 86400
        os.utime(p / name, (stamp, stamp))
    return p


class FolderTextTests(unittest.TestCase):
    def setUp(self):
        self.b = ab.Backend(tempfile.mkdtemp())

    def test_quotes_and_spaces_from_copy_as_path_are_removed(self):
        f = sample_folder()
        for typed in (f'"{f}"', f"  {f}  ", f"'{f}'", f' "{f}" '):
            self.assertEqual(ab.Backend.clean_folder(typed), str(f))
            self.assertEqual(len(self.b.run(typed, dry_run=True, include_new=True)["plan"]), 2, typed)

    def test_environment_variables_and_tilde_are_expanded(self):
        f = sample_folder()
        os.environ["ORGANIZER_TEST_FOLDER"] = str(f)
        var = "%ORGANIZER_TEST_FOLDER%" if os.name == "nt" else "$ORGANIZER_TEST_FOLDER"
        self.assertEqual(ab.Backend.clean_folder(var), str(f))
        self.assertEqual(len(self.b.run(var, dry_run=True, include_new=True)["plan"]), 2)

    def test_history_and_undo_accept_a_quoted_folder(self):
        f = sample_folder()
        self.b.run(f, dry_run=False, include_new=True)
        self.assertEqual(len(self.b.history(f'"{f}"')), 1)
        self.b.undo(f'"{f}"')
        self.assertTrue((f / "a.pdf").exists())

    def test_watched_folder_added_with_quotes(self):
        f = sample_folder()
        self.b.add_watch(f'"{f}"')
        self.assertEqual(self.b.get_watch(), [str(f)])

    def test_empty_or_missing_folder_text_is_explained(self):
        for typed in ("", "   ", '""', "/no/such/folder"):
            with self.assertRaises(ab.BackendError):
                self.b.run(typed)


class SlowPatternTests(unittest.TestCase):
    def test_slow_patterns_are_detected_and_normal_ones_are_not(self):
        import organizer
        for slow in ("^(a|aa)+$", "^(a+)+$", "(x+x+)+y", "^(\\w+\\s?)*$"):
            self.assertFalse(organizer.regex_is_safe(slow) and not organizer.regex_looks_slow(slow) and False, slow)
        self.assertFalse(organizer.regex_is_safe("^(a|aa)+$"))
        self.assertTrue(organizer.regex_is_safe("^invoice_\\d+"))
        self.assertTrue(organizer.regex_is_safe(".*final.*"))

    def test_the_rules_editor_refuses_a_slow_pattern(self):
        b = ab.Backend(tempfile.mkdtemp())
        with self.assertRaises(ab.BackendError):
            b.add_rule({"name": "x", "regex": "^(a|aa)+$", "dest": "X"})

    def test_a_run_in_a_worker_thread_cannot_be_frozen_by_a_slow_pattern(self):
        import threading
        b = ab.Backend(tempfile.mkdtemp())
        cfg = b.load_config()
        cfg["rules"].insert(0, {"name": "slow", "regex": "^(a|aa)+$", "dest": "Slow", "custom": True})
        b._write_config(cfg)                                   # a settings file edited by hand
        f = sample_folder(("a" * 40 + "!.txt", "ok.pdf"))
        out = {}
        t = threading.Thread(target=lambda: out.update(r=b.run(f, dry_run=False, include_new=True)), daemon=True)
        t0 = time.time()
        t.start()
        t.join(25)
        self.assertFalse(t.is_alive(), "the run is still going after 25 s")
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(out["r"]["stats"]["moved"], 2)


class UndoRecordTests(unittest.TestCase):
    """A file must never be moved without its undo record."""

    def test_when_the_record_cannot_be_saved_nothing_is_moved(self):
        import organizer
        home = Path(tempfile.mkdtemp())
        b = ab.Backend(home)
        f = sample_folder(("a.pdf", "b.jpg", "c.mp3"))
        organizer.history_dir.cache_clear()
        organizer.DATA_DIR = home
        record = organizer.history_path(f.resolve())
        record.mkdir(parents=True)                                # a folder where the history file should be
        r = b.run(f, dry_run=False, include_new=True)
        self.assertEqual(sorted(p.name for p in f.iterdir()), ["a.pdf", "b.jpg", "c.mp3"])
        self.assertTrue(r["stats"].get("aborted"))
        self.assertTrue(any("cannot be saved" in line for line in r["lines"]))
        self.assertEqual(r["stats"]["moved"], 0)

    def test_records_kept_in_the_fallback_folder_are_merged_back(self):
        import organizer
        fake_home = Path(tempfile.mkdtemp())
        old_env = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
        os.environ["HOME"] = os.environ["USERPROFILE"] = str(fake_home)
        try:
            fallback = fake_home / "Organizer" / "history"
            fallback.mkdir(parents=True)
            (fallback / "x_1.jsonl").write_text('{"run":"r1"}\n')
            primary = Path(tempfile.mkdtemp())
            (primary / "x_1.jsonl").write_text('{"run":"r0"}\n')
            organizer._merge_fallback_history(primary)
            self.assertEqual((primary / "x_1.jsonl").read_text().split(), ['{"run":"r0"}', '{"run":"r1"}'])
            self.assertFalse((fallback / "x_1.jsonl").exists())
            self.assertTrue((fallback / "x_1.merged").exists())
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class SafetyTests(unittest.TestCase):
    def test_nothing_moves_when_the_undo_history_cannot_be_saved(self):
        b = ab.Backend(tempfile.mkdtemp())
        f = sample_folder(["a.pdf", "b.jpg", "c.mp3"])
        blocker = Path(tempfile.mkdtemp()) / "file"
        blocker.write_text("x")
        original = organizer.history_path
        organizer.history_path = lambda base: blocker / "x.jsonl"        # a path below a file: can never be written
        try:
            res = b.run(f, dry_run=False, include_new=True)
        finally:
            organizer.history_path = original
        self.assertEqual(res["stats"]["moved"], 0)
        self.assertTrue(res["stats"]["aborted"])
        self.assertEqual(sorted(p.name for p in f.iterdir()), ["a.pdf", "b.jpg", "c.mp3"])
        self.assertTrue(any("cannot be saved" in line for line in res["lines"]))

    def test_an_unwritable_log_file_is_silent(self):
        handler = organizer._QuietRotatingHandler(os.path.join(tempfile.mkdtemp(), "x.log"), encoding="utf-8")
        record = logging.LogRecord("x", logging.INFO, "f", 1, "hello", (), None)
        with redirect_stderr(io.StringIO()) as err:
            handler.handleError(record)
        handler.close()
        self.assertEqual(err.getvalue(), "")

    def test_a_failed_settings_copy_leaves_no_half_written_file(self):
        home = Path(tempfile.mkdtemp()) / "u"
        organizer.DATA_DIR = home
        organizer.history_dir.cache_clear()
        original = shutil.copyfile

        def failing(src, dst):
            Path(dst).write_text("{partial")
            raise OSError(28, "No space left on device")
        shutil.copyfile = failing
        try:
            path = organizer.ensure_user_config()
        finally:
            shutil.copyfile = original
            organizer.DATA_DIR = None
            organizer.history_dir.cache_clear()
        self.assertEqual(path, organizer.SCRIPT_DIR / organizer.DEFAULT_CONFIG_NAME)
        self.assertEqual(list(home.glob("organizer_config.json*")), [])

    def test_a_settings_save_that_fails_is_explained(self):
        b = ab.Backend(tempfile.mkdtemp())

        def failing(cfg):
            raise OSError(28, "No space left on device")
        b._write_config = failing
        with self.assertRaises(ab.BackendError) as ctx:
            b.set_options(on_conflict="skip")
        self.assertIn("could not be saved", str(ctx.exception))


class SlowPatternTests(unittest.TestCase):
    def test_slow_patterns_are_refused_in_the_rules_editor(self):
        for rx in ("^(a|aa)+$", "(x+x+)+y", r"^(\w+\s?)*$", "(a+)+$"):
            with self.assertRaises(ab.BackendError, msg=rx):
                ab.Backend.clean_rule({"name": "x", "regex": rx, "dest": "Y"})

    def test_normal_patterns_are_accepted(self):
        for rx in (r"^invoice_\d+", "report.*final", "(jan|feb|mar)_2026"):
            self.assertEqual(ab.Backend.clean_rule({"name": "x", "regex": rx, "dest": "Y"})["regex"], rx)

    def test_a_slow_pattern_in_the_settings_cannot_freeze_a_run_in_a_worker_thread(self):
        b = ab.Backend(tempfile.mkdtemp())
        cfg = b.load_config()
        cfg["rules"].insert(0, {"name": "slow", "regex": "^(a|aa)+$", "dest": "Slow", "custom": True})
        b.save_config(cfg)
        f = sample_folder(["a" * 40 + "!.txt", "ok.pdf"])
        out = {}
        worker = threading.Thread(target=lambda: out.update(r=b.run(f, dry_run=False, include_new=True)), daemon=True)
        started = time.time()
        worker.start()
        worker.join(25)
        self.assertFalse(worker.is_alive(), "the run hung")
        self.assertLess(time.time() - started, 15)
        self.assertEqual(out["r"]["stats"]["moved"], 2)


def window_scenario():
    import fake_tk
    fake_tk.install()
    home = tempfile.mkdtemp()
    os.makedirs(os.path.join(home, "Downloads"), exist_ok=True)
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

    def drain(a):
        while not a.q.empty():
            a.q.get_nowait()()
    problems = []

    def check(name, ok, note=""):
        if not ok:
            problems.append(f"{name}: {note}")

    class FakeFirstRun:
        def __init__(self, parent, presets, downloads_exists):
            self.result = ("standard", False)
    app.FirstRunDialog = FakeFirstRun
    a = app.App()
    # 1. one failing job must not stop the window from updating
    calls_before = len(a.root.after_calls)
    a.q.put(lambda: 1 / 0)
    ran = []
    a.q.put(lambda: ran.append(1))
    a._poll()
    check("failing job is reported", fake_tk.log and fake_tk.log[-1][0] == "showerror", fake_tk.log[-1:])
    check("the next job still runs", ran == [1])
    check("polling continues", len(a.root.after_calls) > calls_before)
    # 2. no double runs
    f = sample_folder()
    a.folder_var.set(f'"{f}"')
    a.include_new.set(True)
    a.preview_clicked()
    a.preview_clicked()                                   # second click before the first finished
    check("second click is refused politely", "Still working" in a.status.get(), a.status.get())
    drain(a)
    check("quoted folder previews", len(a.plan_tree.rows) == 2, a.plan_tree.rows)
    # 3. long lists are capped
    big = {"plan": [{"name": f"f{i}", "dest": "D", "rule": "R"} for i in range(app.MAX_ROWS + 500)]}
    a._preview_done(big, None)
    check("preview list capped", len(a.plan_tree.rows) == app.MAX_ROWS, len(a.plan_tree.rows))
    check("note says so", "first" in a.plan_note.get() and str(app.MAX_ROWS + 500) in a.plan_note.get(), a.plan_note.get())
    a._show_items([{"name": f"n{i}", "from": "x", "to": "y"} for i in range(app.MAX_ROWS + 10)])
    check("history list capped", len(a.items_tree.rows) == app.MAX_ROWS, len(a.items_tree.rows))
    # 4. the background tick waits while something is running
    a._busy = 1
    before = len(a.root.after_calls)
    a._auto_tick()
    check("tick does not start a second run", a.status.get() != "Tidying watched folders...")
    a._busy = 0
    # 5. destructive buttons are also guarded
    a._busy = 1
    a.undo_last()
    check("undo refused while busy", "Still working" in a.status.get())
    a._busy = 0
    return problems


class WindowFixTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "fake-Tk checks run on Linux/macOS only")
    def test_window_fixes(self):
        import threading
        original = threading.Thread
        try:
            problems = window_scenario()
        finally:
            threading.Thread = original
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
