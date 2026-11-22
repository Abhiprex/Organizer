"""2.8.1 hardening: never organize Organizer's own folder, wrong settings become messages, damaged history and
data files never crash, slow patterns cannot freeze the app, only one copy of the app starts."""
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

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
sys.path.insert(0, str(SRC))
import app_backend as ab  # noqa: E402

WORK = None


def setUpModule():
    global WORK
    WORK = Path(tempfile.mkdtemp(prefix="organizer-hard-"))


def tearDownModule():
    shutil.rmtree(WORK, ignore_errors=True)


def program():
    dest = WORK / f"prog{time.time_ns()}"
    shutil.copytree(SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "history"))
    return dest


def sample(files=("a.pdf", "b.jpg")):
    folder = WORK / f"f{time.time_ns()}"
    folder.mkdir()
    for name in files:
        (folder / name).write_bytes(name.encode())
        stamp = time.time() - 86400
        os.utime(folder / name, (stamp, stamp))
    return folder


def cli(prog, home, *args, timeout=60):
    env = {**os.environ, "ORGANIZER_HOME": str(home)}
    env.pop("ORGANIZER_PORTABLE", None)
    done = subprocess.run([sys.executable, "organizer.py", *args], cwd=prog, env=env, capture_output=True,
                          timeout=timeout, stdin=subprocess.DEVNULL)
    return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")


def listing(folder):
    return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in Path(folder).rglob("*") if p.is_file())


class OwnFolderTests(unittest.TestCase):
    def test_a_full_install_folder_is_never_organized_even_with_force(self):
        prog = program()
        before = listing(prog)
        for extra in ([], ["--force"]):
            rc, out = cli(prog, WORK / "h1", "-s", str(prog), "-y", "--min-age", "0", *extra)
            self.assertNotEqual(rc, 0)
            self.assertIn("Refusing", out)
        self.assertEqual(listing(prog), before)

    def test_plain_run_inside_the_program_folder_is_refused_too(self):
        prog = program()
        before = listing(prog)
        rc, out = cli(prog, WORK / "h2", "-y", "--min-age", "0")
        self.assertIn("Refusing", out)
        self.assertEqual(listing(prog), before)

    def test_an_empty_folder_name_is_an_error_not_the_current_folder(self):
        prog = program()
        before = listing(prog)
        rc, out = cli(prog, WORK / "h3", "-s", "", "-y", "--min-age", "0")
        self.assertNotEqual(rc, 0)
        self.assertEqual(listing(prog), before)

    def test_the_data_folder_is_never_organized(self):
        prog, home = program(), WORK / "h4"
        cli(prog, home, "--doctor")
        rc, out = cli(prog, home, "-s", str(home), "-y", "--min-age", "0")
        self.assertIn("Refusing", out)

    def test_a_lone_script_copied_into_a_messy_folder_still_tidies_it(self):
        messy = sample(("a.pdf", "b.jpg"))
        shutil.copy(SRC / "organizer.py", messy / "organizer.py")
        shutil.copy(SRC / "organizer_config.json", messy / "organizer_config.json")
        env = {**os.environ, "ORGANIZER_HOME": str(WORK / "h5")}
        done = subprocess.run([sys.executable, "organizer.py", "-y", "--min-age", "0"], cwd=messy, env=env,
                              capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Documents/PDF/a.pdf", listing(messy))
        self.assertTrue((messy / "organizer.py").exists())

    def test_the_app_refuses_the_program_folder_too(self):
        b = ab.Backend(WORK / "h6")
        with self.assertRaises(ab.BackendError):
            b.run(SRC, dry_run=True)


class WrongSettingsTests(unittest.TestCase):
    CASES = [("rules", None), ("rules", "x"), ("recursive", "yes"), 
             ("on_conflict", ["rename"]), ("on_conflict", {"a": 1}), ("ignore_patterns", "*.log"), ("ignore_patterns", [1, 2]),
             ("subfolders", "year"), ("topics", []), ("topics", {"A": "text"}), ("watch", "C:/x"), ("folders", 5),
             ("cleanup", [1]), ("duplicates_folder", 5), ("other_folder", ["x"]), ("topic_default", 5),
             ("unknown_extensions", "yes")]

    def test_each_wrong_setting_gives_a_message_and_moves_nothing(self):
        prog = program()
        shipped = json.loads((prog / "organizer_config.json").read_text(encoding="utf-8-sig"))
        for key, value in self.CASES:
            cfg = dict(shipped)
            cfg[key] = value
            path = WORK / f"bad{time.time_ns()}.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            f = sample()
            rc, out = cli(prog, WORK / "h7", "-s", str(f), "-y", "--min-age", "0", "-c", str(path))
            self.assertNotIn("Traceback", out, f"{key}={value!r}: {out[-200:]}")
            self.assertEqual(listing(f), ["a.pdf", "b.jpg"], f"{key}={value!r} moved files")

    def test_wrong_rule_values_give_a_message(self):
        prog = program()
        shipped = json.loads((prog / "organizer_config.json").read_text(encoding="utf-8-sig"))
        for rule in ({"name": "x", "dest": 5, "extensions": [".pdf"]}, {"name": "x", "dest": "D", "extensions": "pdf"},
                     {"name": "x", "dest": "D", "regex": 5}, {"name": "x", "dest": "D", "min_size_mb": "big"},
                     {"name": "x", "dest": "D", "subfolders": "year"}, {"name": "x", "dest": "D", "enabled": "no"},
                     {"name": "x", "dest": "D", "sub_rules": 5}, {"name": 5, "dest": "D"}):
            cfg = dict(shipped)
            cfg["rules"] = [rule] + shipped["rules"]
            path = WORK / f"badrule{time.time_ns()}.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            rc, out = cli(prog, WORK / "h8", "-s", str(sample()), "-y", "--min-age", "0", "-c", str(path))
            self.assertNotIn("Traceback", out, f"{rule}: {out[-200:]}")

    def test_the_app_explains_damaged_settings_and_the_reset_works(self):
        b = ab.Backend(WORK / "h9")
        cfg = b.load_config()
        cfg["min_age_seconds"] = "ten"
        b.config_path.write_text(json.dumps(cfg), encoding="utf-8")
        with self.assertRaises(ab.BackendError) as caught:
            b.load_config()
        self.assertEqual(caught.exception.kind, "damaged")
        self.assertIn("Reset to Standard", str(caught.exception))
        b.apply_preset("office")                                    # starting fresh must work even when damaged
        self.assertEqual(b.current_preset()[0], "Office / Work")


class DamagedDataTests(unittest.TestCase):
    def test_damaged_history_and_data_files_never_crash(self):
        prog, home = program(), WORK / "h10"
        f = sample(("a.pdf", "b.jpg", "c.mp3"))
        cli(prog, home, "-s", str(f), "-y", "--min-age", "0")
        history = home / "history"
        targets = [p for p in history.iterdir() if p.suffix == ".jsonl"] + [home / "organizer_config.json"]
        junk = [b"\xff\xfe\x00\xd8garbage", b'{"run":1}\n{"src":null}', b"[[[\n", b"x" * 300000, b"null", b""]
        for target in targets:
            original = target.read_bytes()
            for data in junk:
                target.write_bytes(data)
                (history / "paused.json").write_bytes(data)
                for args in (["-s", str(f), "--history"], ["-s", str(f), "-y", "--undo"], ["--doctor"], ["--status"],
                             ["--snooze", "1h"], ["--resume"]):
                    rc, out = cli(prog, home, *args)
                    self.assertNotIn("Traceback", out, f"{target.name} {data[:12]!r} {args}: {out[-200:]}")
            target.write_bytes(original)
            (history / "paused.json").unlink(missing_ok=True)


class SlowPatternTests(unittest.TestCase):
    def test_slow_pattern_in_a_worker_thread_cannot_freeze_the_app(self):
        b = ab.Backend(WORK / "h11")
        cfg = b.load_config()
        cfg["rules"].insert(0, {"name": "slow", "regex": "^(a|aa)+$", "dest": "Slow", "custom": True})
        b.save_config(cfg)
        f = sample(("a" * 40 + "!.txt", "ok.pdf"))
        result = {}
        thread = threading.Thread(target=lambda: result.update(r=b.run(f, dry_run=False, include_new=True)), daemon=True)
        started = time.time()
        thread.start()
        thread.join(20)
        self.assertFalse(thread.is_alive(), "the run did not finish")
        self.assertLess(time.time() - started, 15)
        self.assertIn("Documents/PDF/ok.pdf", listing(f))

    def test_the_rules_editor_refuses_slow_patterns(self):
        b = ab.Backend(WORK / "h12")
        for rx in ("(a|aa)+$", "^(\\w+\\s?)*$", "(x+x+)+y"):
            with self.assertRaises(ab.BackendError):
                b.add_rule({"name": "x", "regex": rx, "dest": "X"})

    def test_a_normal_pattern_is_accepted(self):
        b = ab.Backend(WORK / "h13")
        b.add_rule({"name": "inv", "regex": "^invoice_\\d+", "dest": "Money"})
        self.assertEqual(b.rule_rows()[0]["name"], "inv")


class OneCopyTests(unittest.TestCase):
    def test_eight_copies_started_at_once_only_one_wins(self):
        env = {**os.environ, "ORGANIZER_HOME": str(WORK / "h14"), "ORGANIZER_APP_NO_GUI": "1",
               "ORGANIZER_APP_NO_GUI_HOLD": "2", "ORGANIZER_APP_NO_DIALOG": "1"}
        procs = [subprocess.Popen([sys.executable, str(SRC / "organizer_app.py")], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) for _ in range(8)]
        outs = [p.communicate(timeout=60) for p in procs]
        started = sum(1 for o in outs if o[0].strip() == b"ready")
        self.assertEqual(started, 1)


if __name__ == "__main__":
    unittest.main()
