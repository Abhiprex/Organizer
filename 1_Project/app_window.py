"""
Organizer 3.0.1 - app_window.py: the desktop window (started by organizer_app.py / app.bat).

Tabs: Organize (preview, then organize), History (undo / restore), My Rules (sorting rules, topics, ignore list,
watched folders), Dashboard (health, space, duplicates, pause), Settings (ways of organizing, options, sharing).
With  pip install pystray pillow  it also lives in the system tray and can organize in the background.
All the real work is done by app_backend.py / organizer.py; this file only shows things and collects choices.
"""
import os
import queue
import sys
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import app_backend as ab

try:                                       # optional: the tray icon
    import pystray
    from PIL import Image, ImageDraw
    HAVE_TRAY = True
except Exception:                          # not installed: the app simply works as a normal window
    HAVE_TRAY = False

TITLE = "Organizer 3.0.1"
MAX_ROWS = 3000        # lists never show more rows than this (a big folder would make the window crawl)
SUBFOLDER_CHOICES = [("extension", "by file type (PDF, JPG...)"), ("year", "by year"), ("month", "by month"),
                     ("year-month", "by year, then month"), ("first-letter", "by first letter"),
                     ("size", "by size"), ("topic", "by topic words")]


def split_list(text):
    return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]


class RuleDialog(tk.Toplevel):
    """Add or edit one sorting rule."""

    def __init__(self, parent, backend, rule=None):
        super().__init__(parent)
        self.backend, self.result = backend, None
        self.title("Sorting rule")
        self.resizable(False, False)
        self.transient(parent)
        rule = rule or {}
        self.vars = {
            "name": tk.StringVar(value=rule.get("name", "")),
            "extensions": tk.StringVar(value=", ".join(rule.get("extensions", []))),
            "patterns": tk.StringVar(value=", ".join(rule.get("patterns", []))),
            "regex": tk.StringVar(value=rule.get("regex", "")),
            "min_size_mb": tk.StringVar(value=str(rule.get("min_size_mb", ""))),
            "max_size_mb": tk.StringVar(value=str(rule.get("max_size_mb", ""))),
            "dest": tk.StringVar(value=rule.get("dest", "")),
        }
        labels = [("name", "Name of the rule"), ("extensions", "File types  (pdf, docx, jpg ...)"),
                  ("patterns", "Name contains / matches  (invoice*, *final* ...)"),
                  ("regex", "Advanced: pattern (regex)"), ("min_size_mb", "Bigger than (MB)"),
                  ("max_size_mb", "Smaller than (MB)"), ("dest", "Goes to folder  (e.g. Money/Invoices)")]
        form = ttk.Frame(self, padding=12)
        form.grid(sticky="nsew")
        for row, (key, text) in enumerate(labels):
            ttk.Label(form, text=text).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(form, textvariable=self.vars[key], width=42).grid(row=row, column=1, pady=3, padx=6)
        ttk.Label(form, text="Then sort inside it").grid(row=len(labels), column=0, sticky="nw", pady=3)
        box = ttk.Frame(form)
        box.grid(row=len(labels), column=1, sticky="w")
        self.mode_vars = {}
        have = rule.get("subfolders", [])
        for i, (mode, text) in enumerate(SUBFOLDER_CHOICES):
            self.mode_vars[mode] = tk.BooleanVar(value=mode in have)
            ttk.Checkbutton(box, text=text, variable=self.mode_vars[mode]).grid(row=i, column=0, sticky="w")
        self.enabled = tk.BooleanVar(value=rule.get("enabled", True) is not False)
        ttk.Checkbutton(form, text="Rule is on", variable=self.enabled).grid(row=len(labels) + 1, column=1, sticky="w")
        buttons = ttk.Frame(form)
        buttons.grid(row=len(labels) + 2, column=1, sticky="e", pady=8)
        ttk.Button(buttons, text="Cancel", command=self.destroy).grid(row=0, column=0, padx=4)
        ttk.Button(buttons, text="Save", command=self.save).grid(row=0, column=1)
        self.grab_set()

    def save(self):
        rule = {"name": self.vars["name"].get(), "extensions": split_list(self.vars["extensions"].get()),
                "patterns": split_list(self.vars["patterns"].get()), "regex": self.vars["regex"].get(),
                "min_size_mb": self.vars["min_size_mb"].get().strip(), "max_size_mb": self.vars["max_size_mb"].get().strip(),
                "dest": self.vars["dest"].get(),
                "subfolders": [m for m, v in self.mode_vars.items() if v.get()],
                "enabled": bool(self.enabled.get())}
        try:
            self.result = self.backend.clean_rule(rule)
        except ab.BackendError as exc:
            messagebox.showerror(TITLE, str(exc), parent=self)
            return
        self.destroy()


class ScrollFrame(ttk.Frame):
    """A tab that scrolls when the window is too small to show everything (small laptop screens)."""

    def __init__(self, parent):
        super().__init__(parent)
        background = ttk.Style().lookup("TFrame", "background") or "#f0f0f0"
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=background)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, padding=12)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        for widget in (self.canvas, self.body):
            widget.bind("<MouseWheel>", self._wheel)

    def _wheel(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")


class FirstRunDialog(tk.Toplevel):
    """The welcome window: pick a way of organizing (and whether to tidy Downloads)."""

    def __init__(self, parent, presets, downloads_exists):
        super().__init__(parent)
        self.presets, self.result = presets, None
        self.title("Welcome to Organizer")
        self.resizable(False, False)
        self.transient(parent)
        frame = ttk.Frame(self, padding=14)
        frame.grid()
        ttk.Label(frame, text="How do you like your files organized?", font=("Segoe UI", 11, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(frame, text="You can change this any time in Settings.").grid(row=1, column=0, sticky="w", pady=(0, 8))
        self.combo = ttk.Combobox(frame, values=[p["name"] for p in presets], state="readonly", width=38)
        self.combo.set(presets[0]["name"])
        self.combo.grid(row=2, column=0, sticky="w")
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.show())
        self.desc = tk.StringVar()
        ttk.Label(frame, textvariable=self.desc, wraplength=440).grid(row=3, column=0, sticky="w", pady=8)
        self.downloads = tk.BooleanVar(value=downloads_exists)
        if downloads_exists:
            ttk.Checkbutton(frame, text="Keep my Downloads folder tidy", variable=self.downloads).grid(row=4, column=0, sticky="w")
        ttk.Button(frame, text="Start", command=self.finish).grid(row=5, column=0, sticky="e", pady=(10, 0))
        self.protocol("WM_DELETE_WINDOW", self.finish)
        self.show()
        self.grab_set()

    def chosen(self):
        name = self.combo.get()
        return next((p for p in self.presets if p["name"] == name), self.presets[0])

    def show(self):
        self.desc.set(self.chosen()["description"])

    def finish(self):
        self.result = (self.chosen()["key"], bool(self.downloads.get()))
        self.destroy()


class App:
    def __init__(self, start_hidden=False):
        self.backend = ab.Backend()
        self.root = tk.Tk()
        self.root.title(TITLE)
        width = min(1020, max(640, int(self.root.winfo_screenwidth()) - 80))
        height = min(800, max(520, int(self.root.winfo_screenheight()) - 90))
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(min(860, width), min(600, height))
        style = ttk.Style()
        for theme in ("vista", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("TNotebook.Tab", padding=(14, 7))
        style.configure("TButton", padding=(10, 5))
        style.configure("Accent.TButton", padding=(14, 7), font=("Segoe UI", 10, "bold"))
        self.q = queue.Queue()
        self.watch_combos = []
        self.tray = None
        self._auto_job = None
        self._busy = 0
        settings = self.backend.app_settings()
        start = settings.get("last_folder") or str(Path.home() / "Downloads")
        self.folder_var = tk.StringVar(value=start)
        self.status = tk.StringVar(value="Ready.")
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(250, self._poll)
        self.root.after(350, self.check_settings_on_start)
        if self.backend.first_run and not settings.get("first_run_done"):
            self.root.after(400, self.first_run_wizard)
        self._start_tray()
        self._schedule_auto()
        if start_hidden and self.tray:
            self.root.withdraw()

    # ---------------------------------------------------------------- plumbing
    def _poll(self):
        try:
            while True:
                job = self.q.get_nowait()
                try:
                    job()
                except Exception as exc:                 # one failing job must never stop the window from updating
                    self.show_error(exc)
        except queue.Empty:
            pass
        self.root.after(250, self._poll)

    def _blocked(self):
        """True (and a note in the status bar) while a change is still running, so nothing starts twice."""
        if self._busy > 0:
            self.status.set("Still working - please wait a moment.")
            return True
        return False

    def stop_clicked(self):
        self.backend.request_stop()
        self.status.set("Stopping after the current file... (what was moved can still be undone)")

    def _watch_progress(self, total):
        """While a real run is going, show how many files are done."""
        if self._busy <= 0 or not self.backend.progress().get("active"):
            return
        moved = self.backend.progress().get("moved", 0)
        self.status.set(f"Organizing... {moved} of {total}" if total else f"Organizing... {moved} moved")
        self.root.after(300, lambda: self._watch_progress(total))

    def bg(self, work, done, message="Working...", stoppable=False, total=0):
        """Run work() off the screen thread; done(result, error) runs back on the screen thread."""
        self._busy += 1
        self.status.set(message)
        self.progress.start(12)
        if stoppable:
            self.stop_btn.configure(state="normal")
            self.root.after(300, lambda: self._watch_progress(total))

        def runner():
            result = error = None
            try:
                result = work()
            except Exception as exc:                           # shown to the user, never a silent crash
                error = exc
                if not isinstance(exc, ab.BackendError):
                    ab.organizer.log.error("app error: %s", traceback.format_exc())
            self.q.put(lambda: self._finish(done, result, error))
        threading.Thread(target=runner, daemon=True).start()

    def _finish(self, done, result, error):
        self._busy -= 1
        if self._busy <= 0:
            self.progress.stop()
            self.stop_btn.configure(state="disabled")
        try:
            done(result, error)
        except Exception as exc:
            self.show_error(exc)

    def show_error(self, exc):
        if isinstance(exc, ab.BackendError):
            messagebox.showwarning(TITLE, str(exc))
        else:
            messagebox.showerror(TITLE, f"Something unexpected happened:\n{exc}\n\nDetails are in the log "
                                        f"({self.backend.data_dir / 'history' / 'organizer.log'}).")
        self.status.set("Stopped.")

    def folder(self):
        return ab.Backend.clean_folder(self.folder_var.get())

    def remember_folder(self):
        self.backend.set_app_settings(last_folder=self.folder())

    @staticmethod
    def fill(tree, rows, iids=None):
        """Show rows. Tk turns text like 00123456 into the number 123456, so ids and names that must stay
        exact are also kept as the row's id (iids) and read back from there."""
        tree.delete(*tree.get_children())
        for i, values in enumerate(rows):
            if iids is not None:
                tree.insert("", "end", iid=str(iids[i]), values=values)
            else:
                tree.insert("", "end", values=values)

    def folder_bar(self, parent):
        bar = ttk.Frame(parent)
        ttk.Label(bar, text="Folder:").grid(row=0, column=0, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.folder_var, width=60).grid(row=0, column=1, sticky="ew")
        ttk.Button(bar, text="Browse...", command=self.browse).grid(row=0, column=2, padx=6)
        try:
            watched = self.backend.get_watch()
        except ab.BackendError:                           # damaged settings: the window must still open (and offer a reset)
            watched = []
        combo = ttk.Combobox(bar, values=watched, width=26, state="readonly")
        combo.grid(row=0, column=3)
        combo.bind("<<ComboboxSelected>>", lambda e, c=combo: self.folder_var.set(c.get()))
        self.watch_combos.append(combo)
        bar.columnconfigure(1, weight=1)
        return bar

    def browse(self):
        chosen = filedialog.askdirectory(initialdir=self.folder() or str(Path.home()))
        if chosen:
            self.folder_var.set(chosen)
            self.remember_folder()

    # ---------------------------------------------------------------- layout
    def _build(self):
        top = ttk.Frame(self.root)
        top.pack(fill="both", expand=True)
        self.notebook = ttk.Notebook(top)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(8, 0))
        tabs = [("Home", self._tab_home), ("Organize", self._tab_organize), ("History", self._tab_history),
                ("My Rules", self._tab_rules), ("Dashboard", self._tab_dashboard),
                ("Setup and Repair", self._tab_setup), ("Settings", self._tab_settings)]
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", padx=8, pady=6)
        ttk.Label(bottom, textvariable=self.status).pack(side="left")
        self.stop_btn = ttk.Button(bottom, text="Stop", command=self.stop_clicked, state="disabled")
        self.stop_btn.pack(side="right", padx=(6, 0))
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=140)
        self.progress.pack(side="right")
        self.tab_titles, self.tab_frames = [], {}
        for title, builder in tabs:
            if title in ("Setup and Repair", "Settings"):
                holder = ScrollFrame(self.notebook)
                self.notebook.add(holder, text=title)
                frame = holder.body
            else:
                holder = frame = ttk.Frame(self.notebook, padding=12)
                self.notebook.add(frame, text=title)
            self.tab_titles.append(title)
            self.tab_frames[title] = holder
            builder(frame)
        self.notebook.bind("<<NotebookTabChanged>>", self._tab_changed)

    def goto(self, title):
        """Show one tab by its name."""
        self.notebook.select(self.tab_frames[title])
        self._tab_changed()

    def refresh_watch_combos(self):
        try:
            watched = self.backend.get_watch()
        except ab.BackendError:
            watched = []
        for combo in self.watch_combos:
            combo.configure(values=watched)

    def _tab_changed(self, _event=None):
        try:
            title = self.tab_titles[self.notebook.index(self.notebook.select())]
        except (IndexError, TypeError):
            return
        self.refresh_watch_combos()
        refresh = {"Home": self.refresh_home, "History": self.refresh_history, "My Rules": self.refresh_rules,
                   "Dashboard": self.refresh_dashboard, "Setup and Repair": self.refresh_setup,
                   "Settings": self.refresh_settings}.get(title)
        if refresh:
            refresh()

    # ---------------------------------------------------------------- Home tab
    def _tab_home(self, tab):
        ttk.Label(tab, text="Welcome to Organizer", font=("Segoe UI", 18, "bold")).pack(anchor="w")
        ttk.Label(tab, text="Keep your folders tidy. Preview first, and undo any time.").pack(anchor="w", pady=(0, 12))
        card = ttk.LabelFrame(tab, text="At a glance", padding=12)
        card.pack(fill="x")
        self.home_vars = {key: tk.StringVar(value="...") for key in ("auto", "last", "week", "watch", "way")}
        for row, (key, label) in enumerate((("auto", "Automatic tidying"), ("last", "Last run"),
                                            ("week", "Files moved this week"), ("watch", "Watched folders"),
                                            ("way", "Way of organizing"))):
            ttk.Label(card, text=label + ":", width=24).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Label(card, textvariable=self.home_vars[key]).grid(row=row, column=1, sticky="w", pady=2)
        self.home_tip = tk.StringVar()
        ttk.Label(tab, textvariable=self.home_tip, wraplength=860).pack(anchor="w", pady=10)
        buttons = ttk.Frame(tab)
        buttons.pack(anchor="w", pady=6)
        ttk.Button(buttons, text="Tidy a folder...", style="Accent.TButton",
                   command=lambda: self.goto("Organize")).grid(row=0, column=0, padx=(0, 8))
        ttk.Button(buttons, text="Undo the last run", command=lambda: self.goto("History")).grid(row=0, column=1, padx=8)
        ttk.Button(buttons, text="Setup and repair", command=lambda: self.goto("Setup and Repair")).grid(row=0, column=2, padx=8)

    def refresh_home(self):
        self.bg(self.backend.home_summary, self._home_done, "Looking at your setup...")

    def _home_done(self, info, error):
        if error:
            return self.show_error(error)
        if info["paused"]:
            auto = f"Paused {info['paused']}"
        elif info["task"]:
            auto = "On (Windows background task)"
        elif info["auto_in_app"]:
            auto = "On while this window is open"
        else:
            auto = "Off" + (" - turn it on in Setup and Repair" if info["windows"] else "")
        last = info["last"]
        last_text = "No runs yet" if not last else (
            f"{str(last.get('time', ''))[:16].replace('T', ' ')} - {last.get('moved', 0)} moved ({last.get('status', '')})")
        self.home_vars["auto"].set(auto)
        self.home_vars["last"].set(last_text)
        self.home_vars["week"].set(str(info["moved_week"]))
        self.home_vars["watch"].set(str(info["watched"]))
        self.home_vars["way"].set(info["preset"] + ("  (with your changes)" if info["customized"] else ""))
        self.home_tip.set("Tip: add a folder under My Rules, then Watched folders, to let Organizer keep it tidy for you."
                          if info["watched"] == 0 else "")
        self.status.set("Ready.")

    # ---------------------------------------------------------------- Setup and Repair tab
    def _tab_setup(self, tab):
        bg = ttk.LabelFrame(tab, text="Automatic tidying in the background (Windows)", padding=10)
        bg.pack(fill="x")
        self.setup_task = tk.StringVar()
        ttk.Label(bg, textvariable=self.setup_task).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(bg, text="Run every").grid(row=1, column=0, sticky="w", pady=4)
        self.setup_minutes = tk.StringVar(value="30")
        ttk.Entry(bg, textvariable=self.setup_minutes, width=6).grid(row=1, column=1, padx=4, sticky="w")
        ttk.Label(bg, text="minutes (5 to 1440)").grid(row=1, column=2, sticky="w")
        ttk.Button(bg, text="Turn on", style="Accent.TButton", command=self.setup_install).grid(row=2, column=0, pady=4, sticky="w")
        ttk.Button(bg, text="Turn off", command=self.setup_remove).grid(row=2, column=1, padx=4, sticky="w")
        menu = ttk.LabelFrame(tab, text="Right-click menu and shortcuts", padding=10)
        menu.pack(fill="x", pady=8)
        self.setup_menu = tk.StringVar()
        ttk.Label(menu, textvariable=self.setup_menu).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Button(menu, text="Add 'Organize this folder' to right-click", command=self.menu_add).grid(row=1, column=0, pady=4, sticky="w")
        ttk.Button(menu, text="Remove it", command=self.menu_remove).grid(row=1, column=1, padx=4, sticky="w")
        ttk.Button(menu, text="Create a desktop shortcut", command=self.shortcut_create).grid(row=1, column=2, padx=4, sticky="w")
        fix = ttk.LabelFrame(tab, text="Check and repair", padding=10)
        fix.pack(fill="both", expand=True)
        bar = ttk.Frame(fix)
        bar.pack(fill="x")
        ttk.Button(bar, text="Check for problems", command=self.repair_check).pack(side="left")
        ttk.Button(bar, text="Fix problems...", command=self.repair_fix).pack(side="left", padx=6)
        ttk.Button(bar, text="Save a support report", command=self.repair_report).pack(side="left")
        self.repair_box = tk.Text(fix, height=10, wrap="word", font=("Consolas", 10))
        self.repair_box.pack(fill="both", expand=True, pady=(6, 0))

    def refresh_setup(self):
        self.bg(self.backend.setup_status, self._setup_done, "Looking at your setup...")

    def _setup_done(self, info, error):
        if error:
            return self.show_error(error)
        if not info["windows"]:
            self.setup_task.set("Background tidying and the right-click menu are Windows features. "
                                "On this computer use 'Keep my watched folders tidy' in Settings.")
            self.setup_menu.set("Not available on this computer.")
        else:
            self.setup_task.set("The background task is ON." if info["task"] else "The background task is OFF.")
            self.setup_menu.set("The right-click menu is added." if info["menu"] else "The right-click menu is not added.")
        self.setup_minutes.set(str(info["minutes"]))
        self.status.set("Ready.")

    def _setup_action(self, work, ok_text):
        def done(result, error):
            if error:
                return self.show_error(error)
            self.status.set(ok_text)
            self.refresh_setup()
        self.bg(work, done, "Working...")

    def setup_install(self):
        self._setup_action(lambda: self.backend.install_background(self.setup_minutes.get()), "Background tidying is on.")

    def setup_remove(self):
        self._setup_action(self.backend.remove_background, "Background tidying is off.")

    def menu_add(self):
        self._setup_action(self.backend.install_menu, "Right-click menu added.")

    def menu_remove(self):
        self._setup_action(self.backend.remove_menu, "Right-click menu removed.")

    def shortcut_create(self):
        self._setup_action(self.backend.create_desktop_shortcut, "Shortcut created on your desktop.")

    def _show_repair(self, text):
        self.repair_box.delete("1.0", "end")
        self.repair_box.insert("end", text.strip() or "(nothing to report)")

    def repair_check(self):
        self.bg(lambda: self.backend.repair(False), lambda r, e: self.show_error(e) if e else self._repair_done(r), "Checking...")

    def _repair_done(self, result):
        self._show_repair(result[0])
        self.status.set("No problems found." if not result[1] else "See the list above.")

    def repair_fix(self):
        if self._blocked():
            return
        if not messagebox.askyesno(TITLE, "Fix the problems found? Backups are made first and your organized files "
                                          "are never touched."):
            return
        self.bg(lambda: self.backend.repair(True), lambda r, e: self.show_error(e) if e else self._repair_done(r), "Fixing...")

    def repair_report(self):
        def shown(path, error):
            if error:
                return self.show_error(error)
            self._show_repair(f"Report saved here:\n{path}\n\nSend this file when you ask for help.")
            self.status.set("Report saved.")
        self.bg(self.backend.support_report, shown, "Writing the report...")

    # ---------------------------------------------------------------- Organize tab
    def _tab_organize(self, tab):
        self.folder_bar(tab).pack(fill="x")
        options = ttk.Frame(tab)
        options.pack(fill="x", pady=6)
        self.include_new = tk.BooleanVar(value=False)
        self.recursive = tk.BooleanVar(value=False)
        ttk.Checkbutton(options, text="Include files from the last 30 seconds", variable=self.include_new).pack(side="left")
        ttk.Checkbutton(options, text="Include sub-folders", variable=self.recursive).pack(side="left", padx=12)
        ttk.Button(options, text="Organize now", style="Accent.TButton", command=self.organize_clicked).pack(side="right")
        ttk.Button(options, text="Scan (moves nothing)", command=self.scan_clicked).pack(side="right", padx=6)
        self.scan_summary = tk.StringVar(value="Press Scan to see what Organizer would do. Nothing moves until you press Organize now.")
        ttk.Label(tab, textvariable=self.scan_summary, wraplength=940, font=("Segoe UI", 10, "bold")).pack(fill="x", pady=(0, 6))
        self.results = ttk.Notebook(tab)
        self.results.pack(fill="both", expand=True)
        self.overview_frame = ttk.Frame(self.results)
        self.results.add(self.overview_frame, text="Overview")
        self.scan_tree = self._scan_tree(self.overview_frame)
        files = ttk.Frame(self.results)
        self.results.add(files, text="All files")
        self.plan_tree = self._tree(files, ("File", "Goes to", "Because of rule"), (330, 380, 200))
        self.plan_note = tk.StringVar(value="")
        ttk.Label(tab, textvariable=self.plan_note, wraplength=900).pack(fill="x", pady=4)
        self.undo_last_btn = ttk.Button(tab, text="Undo the last run in this folder", command=self.undo_last)
        self.undo_last_btn.pack(anchor="e")

    def _scan_tree(self, parent):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=("count", "size", "where"), show="tree headings", height=12)
        tree.heading("#0", text="What")
        tree.heading("count", text="Files")
        tree.heading("size", text="Size")
        tree.heading("where", text="Goes to  /  why it stays")
        tree.column("#0", width=330, anchor="w")
        tree.column("count", width=70, anchor="e")
        tree.column("size", width=90, anchor="e")
        tree.column("where", width=420, anchor="w")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return tree

    def _tree(self, parent, columns, widths, height=12):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=height)
        for col, width in zip(columns, widths):
            tree.heading(col, text=col)
            tree.column(col, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return tree

    def _run_args(self):
        return dict(include_new=bool(self.include_new.get()), recursive=True if self.recursive.get() else None)

    def scan_clicked(self, force=False):
        if self._blocked():
            return
        self.remember_folder()
        self.bg(lambda: self.backend.scan(self.folder(), force=force, **self._run_args()),
                lambda r, e: self._scan_done(r, e, force), "Scanning the folder...")

    preview_clicked = scan_clicked                       # the old name still works

    def _scan_done(self, report, error, forced=False):
        if error:
            return self._maybe_force(error, lambda: self.scan_clicked(force=True), forced)
        size = ab.organizer.human_size
        n, stay = report["will_move"], report["will_stay"]
        reasons = ", ".join(f"{s['count']} {s['reason']}" for s in report["skipped"][:6])
        text = (f"Scanned {report['folder']}: {n + stay} item(s). {n} would be organized ({size(report['bytes'])}); "
                f"{stay} would stay as they are" + (f" ({reasons})." if reasons else "."))
        if report["too_new"]:
            text += f" Tick 'Include files from the last 30 seconds' to include the {report['too_new']} newest."
        if n == 0 and stay == 0:
            text = f"Scanned {report['folder']}: nothing found."
        self.scan_summary.set(text)
        tree = self.scan_tree
        tree.delete(*tree.get_children())
        shown = 0
        for gi, group in enumerate(report["groups"]):
            top = f"g{gi}"
            tree.insert("", "end", iid=top, text=group["name"], values=(group["count"], size(group["bytes"]), ""))
            for k, item in enumerate(group["items"][:200]):
                if shown >= MAX_ROWS:
                    break
                shown += 1
                tree.insert(top, "end", iid=f"{top}i{k}", text=item["name"],
                            values=("", size(item["size"]) if item["size"] is not None else "folder", "-> " + item["to"]))
            if group["count"] > 200:
                tree.insert(top, "end", iid=f"{top}more", text=f"... and {group['count'] - 200} more", values=("", "", ""))
        if report["skipped"]:
            tree.insert("", "end", iid="skip", text="Not touched", values=(stay, "", ""))
            for si, item in enumerate(report["skipped"]):
                node = f"skip{si}"
                tree.insert("skip", "end", iid=node, text=item["reason"], values=(item["count"], "", ""))
                for k, name in enumerate(item["names"][:100]):
                    tree.insert(node, "end", iid=f"{node}n{k}", text=name, values=("", "", ""))
        self.fill(self.plan_tree, [(p["name"], p.get("rel", p["dest"]), p["rule"]) for p in report["plan"][:MAX_ROWS]])
        self.plan_note.set(f"{n} file(s) would be moved. Nothing has been changed yet." if n else
                           "Nothing to organize right now (files may be too new, ignored, or already in place).")
        self.results.select(self.overview_frame)
        self.status.set("Scan ready.")

    def _preview_done(self, result, error, forced=False):
        """The simple flat list (used by the older Preview flow and kept for compatibility)."""
        if error:
            return self._maybe_force(error, lambda: self.scan_clicked(force=True), forced)
        self.fill(self.plan_tree, [(p["name"], p.get("rel", p["dest"]), p["rule"]) for p in result["plan"][:MAX_ROWS]])
        n = len(result["plan"])
        more = f" (the list shows the first {MAX_ROWS})" if n > MAX_ROWS else ""
        self.plan_note.set(f"{n} file(s) would be moved{more}. Nothing has been changed yet." if n else
                           "Nothing to organize right now (files may be too new, ignored, or already in place).")
        self.status.set("Preview ready.")

    def _maybe_force(self, error, retry, forced=False):
        """A project / home folder is refused unless the user says 'organize anyway' (never for system folders)."""
        if not forced and isinstance(error, ab.BackendError) and error.kind == "unsafe":
            if messagebox.askyesno(TITLE, f"{error}\n\nOrganize this folder anyway?"):
                retry()
                return
        self.show_error(error)

    def organize_clicked(self, force=False):
        if self._blocked():
            return
        self.remember_folder()

        def after_preview(result, error):
            if error:
                return self._maybe_force(error, lambda: self.organize_clicked(force=True), force)
            n = len(result["plan"])
            self.fill(self.plan_tree, [(p["name"], p.get("rel", p["dest"]), p["rule"]) for p in result["plan"][:MAX_ROWS]])
            if not n:
                self.plan_note.set("Nothing to organize right now.")
                self.status.set("Nothing to do.")
                return
            if not messagebox.askyesno(TITLE, f"Move {n} file(s) now?\nYou can undo this afterwards."):
                self.status.set("Cancelled.")
                return
            self.bg(lambda: self.backend.run(self.folder(), dry_run=False, force=force, **self._run_args()),
                    self._organize_done, "Organizing...", stoppable=True, total=n)
        self.bg(lambda: self.backend.run(self.folder(), dry_run=True, force=force, **self._run_args()), after_preview,
                "Checking first...")

    def _organize_done(self, result, error):
        if error:
            return self.show_error(error)
        if result["status"] == "busy":
            self.plan_note.set("Another run is already working on this folder. Try again in a moment.")
        else:
            s = result["stats"]
            self.plan_note.set(f"Done: {s.get('moved', 0)} moved, {s.get('skipped', 0)} skipped, {s.get('errors', 0)} problem(s). "
                               f"You can undo this from the History tab.")
        self.status.set("Done.")

    def undo_last(self):
        if self._blocked():
            return
        if not messagebox.askyesno(TITLE, "Undo the last organizing run in this folder?"):
            return
        self.bg(lambda: self.backend.undo(self.folder()), lambda r, e: self.show_error(e) if e else
                (self.plan_note.set(r[-1] if r else "Nothing to undo."), self.status.set("Undone.")), "Undoing...")

    # ---------------------------------------------------------------- History tab
    def _tab_history(self, tab):
        self.folder_bar(tab).pack(fill="x")
        ttk.Label(tab, text="Runs in this folder (newest first). Select one to see its files.").pack(anchor="w", pady=(8, 2))
        self.runs_tree = self._tree(tab, ("Run", "When", "Files", "Examples"), (90, 150, 60, 560), 6)
        self.runs_tree.bind("<<TreeviewSelect>>", lambda e: self.show_run_items())
        self.items_tree = self._tree(tab, ("File", "Was in", "Now in"), (260, 330, 330), 8)
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=6)
        ttk.Button(bar, text="Refresh", command=self.refresh_history).pack(side="left")
        ttk.Button(bar, text="Undo the selected run", command=self.undo_selected_run).pack(side="right")
        ttk.Button(bar, text="Put the selected file(s) back", command=self.restore_selected).pack(side="right", padx=6)

    def refresh_history(self):
        if not self.folder():
            return
        self.bg(lambda: self.backend.history(self.folder()), self._history_done, "Reading history...")

    def _history_done(self, rows, error):
        if error:
            return self.show_error(error)
        self.fill(self.runs_tree, [(r["run"], r["time"], r["count"], r["examples"]) for r in rows],
                  iids=[r["run"] for r in rows])
        self.fill(self.items_tree, [])
        self.status.set(f"{len(rows)} run(s) recorded." if rows else "No runs recorded for this folder yet.")

    def _selected_run(self):
        sel = self.runs_tree.selection()
        return str(sel[0]) if sel else None

    def show_run_items(self):
        run = self._selected_run()
        if run is None:
            return
        self.bg(lambda: self.backend.history_items(self.folder(), str(run)),
                lambda rows, e: self.show_error(e) if e else self._show_items(rows), "Loading files...")

    def _show_items(self, rows):
        rows = rows[:MAX_ROWS]
        self.fill(self.items_tree, [(r["name"], r["from"], r["to"]) for r in rows], iids=[f"i{n}" for n in range(len(rows))])
        self._item_names = {f"i{n}": r["name"] for n, r in enumerate(rows)}

    def undo_selected_run(self):
        if self._blocked():
            return
        run = self._selected_run()
        if run is None:
            return messagebox.showinfo(TITLE, "Select a run first.")
        if not messagebox.askyesno(TITLE, f"Undo run {run}? Its files go back to where they were."):
            return
        self.bg(lambda: self.backend.undo(self.folder(), str(run)),
                lambda r, e: self.show_error(e) if e else (self.status.set(r[-1] if r else "Undone."), self.refresh_history()),
                "Undoing...")

    def restore_selected(self):
        if self._blocked():
            return
        names = [getattr(self, "_item_names", {}).get(i) for i in self.items_tree.selection()]
        names = [n for n in names if n]
        if not names:
            return messagebox.showinfo(TITLE, "Select one or more files in the lower list first.")
        self.bg(lambda: self.backend.restore(self.folder(), [str(n) for n in names]),
                lambda r, e: self.show_error(e) if e else (self.status.set(r[-1] if r else "Done."), self.refresh_history()),
                "Putting files back...")

    # ---------------------------------------------------------------- My Rules tab
    def _tab_rules(self, tab):
        sub = ttk.Notebook(tab)
        sub.pack(fill="both", expand=True)
        for title, builder in (("Sorting rules", self._rules_sorting), ("Topics", self._rules_topics),
                               ("Ignore list", self._rules_ignore), ("Watched folders", self._rules_watch)):
            frame = ttk.Frame(sub, padding=8)
            sub.add(frame, text=title)
            builder(frame)

    def _rules_sorting(self, tab):
        ttk.Label(tab, text="The first rule that matches a file wins. New rules go to the top. "
                            "Folders are always inside the folder being organized.", wraplength=900).pack(anchor="w")
        self.rules_tree = self._tree(tab, ("On", "Name", "Files", "Goes to", "Sorted by"), (40, 160, 340, 200, 170), 10)
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=6)
        for text, command in (("Add rule...", self.rule_add), ("Edit...", self.rule_edit), ("Delete", self.rule_delete),
                              ("Move up", lambda: self.rule_move(-1)), ("Move down", lambda: self.rule_move(1)),
                              ("Turn on / off", self.rule_toggle)):
            ttk.Button(bar, text=text, command=command).pack(side="left", padx=2)
        test = ttk.Frame(tab)
        test.pack(fill="x", pady=8)
        ttk.Label(test, text="Where would a file go?").pack(side="left")
        self.test_name = tk.StringVar()
        ttk.Entry(test, textvariable=self.test_name, width=34).pack(side="left", padx=6)
        ttk.Button(test, text="Check", command=self.rule_test).pack(side="left")
        self.test_result = tk.StringVar()
        ttk.Label(test, textvariable=self.test_result).pack(side="left", padx=10)

    def refresh_rules(self):
        try:
            rows = self.backend.rule_rows()
            topics = self.backend.get_topics()
            ignore = self.backend.get_ignore()
            watch = self.backend.get_watch()
        except ab.BackendError as exc:
            return self.show_error(exc)
        self.fill(self.rules_tree, [("yes" if r["enabled"] else "no", r["name"], r["what"], r["dest"], r["subfolders"]) for r in rows])
        self.fill(self.topics_tree, [(name, ", ".join(words)) for name, words in topics.items()], iids=list(topics))
        self.ignore_list.delete(0, "end")
        for item in ignore:
            self.ignore_list.insert("end", item)
        self.watch_list.delete(0, "end")
        for item in watch:
            self.watch_list.insert("end", item)
        for combo in self.watch_combos:
            combo.configure(values=watch)

    def _rule_index(self):
        sel = self.rules_tree.selection()
        if not sel:
            messagebox.showinfo(TITLE, "Select a rule first.")
            return None
        return list(self.rules_tree.get_children()).index(sel[0])

    def _rule_action(self, fn):
        try:
            fn()
        except (ab.BackendError, IndexError) as exc:
            self.show_error(exc if isinstance(exc, ab.BackendError) else ab.BackendError("Select a rule first."))
        self.refresh_rules()

    def rule_add(self):
        dialog = RuleDialog(self.root, self.backend)
        self.root.wait_window(dialog)
        if dialog.result:
            dialog.result.pop("custom", None)
            self._rule_action(lambda: self.backend.add_rule(dialog.result))

    def rule_edit(self):
        index = self._rule_index()
        if index is None:
            return
        dialog = RuleDialog(self.root, self.backend, self.backend.get_rule(index))
        self.root.wait_window(dialog)
        if dialog.result:
            self._rule_action(lambda: self.backend.update_rule(index, dialog.result))

    def rule_delete(self):
        index = self._rule_index()
        if index is not None and messagebox.askyesno(TITLE, "Delete this rule? (You can always switch back to a ready-made way in Settings.)"):
            self._rule_action(lambda: self.backend.delete_rule(index))

    def rule_move(self, delta):
        index = self._rule_index()
        if index is not None:
            self._rule_action(lambda: self.backend.move_rule(index, delta))

    def rule_toggle(self):
        index = self._rule_index()
        if index is not None:
            on = self.backend.rule_rows()[index]["enabled"]
            self._rule_action(lambda: self.backend.set_rule_enabled(index, not on))

    def rule_test(self):
        try:
            dest, label = self.backend.where_would_go(self.test_name.get())
            self.test_result.set(f"goes to  {dest}   (rule: {label})" if dest else "stays where it is")
        except ab.BackendError as exc:
            self.show_error(exc)

    def _rules_topics(self, tab):
        ttk.Label(tab, text="Topics group files by words in their names, e.g. Taxes = tax, gst. "
                            "They are used by rules that sort 'by topic words'.", wraplength=900).pack(anchor="w")
        self.topics_tree = self._tree(tab, ("Topic", "Words"), (200, 700), 10)
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=6)
        ttk.Button(bar, text="Add / change topic...", command=self.topic_edit).pack(side="left", padx=2)
        ttk.Button(bar, text="Delete topic", command=self.topic_delete).pack(side="left", padx=2)

    def topic_edit(self):
        sel = self.topics_tree.selection()
        name0 = str(sel[0]) if sel else ""
        name = simpledialog.askstring(TITLE, "Topic name:", initialvalue=name0)
        if not name:
            return
        topics = self.backend.get_topics()
        words = simpledialog.askstring(TITLE, "Words that belong to it (separate with commas):",
                                       initialvalue=", ".join(topics.get(name, [])))
        if words is None:
            return
        topics[name.strip()] = split_list(words)
        self._rule_action(lambda: self.backend.set_topics(topics))

    def topic_delete(self):
        sel = self.topics_tree.selection()
        if not sel:
            return
        topics = self.backend.get_topics()
        topics.pop(str(sel[0]), None)
        self._rule_action(lambda: self.backend.set_topics(topics))

    def _list_editor(self, tab, hint, add_text, add_cmd, remove_cmd):
        ttk.Label(tab, text=hint, wraplength=900).pack(anchor="w")
        box = tk.Listbox(tab, height=12)
        box.pack(fill="both", expand=True, pady=6)
        bar = ttk.Frame(tab)
        bar.pack(fill="x")
        ttk.Button(bar, text=add_text, command=add_cmd).pack(side="left", padx=2)
        ttk.Button(bar, text="Remove selected", command=remove_cmd).pack(side="left", padx=2)
        return box

    def _rules_ignore(self, tab):
        self.ignore_list = self._list_editor(tab, "Files whose names match these patterns are never touched (for example  *.log  or  secret*).",
                                             "Add pattern...", self.ignore_add, self.ignore_remove)

    def ignore_add(self):
        text = simpledialog.askstring(TITLE, "Name pattern to leave alone (for example *.log):")
        if text:
            self._rule_action(lambda: self.backend.set_ignore(self.backend.get_ignore() + [text]))

    def ignore_remove(self):
        sel = self.ignore_list.curselection()
        if sel:
            current = self.backend.get_ignore()
            del current[sel[0]]
            self._rule_action(lambda: self.backend.set_ignore(current))

    def _rules_watch(self, tab):
        self.watch_list = self._list_editor(tab, "Folders that the tray / scheduled runs keep tidy (for example Downloads).",
                                            "Add folder...", self.watch_add, self.watch_remove)

    def watch_add(self):
        chosen = filedialog.askdirectory(initialdir=str(Path.home()))
        if chosen:
            self._rule_action(lambda: self.backend.add_watch(chosen))

    def watch_remove(self):
        sel = self.watch_list.curselection()
        if sel:
            path = self.watch_list.get(sel[0])
            self._rule_action(lambda: self.backend.remove_watch(path))

    # ---------------------------------------------------------------- Dashboard tab
    def _tab_dashboard(self, tab):
        self.folder_bar(tab).pack(fill="x")
        bar = ttk.Frame(tab)
        bar.pack(fill="x", pady=6)
        for text, command in (("Health check", self.dash_health), ("Space report", self.dash_space),
                              ("Find duplicates", self.dash_dupes), ("Set duplicates aside...", self.dash_aside)):
            ttk.Button(bar, text=text, command=command).pack(side="left", padx=2)
        self.report = tk.Text(tab, height=14, wrap="word", font=("Consolas", 10))
        self.report.pack(fill="both", expand=True)
        pause = ttk.Frame(tab)
        pause.pack(fill="x", pady=6)
        ttk.Label(pause, text="Pause automatic organizing for").pack(side="left")
        self.pause_choice = ttk.Combobox(pause, values=["30m", "1h", "2h", "4h", "1d", "forever"], width=8, state="readonly")
        self.pause_choice.set("1h")
        self.pause_choice.pack(side="left", padx=6)
        ttk.Button(pause, text="Pause", command=self.dash_pause).pack(side="left")
        ttk.Button(pause, text="Resume", command=self.dash_resume).pack(side="left", padx=6)
        self.pause_label = tk.StringVar()
        ttk.Label(pause, textvariable=self.pause_label).pack(side="left", padx=10)
        self.recent_tree = self._tree(tab, ("When", "Folder", "Moved", "Result"), (160, 450, 80, 200), 5)

    def show_report(self, text):
        self.report.delete("1.0", "end")
        self.report.insert("end", text.strip() or "(nothing to report)")

    def refresh_dashboard(self):
        try:
            status = self.backend.pause_status()
            recent = self.backend.recent_runs()
        except ab.BackendError as exc:
            return self.show_error(exc)
        self.pause_label.set(f"Paused {status}." if status else "Automatic organizing is on.")
        self.fill(self.recent_tree, [(r.get("time", "")[:16].replace("T", " "), r.get("folder", ""), r.get("moved", ""),
                                      r.get("status", "")) for r in recent])

    def _report_job(self, work, message):
        self.bg(work, lambda r, e: self.show_error(e) if e else self.show_report(r if isinstance(r, str) else r[0]), message)

    def dash_health(self):
        self._report_job(self.backend.health_text, "Checking health...")

    def dash_space(self):
        self._report_job(lambda: self.backend.space_text(self.folder()), "Measuring space...")

    def dash_dupes(self):
        self._report_job(lambda: self.backend.duplicates_text(self.folder()), "Looking for duplicates...")

    def dash_aside(self):
        if self._blocked():
            return
        if messagebox.askyesno(TITLE, "Move extra copies of identical files into a _Duplicates folder?\n"
                                      "One copy of each stays where it is. Nothing is deleted."):
            self._report_job(lambda: self.backend.set_aside_duplicates(self.folder()), "Setting duplicates aside...")

    def dash_pause(self):
        self._rule_dash(lambda: self.backend.snooze(self.pause_choice.get()))

    def dash_resume(self):
        self._rule_dash(self.backend.resume)

    def _rule_dash(self, fn):
        try:
            self.status.set(fn() or "Done.")
        except ab.BackendError as exc:
            self.show_error(exc)
        self.refresh_dashboard()

    # ---------------------------------------------------------------- Settings tab
    def _tab_settings(self, tab):
        box = ttk.LabelFrame(tab, text="Way of organizing", padding=8)
        box.pack(fill="x")
        self.preset_label = tk.StringVar()
        ttk.Label(box, textvariable=self.preset_label, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.presets = self.backend.list_presets()
        self.preset_combo = ttk.Combobox(box, values=[p["name"] for p in self.presets], state="readonly", width=34)
        self.preset_combo.pack(anchor="w", pady=4)
        self.preset_combo.bind("<<ComboboxSelected>>", lambda e: self.show_preset_text())
        self.preset_text = tk.StringVar()
        ttk.Label(box, textvariable=self.preset_text, wraplength=880).pack(anchor="w")
        ttk.Button(box, text="Use this way of organizing", command=self.apply_preset).pack(anchor="w", pady=4)
        opt = ttk.LabelFrame(tab, text="Options", padding=8)
        opt.pack(fill="x", pady=8)
        self.opt_conflict = ttk.Combobox(opt, values=["rename", "skip", "overwrite"], width=10, state="readonly")
        self.opt_age = tk.StringVar()
        self.opt_recursive = tk.BooleanVar()
        self.opt_dedupe = tk.BooleanVar()
        ttk.Label(opt, text="If a file with the same name is already there:").grid(row=0, column=0, sticky="w")
        self.opt_conflict.grid(row=0, column=1, padx=6, sticky="w")
        ttk.Label(opt, text="(rename keeps both - safest)").grid(row=0, column=2, sticky="w")
        ttk.Label(opt, text="Leave files alone until they are this old (seconds):").grid(row=1, column=0, sticky="w")
        ttk.Entry(opt, textvariable=self.opt_age, width=8).grid(row=1, column=1, padx=6, sticky="w")
        ttk.Checkbutton(opt, text="Also organize files inside sub-folders", variable=self.opt_recursive).grid(row=2, column=0, sticky="w")
        ttk.Checkbutton(opt, text="Set identical copies aside as duplicates", variable=self.opt_dedupe).grid(row=3, column=0, sticky="w")
        ttk.Button(opt, text="Save options", command=self.save_options).grid(row=4, column=0, sticky="w", pady=6)
        bg = ttk.LabelFrame(tab, text="In the background", padding=8)
        bg.pack(fill="x")
        self.auto_var = tk.BooleanVar()
        self.auto_minutes = tk.StringVar()
        self.startup_var = tk.BooleanVar()
        ttk.Checkbutton(bg, text="Keep my watched folders tidy while this app is running, every", variable=self.auto_var,
                        command=self.save_auto).grid(row=0, column=0, sticky="w")
        ttk.Entry(bg, textvariable=self.auto_minutes, width=5).grid(row=0, column=1, padx=4)
        ttk.Label(bg, text="minutes").grid(row=0, column=2, sticky="w")
        ttk.Checkbutton(bg, text="Start the tray app when I log in to Windows", variable=self.startup_var,
                        command=self.save_startup).grid(row=1, column=0, sticky="w")
        ttk.Label(bg, text=("Tray icon: on" if HAVE_TRAY else "Tray icon: off (run  pip install pystray pillow  to turn it on)")
                  ).grid(row=2, column=0, sticky="w")
        share = ttk.LabelFrame(tab, text="Share or start over", padding=8)
        share.pack(fill="x", pady=8)
        ttk.Button(share, text="Export my settings...", command=self.export_settings).pack(side="left")
        ttk.Button(share, text="Import settings...", command=self.import_settings).pack(side="left", padx=6)
        ttk.Button(share, text="Reset to Standard", command=self.reset_standard).pack(side="left")
        ttk.Button(share, text="Open my data folder", command=self.open_data_folder).pack(side="left", padx=6)
        ttk.Label(tab, text=f"Your settings and undo history live in: {self.backend.data_dir}").pack(anchor="w")

    def refresh_settings(self):
        try:
            name, custom = self.backend.current_preset()
            opts = self.backend.get_options()
        except ab.BackendError as exc:
            return self.show_error(exc)
        self.preset_label.set(f"Now using: {name}" + ("  (with your own changes)" if custom else ""))
        if self.presets and not self.preset_combo.get():
            self.preset_combo.set(self.presets[0]["name"])
        self.show_preset_text()
        self.opt_conflict.set(opts["on_conflict"])
        self.opt_age.set(str(opts["min_age_seconds"]))
        self.opt_recursive.set(bool(opts["recursive"]))
        self.opt_dedupe.set(bool(opts["dedupe_identical"]))
        app = self.backend.app_settings()
        self.auto_var.set(bool(app["auto_enabled"]))
        self.auto_minutes.set(str(app["auto_minutes"]))
        self.startup_var.set(self.backend.startup_enabled())

    def _chosen_preset(self):
        name = self.preset_combo.get()
        return next((p for p in self.presets if p["name"] == name), None)

    def show_preset_text(self):
        preset = self._chosen_preset()
        self.preset_text.set(preset["description"] if preset else "")

    def apply_preset(self):
        preset = self._chosen_preset()
        if not preset:
            return
        if messagebox.askyesno(TITLE, f"Switch to '{preset['name']}'?\nYour watched folders and ignore list are kept; "
                                      f"a backup of your current settings is saved."):
            self._settings_action(lambda: self.backend.apply_preset(preset["key"]), "Way of organizing changed.")

    def _settings_action(self, fn, ok_message):
        try:
            fn()
            self.status.set(ok_message)
        except ab.BackendError as exc:
            self.show_error(exc)
        self.refresh_settings()

    def save_options(self):
        try:
            age = int(self.opt_age.get())
        except ValueError:
            return messagebox.showwarning(TITLE, "The age must be a whole number of seconds.")
        self._settings_action(lambda: self.backend.set_options(on_conflict=self.opt_conflict.get(), min_age_seconds=age,
                                                               recursive=bool(self.opt_recursive.get()),
                                                               dedupe_identical=bool(self.opt_dedupe.get())), "Options saved.")

    def save_auto(self):
        try:
            minutes = max(5, int(self.auto_minutes.get()))
        except ValueError:
            minutes = 30
        self.backend.set_app_settings(auto_enabled=bool(self.auto_var.get()), auto_minutes=minutes)
        self._schedule_auto()
        self.status.set("Background tidying " + ("on." if self.auto_var.get() else "off."))

    def save_startup(self):
        try:
            self.backend.set_startup(bool(self.startup_var.get()))
            self.status.set("Saved.")
        except ab.BackendError as exc:
            self.startup_var.set(False)
            self.show_error(exc)

    def export_settings(self):
        path = filedialog.asksaveasfilename(defaultextension=".json", initialfile="my_organizer_settings.json")
        if path:
            self._settings_action(lambda: self.backend.export_settings(path), "Settings exported.")

    def import_settings(self):
        path = filedialog.askopenfilename(filetypes=[("Organizer settings", "*.json")])
        if path and messagebox.askyesno(TITLE, "Replace your rules with the ones in this file? (A backup is kept.)"):
            self._settings_action(lambda: self.backend.import_settings(path), "Settings imported.")

    def reset_standard(self):
        if messagebox.askyesno(TITLE, "Go back to the Standard way of organizing? (A backup is kept.)"):
            self._settings_action(self.backend.reset_to_standard, "Back to Standard.")

    def open_data_folder(self):
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(self.backend.data_dir))            # noqa
            else:
                messagebox.showinfo(TITLE, str(self.backend.data_dir))
        except OSError as exc:
            messagebox.showwarning(TITLE, str(exc))

    def check_settings_on_start(self):
        """A settings file that was edited by hand and is now wrong: explain, and offer a fresh start."""
        try:
            self.backend.load_config()
        except ab.BackendError as exc:
            if exc.kind == "damaged" and messagebox.askyesno(
                    TITLE, f"Your settings file has a problem:\n\n{exc}\n\nStart fresh with the Standard way of "
                           f"organizing? (A backup of your file is kept.)"):
                try:
                    self.backend.reset_damaged()
                    self.status.set("Settings reset to Standard (backup kept).")
                    self.refresh_settings()
                except ab.BackendError as again:
                    self.show_error(again)
            elif exc.kind != "damaged":
                self.show_error(exc)

    # ---------------------------------------------------------------- first run
    def first_run_wizard(self):
        presets = self.backend.list_presets()
        downloads = Path.home() / "Downloads"
        dialog = FirstRunDialog(self.root, presets, downloads.is_dir())
        self.root.wait_window(dialog)
        key, watch_downloads = dialog.result or ("standard", False)
        if key != "standard":
            try:
                self.backend.apply_preset(key)
            except ab.BackendError as exc:
                self.show_error(exc)
        if watch_downloads and downloads.is_dir():
            try:
                self.backend.add_watch(str(downloads))
            except ab.BackendError:
                pass
        self.backend.set_app_settings(first_run_done=True)
        self.refresh_settings()

    # ---------------------------------------------------------------- tray + background timer
    def _start_tray(self):
        if not HAVE_TRAY:
            return
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((4, 14, 60, 54), radius=6, fill=(42, 111, 219, 255))
        draw.rounded_rectangle((4, 8, 28, 20), radius=4, fill=(42, 111, 219, 255))
        draw.rectangle((12, 28, 52, 32), fill=(255, 255, 255, 255))
        draw.rectangle((12, 38, 44, 42), fill=(255, 255, 255, 255))

        def post(fn):
            return lambda icon=None, item=None: self.q.put(fn)
        menu = pystray.Menu(
            pystray.MenuItem("Open Organizer", post(self.show_window), default=True),
            pystray.MenuItem("Organize my watched folders now", post(self.tray_organize)),
            pystray.MenuItem("Pause for 1 hour", post(lambda: self._rule_dash(lambda: self.backend.snooze("1h")))),
            pystray.MenuItem("Resume", post(lambda: self._rule_dash(self.backend.resume))),
            pystray.MenuItem("Quit", post(self.quit_app)))
        self.tray = pystray.Icon("Organizer", image, TITLE, menu)
        self.tray.run_detached()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()

    def tray_organize(self):
        if self._blocked():
            return
        self.bg(lambda: self.backend.run_all(dry_run=False), self._tray_done, "Organizing watched folders...")

    def _tray_done(self, results, error):
        if error:
            return self.show_error(error)
        moved = sum(r["stats"].get("moved", 0) for _f, r in results)
        self.status.set(f"Watched folders: {moved} file(s) moved.")
        if self.tray:
            self.tray.notify(f"{moved} file(s) organized." if results else "No watched folders yet.", TITLE)

    def _schedule_auto(self):
        if self._auto_job is not None:
            self.root.after_cancel(self._auto_job)
            self._auto_job = None
        app = self.backend.app_settings()
        if app["auto_enabled"]:
            self._auto_job = self.root.after(max(5, int(app["auto_minutes"])) * 60 * 1000, self._auto_tick)

    def _auto_tick(self):
        self._auto_job = None
        if self._busy > 0:                                   # something is running: try again next time
            self._schedule_auto()
            return
        self.bg(lambda: self.backend.run_all(dry_run=False, scheduled=True), self._tray_done, "Tidying watched folders...")
        self._schedule_auto()

    def on_close(self):
        if self.tray:
            self.root.withdraw()
            if not self.backend.app_settings().get("tray_hint_shown"):
                self.tray.notify("Organizer is still running here. Right-click the icon to quit.", TITLE)
                self.backend.set_app_settings(tray_hint_shown=True)
        else:
            self.quit_app()

    def quit_app(self):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()
