"""Version 3.0: Scan (what WOULD be organized), scrolling tabs, watched-folder lists on every tab, honest weekly count."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = Path(HERE).parents[1] / "1_Project"
sys.path.insert(0, HERE)
sys.path.insert(0, str(SRC))
import app_backend as ab  # noqa: E402
import organizer  # noqa: E402


def folder_with(files, age_days=1):
    p = Path(tempfile.mkdtemp())
    for rel, size in files.items():
        fp = p / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_bytes(b"x" * size)
        stamp = time.time() - age_days * 86400
        os.utime(fp, (stamp, stamp))
    return p


def tree_of(p):
    return sorted(str(x.relative_to(p)).replace("\\", "/") for x in p.rglob("*") if x.is_file())


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.b = ab.Backend(tempfile.mkdtemp())

    def mixed(self):
        f = folder_with({"a.pdf": 100, "b.jpg": 200, "c.mp3": 300, "Makefile": 10, ".hidden.txt": 5,
                         "dl.pdf.part": 5, "~$x.docx": 5})
        (f / "new.pdf").write_bytes(b"n")                                     # too new
        return f

    def test_scan_groups_sizes_and_reasons(self):
        r = self.b.scan(self.mixed())
        self.assertEqual((r["will_move"], r["will_stay"]), (4, 4))
        self.assertEqual(r["bytes"], 610)
        self.assertEqual({g["name"]: g["count"] for g in r["groups"]}, {"Documents": 1, "Images": 1, "Audio": 1, "Code": 1})
        docs = next(g for g in r["groups"] if g["name"] == "Documents")
        self.assertEqual((docs["bytes"], docs["items"][0]["name"], docs["items"][0]["to"]), (100, "a.pdf", "Documents/PDF"))
        reasons = {s["reason"]: s for s in r["skipped"]}
        self.assertEqual(reasons["hidden"]["names"], [".hidden.txt"])
        self.assertEqual(reasons["partial download"]["names"], ["dl.pdf.part"])
        self.assertEqual(reasons["ignored pattern"]["names"], ["~$x.docx"])
        self.assertEqual(r["too_new"], 1)

    def test_scan_changes_nothing_and_records_nothing(self):
        f = self.mixed()
        before = tree_of(f)
        self.b.scan(f)
        self.b.scan(f, include_new=True)
        self.assertEqual(tree_of(f), before)
        self.assertEqual(self.b.history(f), [])
        self.assertEqual(self.b.recent_runs(), [])

    def test_what_the_scan_promises_is_what_a_real_run_does(self):
        f = self.mixed()
        report = self.b.scan(f, include_new=True)
        promised = sorted(f"{i['to']}/{i['name']}" for g in report["groups"] for i in g["items"])
        self.b.run(f, dry_run=False, include_new=True)
        done = [p for p in tree_of(f) if "/" in p]
        self.assertEqual(sorted(done), promised)
        self.assertEqual(report["will_move"], len(done))

    def test_include_new_moves_the_too_new_file_into_the_plan(self):
        f = self.mixed()
        self.assertEqual(self.b.scan(f)["will_move"] + 1, self.b.scan(f, include_new=True)["will_move"])

    def test_loose_folders_appear_as_folders(self):
        f = folder_with({"trip/a.jpg": 10, "trip/b.jpg": 10, "trip/c.jpg": 10}, age_days=3)
        os.utime(f / "trip", (time.time() - 3 * 86400,) * 2)
        r = self.b.scan(f)
        group = next(g for g in r["groups"] if g["name"] == "Folders")
        self.assertEqual(group["items"][0]["name"], "trip/")
        self.assertIsNone(group["items"][0]["size"])

    def test_sub_folders_show_where_files_came_from(self):
        f = folder_with({"sub/x.pdf": 10, "y.pdf": 10})
        r = self.b.scan(f, recursive=True)
        sources = sorted(i["from"] for g in r["groups"] for i in g["items"])
        self.assertEqual(sources, [".", "sub"])

    def test_empty_folder(self):
        r = self.b.scan(folder_with({}))
        self.assertEqual((r["will_move"], r["will_stay"], r["groups"], r["skipped"]), (0, 0, [], []))

    def test_unsafe_folders_are_refused_like_a_run(self):
        f = folder_with({"package.json": 2, "a.pdf": 3})
        with self.assertRaises(ab.BackendError):
            self.b.scan(f)
        self.assertEqual(self.b.scan(f, force=True)["will_move"], 2)
        with self.assertRaises(ab.BackendError):
            self.b.scan(SRC, force=True)

    def test_a_big_folder_is_scanned_quickly_and_lists_stay_short(self):
        f = folder_with({f"f{i}.{['pdf', 'jpg', 'txt', 'zip'][i % 4]}": 1 for i in range(4000)})
        for i in range(300):
            (f / f".h{i}").write_text("x")
        started = time.time()
        r = self.b.scan(f)
        self.assertLess(time.time() - started, 30)
        self.assertEqual(r["will_move"], 4000)
        hidden = next(s for s in r["skipped"] if s["reason"] == "hidden")
        self.assertEqual(hidden["count"], 300)
        self.assertLessEqual(len(hidden["names"]), 200)

    def test_real_runs_do_not_carry_the_scan_details(self):
        f = self.mixed()
        stats = self.b.run(f, dry_run=False, include_new=True)["stats"]
        self.assertNotIn("plan", stats)

    def test_plan_lines_have_a_relative_destination(self):
        r = self.b.run(self.mixed(), dry_run=True, include_new=True)
        self.assertTrue(all(not os.path.isabs(p["rel"]) for p in r["plan"]), r["plan"][:2])

    def test_files_moved_this_week_forgets_undone_runs(self):
        f = folder_with({f"f{i}.pdf": 1 for i in range(6)})
        self.b.run(f, dry_run=False, include_new=True)
        self.assertEqual(self.b.home_summary()["moved_week"], 6)
        self.b.undo(f)
        self.assertEqual(self.b.home_summary()["moved_week"], 0)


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
    check("Settings and Setup scroll", isinstance(a.tab_frames["Settings"], app.ScrollFrame)
          and isinstance(a.tab_frames["Setup and Repair"], app.ScrollFrame))
    check("other tabs do not", not isinstance(a.tab_frames["Organize"], app.ScrollFrame))
    f = folder_with({"a.pdf": 100, "b.jpg": 200, ".h": 1, "dl.pdf.part": 1})
    (f / "new.pdf").write_bytes(b"n")
    a.folder_var.set(f'"{f}"')
    a.scan_clicked()
    drain(a)
    text = a.scan_summary.get()
    check("summary counts", "2 would be organized" in text and "3 would stay" in text, text)
    check("summary tip for the newest", "newest" in text, text)
    rows = list(a.scan_tree.rows.values())
    check("overview has groups, files and a Not touched section", len(rows) >= 7, len(rows))
    check("all-files list has relative destinations", all(not os.path.isabs(str(r[1])) for r in a.plan_tree.rows.values()),
          list(a.plan_tree.rows.values()))
    check("note under the table", "2 file(s) would be moved" in a.plan_note.get(), a.plan_note.get())
    check("scan moved nothing", sorted(p.name for p in f.iterdir() if p.is_file()) == [".h", "a.pdf", "b.jpg", "dl.pdf.part", "new.pdf"])
    a.preview_clicked()
    drain(a)
    check("old Preview name still works", "Scanned" in a.scan_summary.get())
    # an empty folder
    empty = folder_with({})
    a.folder_var.set(str(empty))
    a.scan_clicked()
    drain(a)
    check("empty folder says so", "nothing found" in a.scan_summary.get(), a.scan_summary.get())
    # long lists are capped
    report = {"folder": "x", "will_move": app.MAX_ROWS + 50, "will_stay": 0, "bytes": 0, "too_new": 0, "skipped": [], "lines": [],
              "groups": [{"name": "Docs", "count": app.MAX_ROWS + 50, "bytes": 0,
                          "items": [{"name": f"n{i}", "to": "Docs", "rule": "R", "size": 1, "from": "."} for i in range(500)]}],
              "plan": [{"name": f"n{i}", "dest": "d", "rel": "Docs", "rule": "R"} for i in range(app.MAX_ROWS + 50)]}
    a._scan_done(report, None)
    check("all-files list capped", len(a.plan_tree.rows) == app.MAX_ROWS, len(a.plan_tree.rows))
    check("group shows at most 200 files plus a 'more' row", len(a.scan_tree.rows) <= 1 + 200 + 1, len(a.scan_tree.rows))
    # watched-folder drop-downs are current on every tab
    w = folder_with({})
    a.backend.add_watch(w)
    a.notebook.idx = a.tab_titles.index("History")
    a._tab_changed()
    drain(a)
    check("drop-down lists the watched folder", all(str(w) in c.vals for c in a.watch_combos), [c.vals for c in a.watch_combos][:1])
    # a refused folder still offers 'organize anyway'
    risky = folder_with({"package.json": 2, "a.pdf": 3})
    a.folder_var.set(str(risky))
    fake_tk.script["askyesno"] = True
    a.scan_clicked()
    drain(a)
    drain(a)
    check("project folder: scan after 'organize anyway'", "Scanned" in a.scan_summary.get(), a.scan_summary.get())
    return problems


class WindowV30Tests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "fake-Tk checks run on Linux/macOS only")
    def test_scan_screen_and_fixes(self):
        original = threading.Thread
        try:
            problems = window_scenario()
        finally:
            threading.Thread = original
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
