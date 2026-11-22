"""Safety tests added in 2.8.1: own folder, empty folder name, wrong settings values, damaged history files,
slow patterns in any thread, one copy of the app, damaged settings in the app."""
import json
import os
import shutil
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

WORK = None
PROG = None


def setUpModule():
    global WORK, PROG
    WORK = Path(tempfile.mkdtemp(prefix="organizer-safety-"))
    PROG = WORK / "prog"
    shutil.copytree(SRC, PROG, ignore=shutil.ignore_patterns("__pycache__", "history"))


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


def make(name, files):
    folder = WORK / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for rel in files:
        (folder / rel).write_text(rel, encoding="utf-8")
        stamp = time.time() - 86400
        os.utime(folder / rel, (stamp, stamp))
    return folder


def run(*args, home=None, cwd=None, timeout=60):
    env = {**os.environ, "ORGANIZER_HOME": str(home or WORK / "home")}
    done = subprocess.run([sys.executable, "organizer.py", *args], cwd=cwd or PROG, env=env, capture_output=True,
                          timeout=timeout, stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def names(folder):
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in Path(folder).rglob("*") if p.is_file())


class OwnFolderTests(unittest.TestCase):
    def test_the_program_folder_is_never_organized(self):
        before = names(PROG)
        for extra in ([], ["--force"]):
            rc, out = run("-s", ".", "-y", "--min-age", "0", *extra)
            self.assertNotEqual(rc, 0)
            self.assertIn("Refusing to organize", out)
        self.assertEqual(names(PROG), before)

    def test_a_folder_inside_the_program_folder_is_refused_too(self):
        rc, out = run("-s", "presets", "-y", "--min-age", "0")
        self.assertNotEqual(rc, 0)
        self.assertIn("Refusing", out)

    def test_an_empty_folder_name_is_not_the_current_folder(self):
        for empty in ("", "   "):
            rc, out = run("-s", empty, "-y", "--min-age", "0")
            self.assertNotEqual(rc, 0)
            self.assertIn("empty", out)
        self.assertNotIn("Code", [p.name for p in PROG.iterdir()])

    def test_a_lone_script_copied_into_a_messy_folder_still_tidies_it(self):
        lone = make("lone", ["a.pdf", "b.jpg"])
        shutil.copy(SRC / "organizer.py", lone)
        rc, out = run("-y", "--min-age", "0", cwd=lone)
        done = [p for p in names(lone) if p.startswith(("Documents", "Images"))]
        self.assertEqual(len(done), 2, out)
        self.assertTrue((lone / "organizer.py").exists())

    def test_the_app_refuses_the_program_folder_too(self):
        b = ab.Backend(WORK / "appdata")
        with self.assertRaises(ab.BackendError):
            b.run(SRC, dry_run=True)


BAD_SETTINGS = [
    ("rules is none", lambda c: c.update(rules=None)), ("rules is text", lambda c: c.update(rules="x")),
    ("extensions is a number", lambda c: c["rules"][0].update(extensions=5)),
    ("dest is a number", lambda c: c["rules"][0].update(dest=7)), ("regex is a number", lambda c: c["rules"][0].update(regex=5)),
    ("size is text", lambda c: c["rules"][0].update(min_size_mb="x")),
    ("subfolders is text", lambda c: c["rules"][0].update(subfolders="year")),
    ("on_conflict is a list", lambda c: c.update(on_conflict=["a"])), ("topic_default is a list", lambda c: c.update(topic_default=[1])),
    ("folders.dest is a number", lambda c: c["folders"].update(dest=5)),
    ("a topic is text", lambda c: c.update(topics={"a": "b"})), ("recursive is text", lambda c: c.update(recursive="yes")),
    ("whole file is a list", None),
]


class SettingsTests(unittest.TestCase):
    def test_wrong_settings_give_a_message_not_a_crash_and_move_nothing(self):
        shipped = json.loads((PROG / "organizer_config.json").read_text(encoding="utf-8-sig"))
        for label, change in BAD_SETTINGS:
            cfg = json.loads(json.dumps(shipped))
            if change:
                change(cfg)
            path = WORK / "bad.json"
            path.write_text(json.dumps(cfg if change else []), encoding="utf-8")
            folder = make("settings", ["a.pdf"])
            rc, out = run("-s", str(folder), "-y", "--min-age", "0", "-c", str(path))
            self.assertNotIn("Traceback", out, label)
            self.assertNotEqual(rc, 0, label)
            self.assertRegex(out, "must|problem|needs", label)
            self.assertEqual(names(folder), ["a.pdf"], label)

    def test_a_wrong_minimum_age_is_explained(self):
        shipped = json.loads((PROG / "organizer_config.json").read_text(encoding="utf-8-sig"))
        for value in ("ten", [1], None, {"a": 1}):
            cfg = dict(shipped, min_age_seconds=value)
            path = WORK / "age.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            folder = make("age", ["a.pdf"])
            rc, out = run("-s", str(folder), "-y", "-c", str(path))          # no --min-age: the setting is really used
            self.assertNotIn("Traceback", out, repr(value))
            if value is not None:
                self.assertNotEqual(rc, 0, repr(value))
                self.assertEqual(names(folder), ["a.pdf"], repr(value))

    def test_the_app_explains_damaged_settings_and_the_reset_button_works(self):
        b = ab.Backend(WORK / "damaged")
        cfg = b.load_config()
        cfg["rules"][0]["dest"] = 7
        b.config_path.write_text(json.dumps(cfg), encoding="utf-8")
        with self.assertRaises(ab.BackendError) as caught:
            b.rule_rows()
        self.assertEqual(caught.exception.kind, "damaged")
        self.assertIn("Reset to Standard", str(caught.exception))
        b.apply_preset("office")                              # starting fresh must work even while damaged
        self.assertEqual(b.current_preset()[0], "Office / Work")
        self.assertTrue(list((b.data_dir / "history" / "backups").glob("*.json")))


class HistoryFileTests(unittest.TestCase):
    def test_damaged_history_files_never_crash_and_good_lines_still_undo(self):
        home = WORK / "histhome"
        folder = make("hist", [f"f{i}.pdf" for i in range(6)])
        run("-s", str(folder), "-y", "--min-age", "0", home=home)
        history = next(p for p in (home / "history").glob("hist_*.jsonl"))
        good = history.read_bytes()
        history.write_bytes(b"\xff\xfe\x00junk\n" + b'{"run":"x"}\n[]\nnull\n{"run":"r","src":1,"dst":2}\n' + good)
        (home / "history" / "runs.jsonl").write_bytes(b"\xff\xfe\n[]\n5\n{garbage")
        (home / "history" / "paused.json").write_bytes(b"\xff\xfe junk")
        for args in (["--history"], ["--doctor"], ["--status"], ["--resume"]):
            rc, out = run("-s", str(folder), *args, home=home)
            self.assertNotIn("Traceback", out, args)
        rc, out = run("-s", str(folder), "-y", "--undo", home=home)
        self.assertNotIn("Traceback", out)
        self.assertEqual(names(folder), [f"f{i}.pdf" for i in range(6)])
        self.assertIn("damaged", out)


class SlowPatternTests(unittest.TestCase):
    def _folder(self):
        return make("slow", ["a" * 40 + "!.txt", "ok.pdf"])

    def _config(self):
        cfg = json.loads((PROG / "organizer_config.json").read_text(encoding="utf-8-sig"))
        cfg["rules"].insert(0, {"name": "slow", "regex": "^(a|aa)+$", "dest": "Slow", "custom": True})
        path = WORK / "slow.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        return path

    def test_a_slow_pattern_cannot_freeze_the_command_line(self):
        folder = self._folder()
        started = time.time()
        rc, out = run("-s", str(folder), "-y", "--min-age", "0", "-c", str(self._config()), timeout=30)
        self.assertLess(time.time() - started, 20)
        self.assertIn("Documents/PDF/ok.pdf", names(folder))

    def test_a_slow_pattern_cannot_freeze_the_app_worker_thread(self):
        b = ab.Backend(WORK / "slowapp")
        cfg = b.load_config()
        cfg["rules"].insert(0, {"name": "slow", "regex": "^(a|aa)+$", "dest": "Slow", "custom": True})
        b.config_path.write_text(json.dumps(cfg), encoding="utf-8")
        folder = self._folder()
        result = {}
        thread = threading.Thread(target=lambda: result.update(r=b.run(folder, dry_run=False, include_new=True)), daemon=True)
        started = time.time()
        thread.start()
        thread.join(15)
        self.assertFalse(thread.is_alive(), "the run hung")
        self.assertLess(time.time() - started, 15)

    def test_the_rules_editor_refuses_a_slow_pattern(self):
        b = ab.Backend(WORK / "slowedit")
        for pattern in ("^(a|aa)+$", "(a+)+$", "(x+x+)+y"):
            with self.assertRaises(ab.BackendError):
                b.add_rule({"name": "s", "regex": pattern, "dest": "S"})
        b.add_rule({"name": "ok", "regex": r"^invoice_\d+", "dest": "Inv"})


class OneCopyTests(unittest.TestCase):
    def test_eight_copies_started_at_the_same_moment_give_exactly_one(self):
        home = WORK / "onecopy"
        env = {**os.environ, "ORGANIZER_HOME": str(home), "ORGANIZER_APP_NO_GUI": "1", "ORGANIZER_APP_NO_GUI_HOLD": "2",
               "ORGANIZER_APP_NO_DIALOG": "1"}
        procs = [subprocess.Popen([sys.executable, str(SRC / "organizer_app.py")], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for _ in range(8)]
        outs = [p.communicate(timeout=40) for p in procs]
        started = sum(1 for o in outs if o[0].strip() == b"ready")
        self.assertEqual(started, 1)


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
    backend = ab.Backend(os.environ["ORGANIZER_HOME"])
    cfg = backend.load_config()
    cfg["rules"][0]["dest"] = 7
    backend.config_path.write_text(json.dumps(cfg), encoding="utf-8")
    fake_tk.script["askyesno"] = True
    fake_tk.log.clear()
    a = app.App()
    a.check_settings_on_start()
    problems = []
    if not any(k == "askyesno" and "problem" in str(m) for k, m in fake_tk.log):
        problems.append("the window did not offer a fresh start")
    try:
        backend.load_config()
    except ab.BackendError as exc:
        problems.append("settings still damaged after the reset: " + str(exc)[:80])
    return problems


class WindowSettingsTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "fake-Tk checks run on Linux/macOS only")
    def test_the_window_offers_a_fresh_start_for_damaged_settings(self):
        import threading
        original = threading.Thread
        try:
            problems = window_scenario()
        finally:
            threading.Thread = original
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
