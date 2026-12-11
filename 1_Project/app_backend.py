"""
Organizer 3.0.1 - app_backend.py: everything the desktop app does, without any windows.

The window (organizer_app.py) only shows and collects things; the work happens here, so it can be tested
without a screen. Each Windows user gets a private data folder (settings + undo history), so several people
can share one PC - and one copy of the program - and each organizes in their own way.
"""
import contextlib
import copy
import io
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import organizer

APP_DIR = Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent)
PRESET_DIR = APP_DIR / "presets"
DAY_FORMAT = "%Y%m%d-%H%M%S"


class BackendError(Exception):
    """A problem with a plain-language message that can be shown to the user as it is."""

    def __init__(self, message, kind="error"):
        super().__init__(message)
        self.kind = kind


default_data_dir = organizer.default_data_dir      # one rule for the app, the command line and the scheduled task


class _Capture(logging.Handler):
    def __init__(self, on_line=None):
        super().__init__(logging.INFO)
        self.lines = []
        self.on_line = on_line

    def emit(self, record):
        try:
            line = record.getMessage()
            self.lines.append(line)
            if self.on_line:
                self.on_line(line)
        except Exception:
            pass


@contextlib.contextmanager
def _capturing(on_line=None):
    """Collect everything the engine logs or prints while the block runs."""
    handler, out = _Capture(on_line), io.StringIO()
    old_level = organizer.log.level
    organizer.log.addHandler(handler)
    organizer.log.setLevel(logging.INFO)
    try:
        with contextlib.redirect_stdout(out):
            yield handler, out
    finally:
        organizer.log.removeHandler(handler)
        organizer.log.setLevel(old_level)


PLAN_LINE = re.compile(r"^(?:\[dry-run\] )?(.+?) -> (.+?)  \[(.+)\]$")


class Backend:
    def __init__(self, data_dir=None):
        organizer.DATA_DIR = Path(data_dir) if data_dir else None          # no folder given: the user's own default
        organizer.history_dir.cache_clear()               # the engine remembers its history folder: look again
        self.data_dir = organizer.data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._use()
        self.config_path = organizer.active_config_path()
        self.settings_path = self.data_dir / "app_settings.json"
        self._attach_file_log()
        self.first_run = not self.config_path.exists()
        if self.first_run:
            if self._old_install_in_use():
                organizer.ensure_user_config()           # keep the watched folders of an existing install
                self.first_run = False
            else:
                self._write_config(self.build_preset_config("standard"))

    @staticmethod
    def _old_install_in_use():
        """An install made before 2.8 keeps its settings next to the program; carry them over if it watches folders."""
        old = organizer.SCRIPT_DIR / "organizer_config.json"
        try:
            return bool(json.loads(old.read_text(encoding="utf-8-sig")).get("watch"))
        except (OSError, ValueError, AttributeError):
            return False

    def _use(self):
        if organizer.DATA_DIR != self.data_dir:
            organizer.DATA_DIR = self.data_dir
            organizer.history_dir.cache_clear()       # the engine remembers the folder; point it at this user's

    # ------------------------------------------------------------------ plumbing
    def _attach_file_log(self):
        old = getattr(organizer.log, "_app_file_handler", None)
        if old is not None:
            if getattr(organizer.log, "_app_file_handler_dir", None) == self.data_dir:
                return
            organizer.log.removeHandler(old)                # another user's folder: log to this one instead
            old.close()
            organizer.log._app_file_handler = None
        try:
            folder = self.data_dir / "history"
            folder.mkdir(parents=True, exist_ok=True)
            handler = organizer._QuietRotatingHandler(folder / "organizer.log", maxBytes=1_000_000,
                                                      backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
            handler.addFilter(organizer._SafeText())
            organizer.log.addHandler(handler)
            organizer.log._app_file_handler = handler
            organizer.log._app_file_handler_dir = self.data_dir
            if organizer.log.level in (logging.NOTSET, logging.WARNING):
                organizer.log.setLevel(logging.INFO)
        except OSError:
            pass

    def _write_config(self, cfg):
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.config_path)

    def _backup_config(self):
        if not self.config_path.exists():
            return
        folder = self.data_dir / "history" / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.config_path, folder / f"organizer_config-{datetime.now():{DAY_FORMAT}}.json")
        for old in sorted(folder.glob("organizer_config-*.json"))[:-20]:
            old.unlink()

    # ------------------------------------------------------------------ settings file
    def load_config(self):
        self._use()
        cfg = copy.deepcopy(organizer.DEFAULT_CONFIG)
        try:
            user = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise BackendError(f"Your settings file is damaged ({exc}). Open Settings and press "
                               f"'Reset to Standard' to start fresh (a backup is kept).", "damaged")
        if not isinstance(user, dict):
            raise BackendError("Your settings file is damaged. Press 'Reset to Standard' in Settings.", "damaged")
        cfg.update(user)
        organizer._fix_extension_dots(cfg)
        probe = copy.deepcopy(cfg)
        probe["source"] = "."
        try:
            organizer.validate_config(probe)                # a wrong value becomes a message, never a crash screen
        except SystemExit as exc:
            raise BackendError(f"{exc.code}\nOpen Settings and press 'Reset to Standard' to start fresh "
                               f"(a backup of your file is kept).", "damaged")
        return cfg

    def save_config(self, cfg):
        probe = copy.deepcopy(cfg)
        probe["source"] = "."
        try:
            organizer.validate_config(probe)
        except SystemExit as exc:
            raise BackendError(str(exc.code))
        try:
            self._backup_config()
            self._write_config(cfg)
        except OSError as exc:
            raise BackendError(f"Your settings could not be saved ({exc}). Check that the disk is not full and that "
                               f"{self.data_dir} can be written to.")

    def reset_damaged(self):
        self._backup_config()
        self._write_config(self.build_preset_config("standard"))

    def app_settings(self):
        base = {"auto_enabled": False, "auto_minutes": 30, "last_folder": "", "first_run_done": False,
                "tray_hint_shown": False}
        try:
            base.update(json.loads(self.settings_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        return base

    def set_app_settings(self, **changes):
        current = self.app_settings()
        current.update(changes)
        try:
            self.settings_path.write_text(json.dumps(current, indent=2), encoding="utf-8")
        except OSError:
            pass                                       # only remembers the last folder etc.; never worth an error

    # ------------------------------------------------------------------ presets (ways of organizing)
    def list_presets(self):
        out = []
        for path in sorted(PRESET_DIR.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                out.append({"key": path.stem, "name": data["name"], "description": data["description"]})
            except (OSError, ValueError, KeyError):
                continue
        order = ["standard", "by_year", "student", "office", "photographer", "embedded", "minimal"]
        out.sort(key=lambda p: (order.index(p["key"]) if p["key"] in order else len(order), p["name"]))
        return out

    def build_preset_config(self, key):
        path = PRESET_DIR / f"{key}.json"
        try:
            preset = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise BackendError(f"Unknown way of organizing: {key}")
        cfg = copy.deepcopy(organizer.DEFAULT_CONFIG)
        cfg["topics"] = {}
        cfg.update(copy.deepcopy(preset.get("config", {})))
        if "rules_replace" in preset:
            cfg["rules"] = copy.deepcopy(preset["rules_replace"])
        for name, modes in preset.get("set_subfolders", {}).items():
            for rule in cfg["rules"]:
                if rule["name"] == name:
                    rule["subfolders"] = list(modes)
        cfg["_preset"] = key
        cfg["_customized"] = False
        return cfg

    def apply_preset(self, key):
        """Switch to a ready-made way of organizing; your watched folders and own ignore list are kept."""
        try:
            current = self.load_config() if self.config_path.exists() else organizer.DEFAULT_CONFIG
        except BackendError:                                # damaged settings: starting fresh must still work
            current = organizer.DEFAULT_CONFIG
        new = self.build_preset_config(key)
        new["watch"] = list(current.get("watch", []))
        extras = [p for p in current.get("ignore_patterns", []) if p not in organizer.DEFAULT_CONFIG["ignore_patterns"]]
        new["ignore_patterns"] = list(organizer.DEFAULT_CONFIG["ignore_patterns"]) + extras
        self.save_config(new)

    def current_preset(self):
        cfg = self.load_config()
        key = cfg.get("_preset", "standard")
        names = {p["key"]: p["name"] for p in self.list_presets()}
        return names.get(key, key), bool(cfg.get("_customized"))

    def reset_to_standard(self):
        self.apply_preset("standard")

    # ------------------------------------------------------------------ my rules
    def _mark_custom(self, cfg):
        cfg["_customized"] = True

    def rule_rows(self):
        rows = []
        for i, rule in enumerate(self.load_config()["rules"]):
            what = ", ".join(rule.get("extensions", []) + rule.get("patterns", []))
            if "regex" in rule:
                what = (what + ", " if what else "") + "regex: " + rule["regex"]
            for key, label in (("min_size_mb", "from"), ("max_size_mb", "up to")):
                if key in rule:
                    what += f"  [{label} {rule[key]} MB]"
            modes = rule.get("subfolders", [])
            rows.append({"index": i, "name": rule["name"], "what": what, "dest": rule["dest"],
                         "subfolders": ", ".join(modes) if isinstance(modes, list) else str(modes),
                         "enabled": rule.get("enabled", True) is not False})
        return rows

    def get_rule(self, index):
        return copy.deepcopy(self.load_config()["rules"][index])

    @staticmethod
    def clean_rule(rule):
        """Check a rule typed in the editor and return the tidy version, or explain what is wrong."""
        name = str(rule.get("name", "")).strip()
        if not name:
            raise BackendError("Give the rule a name.")
        out = {"name": name}
        exts = [e.strip().lower() for e in (rule.get("extensions") or []) if e.strip()]
        out_exts = [e if e.startswith(".") else "." + e for e in exts]
        if out_exts:
            out["extensions"] = out_exts
        pats = [p.strip() for p in (rule.get("patterns") or []) if p.strip()]
        if pats:
            out["patterns"] = pats
        rx = str(rule.get("regex") or "").strip()
        if rx:
            try:
                re.compile(rx)
            except re.error as exc:
                raise BackendError(f"The pattern (regex) is not valid: {exc}")
            if organizer.regex_looks_slow(rx) or not organizer.regex_is_safe(rx):
                raise BackendError("That pattern (regex) can take forever on some file names and could freeze the "
                                   "program. Make it simpler (for example without repeats inside repeats).")
            out["regex"] = rx
        for key in ("min_size_mb", "max_size_mb"):
            if rule.get(key) not in (None, ""):
                try:
                    out[key] = float(rule[key])
                except (TypeError, ValueError):
                    raise BackendError("Sizes must be numbers (in MB).")
        if not any(k in out for k in ("extensions", "patterns", "regex", "min_size_mb", "max_size_mb")):
            raise BackendError("Say which files the rule is for: extensions, name patterns, a pattern or a size.")
        raw = str(rule.get("dest", "")).strip()
        if raw.startswith(("/", "\\", "~")):
            raise BackendError("The folder must be inside the folder being organized (for example  Projects/Work).")
        dest = raw.replace("\\", "/").strip("/")
        if not dest:
            raise BackendError("Say which folder the files go to.")
        norm = os.path.normpath(dest)
        if Path(dest).is_absolute() or re.match(r"^[A-Za-z]:", dest) or norm.startswith("..") or ".." in Path(norm).parts:
            raise BackendError("The folder must be inside the folder being organized (for example  Projects/Work).")
        out["dest"] = dest
        modes = [m for m in (rule.get("subfolders") or []) if m]
        bad = [m for m in modes if m not in organizer.SUBFOLDER_MODES]
        if bad:
            raise BackendError("Unknown sub-folder type: " + ", ".join(bad))
        if modes:
            out["subfolders"] = modes
        if rule.get("enabled") is False:
            out["enabled"] = False
        return out

    def add_rule(self, rule, at_top=True):
        cleaned = self.clean_rule(rule)
        cleaned["custom"] = True
        cfg = self.load_config()
        cfg["rules"].insert(0 if at_top else len(cfg["rules"]), cleaned)
        self._mark_custom(cfg)
        self.save_config(cfg)

    def update_rule(self, index, rule):
        cleaned = self.clean_rule(rule)
        cfg = self.load_config()
        old = cfg["rules"][index]
        for keep in ("custom", "sub_rules", "sub_default"):
            if keep in old:
                cleaned[keep] = old[keep]
        cfg["rules"][index] = cleaned
        self._mark_custom(cfg)
        self.save_config(cfg)

    def delete_rule(self, index):
        cfg = self.load_config()
        del cfg["rules"][index]
        self._mark_custom(cfg)
        self.save_config(cfg)

    def move_rule(self, index, delta):
        cfg = self.load_config()
        new = index + delta
        if 0 <= new < len(cfg["rules"]):
            cfg["rules"][index], cfg["rules"][new] = cfg["rules"][new], cfg["rules"][index]
            self._mark_custom(cfg)
            self.save_config(cfg)
        return max(0, min(new, len(cfg["rules"]) - 1))

    def set_rule_enabled(self, index, enabled):
        cfg = self.load_config()
        if enabled:
            cfg["rules"][index].pop("enabled", None)
        else:
            cfg["rules"][index]["enabled"] = False
        self._mark_custom(cfg)
        self.save_config(cfg)

    def where_would_go(self, filename, size_mb=0.0):
        """Where would a file with this name go? (a pretend file; nothing is touched)"""
        name = Path(str(filename).replace("\\", "/")).name.strip()
        if not name:
            raise BackendError("Type a file name, for example  holiday photo.jpg")
        cfg = self.load_config()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            probe = base / name
            probe.write_bytes(b"")
            dest, label = organizer.pick_destination(cfg, base, probe, int(size_mb * 1024 * 1024))
            if dest is None:
                return None, "stays where it is"
            return str(Path(dest).relative_to(base)).replace("\\", "/"), label

    # ------------------------------------------------------------------ topics, ignore list, watched folders, options
    def get_topics(self):
        return copy.deepcopy(self.load_config().get("topics", {}))

    def set_topics(self, topics):
        clean = {}
        for name, words in topics.items():
            name = str(name).strip()
            words = [w.strip().lower() for w in words if w.strip()]
            if name and words:
                clean[name] = words
        cfg = self.load_config()
        cfg["topics"] = clean
        self._mark_custom(cfg)
        self.save_config(cfg)

    def get_ignore(self):
        return list(self.load_config().get("ignore_patterns", []))

    def set_ignore(self, patterns):
        cfg = self.load_config()
        cfg["ignore_patterns"] = [p.strip() for p in patterns if p.strip()]
        self.save_config(cfg)

    def get_watch(self):
        return [w if isinstance(w, str) else w.get("path", "") for w in self.load_config().get("watch", [])]

    def add_watch(self, path):
        path = self.clean_folder(path)
        if not Path(path).is_dir():
            raise BackendError(f"That folder does not exist: {path}")
        cfg = self.load_config()
        if path not in self.get_watch():
            cfg.setdefault("watch", []).append(path)
            self.save_config(cfg)

    def remove_watch(self, path):
        cfg = self.load_config()
        cfg["watch"] = [w for w in cfg.get("watch", []) if (w if isinstance(w, str) else w.get("path")) != path]
        self.save_config(cfg)

    OPTION_KEYS = ("on_conflict", "min_age_seconds", "recursive", "dedupe_identical", "ignore_hidden")

    def get_options(self):
        cfg = self.load_config()
        return {k: cfg.get(k) for k in self.OPTION_KEYS}

    def set_options(self, **options):
        cfg = self.load_config()
        for key, value in options.items():
            if key not in self.OPTION_KEYS:
                raise BackendError(f"Unknown option: {key}")
            cfg[key] = value
        self.save_config(cfg)

    # ------------------------------------------------------------------ organizing
    @staticmethod
    def clean_folder(text):
        """A folder typed or pasted by a person: remove spaces and the quotes that Windows 'Copy as path' adds,
        and expand ~ and %VARIABLES% such as %USERPROFILE%."""
        s = str(text or "").strip().strip('"').strip("'").strip()
        return os.path.expandvars(os.path.expanduser(s))

    def _prepare(self, folder, include_new, recursive, force):
        self._use()
        folder = self.clean_folder(folder)
        base = Path(folder)
        if not folder or not base.is_dir():
            raise BackendError(f"Choose a folder that exists. ({folder})")
        base = base.resolve()
        cfg = self.load_config()
        cfg["source"] = str(base)
        if include_new:
            cfg["min_age_seconds"] = 0
        if recursive is not None:
            cfg["recursive"] = bool(recursive)
        try:
            organizer.validate_config(cfg)
            organizer.check_safe(base, cfg["recursive"], force)
        except SystemExit as exc:
            raise BackendError(str(exc.code), "unsafe" if "Stopped" in str(exc.code) or "Refusing" in str(exc.code) else "error")
        return cfg, base

    def run(self, folder, dry_run=True, include_new=False, recursive=None, force=False, scheduled=False):
        """Preview (dry_run=True) or really organize one folder. Returns what happened."""
        cfg, base = self._prepare(folder, include_new, recursive, force)
        result = {"folder": str(base), "dry_run": dry_run, "plan": [], "stats": {}, "lines": [], "status": "ok"}
        mode = "scheduled" if scheduled else "manual"
        organizer.STOP.clear()
        self._progress = {"moved": 0, "active": not dry_run, "folder": str(base)}

        def count(line):
            if not dry_run and PLAN_LINE.match(line) and not line.startswith(("summary", "done", "tip")):
                self._progress["moved"] += 1
        with _capturing(count) as (cap, out):
            pause = None if dry_run else organizer.get_pause()
            if pause and scheduled:
                result["status"] = "paused"
                organizer.record_run(base, {}, mode, "paused")
            else:
                guard = contextlib.nullcontext(True) if dry_run else organizer.run_lock(base)
                with guard as free:
                    if not free:
                        result["status"] = "busy"
                        organizer.record_run(base, {}, mode, "busy")
                    else:
                        try:
                            stats = organizer.organize(cfg, base, dry_run)
                        except Exception:
                            if not dry_run:
                                organizer.record_run(base, {}, mode, "error")
                            raise
                        result["stats"] = stats
                        if not dry_run:
                            organizer.record_run(base, stats, mode, "stopped" if stats.get("aborted") else "ok")
                            organizer.maybe_auto_archive(cfg, base, False)
        self._progress["active"] = False
        result["lines"] = list(cap.lines)
        for line in cap.lines:
            m = PLAN_LINE.match(line)
            if m and not line.startswith(("summary", "done", "tip")):
                try:
                    rel = os.path.relpath(m.group(2), base)
                except ValueError:
                    rel = m.group(2)
                result["plan"].append({"name": m.group(1), "dest": m.group(2), "rule": m.group(3),
                                       "rel": m.group(2) if rel.startswith("..") else rel})
        return result

    def scan(self, folder, include_new=False, recursive=None, force=False):
        """Look at a folder and report what Organizer WOULD do - grouped, with sizes and the reasons things
        are left alone. Nothing is moved."""
        result = self.run(folder, dry_run=True, include_new=include_new, recursive=recursive, force=force)
        base = Path(result["folder"])
        stats = result["stats"]
        groups, total_bytes = {}, 0
        for entry in stats.get("plan", []):
            src, dest = Path(entry["src"]), Path(entry["dest"])
            try:
                rel = dest.relative_to(base)
            except ValueError:
                rel = dest
            top = rel.parts[0] if rel.parts else "."
            size = entry.get("size")
            total_bytes += size or 0
            try:
                came_from = src.parent.relative_to(base)
            except ValueError:
                came_from = src.parent
            group = groups.setdefault(top, {"name": top, "count": 0, "bytes": 0, "items": []})
            group["count"] += 1
            group["bytes"] += size or 0
            group["items"].append({"name": src.name + ("/" if entry.get("kind") == "folder" else ""),
                                   "to": str(rel.parent).replace("\\", "/"), "rule": entry.get("rule", ""),
                                   "size": size, "from": str(came_from).replace("\\", "/")})
        by_reason = {}
        for name, reason in stats.get("skipped_detail", []):
            by_reason.setdefault(reason, []).append(name)
        counts = stats.get("skip_counts", {})
        skipped = [{"reason": reason, "count": counts.get(reason, len(names)), "names": names[:200]}
                   for reason, names in by_reason.items()]
        for reason, count in counts.items():                         # reasons beyond the detail cap still count
            if reason not in by_reason:
                skipped.append({"reason": reason, "count": count, "names": []})
        skipped.sort(key=lambda s: -s["count"])
        will_move = len(stats.get("plan", []))
        return {"folder": str(base), "status": result["status"], "will_move": will_move,
                "will_stay": int(stats.get("skipped", 0)), "bytes": total_bytes,
                "groups": sorted(groups.values(), key=lambda g: (-g["count"], g["name"])),
                "skipped": skipped, "plan": result["plan"], "lines": result["lines"],
                "too_new": sum(s["count"] for s in skipped if s["reason"].startswith("too new"))}

    def request_stop(self):
        """Ask the running organize to stop after the current file (what was moved can still be undone)."""
        organizer.STOP.set()

    def progress(self):
        """How many files the current run has moved so far."""
        return dict(getattr(self, "_progress", {"moved": 0, "active": False, "folder": ""}))

    def run_all(self, dry_run=False, scheduled=False):
        out = []
        for folder in self.get_watch():
            try:
                out.append((folder, self.run(folder, dry_run=dry_run, scheduled=scheduled)))
            except BackendError as exc:
                out.append((folder, {"status": "error", "error": str(exc), "stats": {}, "plan": [], "lines": []}))
        return out

    # ------------------------------------------------------------------ history and undo
    def _base(self, folder):
        self._use()
        folder = self.clean_folder(folder)
        base = Path(folder)
        if not folder or not base.is_dir():
            raise BackendError(f"Choose a folder that exists. ({folder})")
        return base.resolve()

    def history(self, folder):
        _, entries = organizer.read_history(self._base(folder))
        runs = {}
        for e in entries:
            runs.setdefault(e["run"], []).append(e)
        out = []
        for run_id, items in runs.items():
            out.append({"run": run_id, "time": items[0].get("time", "?").replace("T", " ")[:16], "count": len(items),
                        "examples": ", ".join(Path(i["dst"]).name for i in items[:3])})
        return list(reversed(out))

    def history_items(self, folder, run_id):
        _, entries = organizer.read_history(self._base(folder))
        return [{"name": Path(e["dst"]).name, "from": str(Path(e["src"]).parent), "to": str(Path(e["dst"]).parent)}
                for e in entries if e["run"] == run_id]

    def undo(self, folder, run_id=None):
        base = self._base(folder)
        with _capturing() as (cap, _out):
            organizer.undo_run(base, dry_run=False, run_id=run_id)
        return cap.lines

    def restore(self, folder, names):
        base = self._base(folder)
        with _capturing() as (cap, _out):
            organizer.restore_files(base, list(names), dry_run=False)
        return cap.lines

    # ------------------------------------------------------------------ dashboard
    def health_text(self):
        self._use()
        with _capturing() as (_cap, out):
            code = organizer.run_doctor(self.load_config(), full=True)
        return out.getvalue(), code

    def space_text(self, folder):
        base = self._base(folder)
        with _capturing() as (_cap, out):
            organizer.space_report(self.load_config(), base)
        return out.getvalue()

    def duplicates_text(self, folder):
        base = self._base(folder)
        with _capturing() as (cap, out):
            organizer.find_duplicates(self.load_config(), base, set_aside=False, dry_run=False, assume_yes=True)
        return out.getvalue() + "\n".join(cap.lines)

    def set_aside_duplicates(self, folder):
        base = self._base(folder)
        with _capturing() as (cap, out):
            organizer.find_duplicates(self.load_config(), base, set_aside=True, dry_run=False, assume_yes=True)
        return out.getvalue() + "\n".join(cap.lines)

    def recent_runs(self, limit=15):
        self._use()
        return list(reversed(organizer.read_ledger()))[:limit]

    def pause_status(self):
        self._use()
        pause = organizer.get_pause()
        return None if not pause else organizer.describe_pause(pause)

    def snooze(self, text):
        self._use()
        with _capturing() as (_cap, out):
            try:
                organizer.do_snooze(text)
            except SystemExit as exc:
                raise BackendError(str(exc.code))
        return out.getvalue().strip()

    def resume(self):
        self._use()
        with _capturing() as (_cap, out):
            organizer.do_resume()
        return out.getvalue().strip()

    # ------------------------------------------------------------------ share settings between people / PCs
    def export_settings(self, path):
        cfg = self.load_config()
        for key in ("watch", "source"):
            cfg.pop(key, None)
        Path(path).write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    def import_settings(self, path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise BackendError(f"That file could not be read as Organizer settings ({exc}).")
        if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
            raise BackendError("That file does not look like Organizer settings (no rules found).")
        current = self.load_config()
        new = copy.deepcopy(organizer.DEFAULT_CONFIG)
        new.update(data)
        new["watch"] = list(current.get("watch", []))
        new.pop("source", None)
        new["_customized"] = True
        self.save_config(new)

    # ------------------------------------------------------------------ start with Windows
    @staticmethod
    def startup_dir():
        if not sys.platform.startswith("win"):
            return None
        return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"

    def _startup_file(self, startup_dir=None):
        folder = Path(startup_dir) if startup_dir else self.startup_dir()
        return folder / "Organizer Tray.vbs" if folder else None

    def startup_enabled(self, startup_dir=None):
        f = self._startup_file(startup_dir)
        return bool(f and f.exists())

    def set_startup(self, enabled, startup_dir=None):
        f = self._startup_file(startup_dir)
        if f is None:
            raise BackendError("Starting with Windows only works on Windows.")
        if not enabled:
            f.unlink(missing_ok=True)
            return
        if getattr(sys, "frozen", False):
            command = f'"{sys.executable}" --tray'
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = pyw if pyw.exists() else Path(sys.executable)
            command = f'"{exe}" "{APP_DIR / "organizer_app.py"}" --tray'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('Set sh = CreateObject("WScript.Shell")\r\nsh.Run "' + command.replace('"', '""') + '", 0, False\r\n',
                     encoding="utf-8")

    # ------------------------------------------------------------------ home screen
    def _moved_this_week(self):
        """Files moved in the last 7 days and still moved: counted from the undo history, so an undone run
        no longer counts."""
        self._use()
        folder, total, cutoff = organizer.history_dir(), 0, time.time() - 7 * 86400
        if folder is None:
            return 0
        for path in folder.glob("*.jsonl"):
            if path.name == "runs.jsonl":
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    entry = json.loads(line)
                    if datetime.fromisoformat(str(entry.get("time", ""))).timestamp() >= cutoff:
                        total += 1
                except (ValueError, TypeError, AttributeError):
                    continue
        return total

    def home_summary(self):
        """Everything the Home screen shows at a glance."""
        try:
            watched, preset = self.get_watch(), self.current_preset()
        except BackendError:
            watched, preset = [], ("(settings need attention)", False)
        runs = self.recent_runs(300)
        moved_week = self._moved_this_week()
        status = self.setup_status()
        return {"watched": len(watched), "preset": preset[0], "customized": preset[1], "last": runs[0] if runs else None,
                "moved_week": moved_week, "paused": self.pause_status(), "task": status["task"],
                "windows": status["windows"], "auto_in_app": bool(self.app_settings().get("auto_enabled"))}

    # ------------------------------------------------------------------ setup and repair (no black console needed)
    @staticmethod
    def _on_windows():
        return sys.platform.startswith("win")

    @staticmethod
    def _setup_module():
        import setup_windows
        return setup_windows

    def setup_status(self):
        out = {"windows": self._on_windows(), "task": None, "menu": None, "minutes": 30, "watch": []}
        try:
            cfg = self.load_config()
            out["minutes"] = int(cfg.get("schedule_minutes", 30))
            out["watch"] = self.get_watch()
        except (BackendError, TypeError, ValueError):
            pass
        if out["windows"]:
            try:
                module = self._setup_module()
                out["task"], out["menu"] = bool(module.task_exists()), bool(module.menu_installed())
            except Exception:
                pass
        return out

    def install_background(self, minutes):
        """Turn on automatic tidying of the watched folders with Windows Task Scheduler."""
        if not self._on_windows():
            raise BackendError("Background tidying uses Windows Task Scheduler, so it can only be set up on Windows. "
                               "(While the app is open, 'Keep my watched folders tidy' in Settings works everywhere.)")
        try:
            minutes = int(str(minutes).strip())
        except ValueError:
            raise BackendError("How often? Type a whole number of minutes between 5 and 1440.")
        if not 5 <= minutes <= 1440:
            raise BackendError("How often? Type a whole number of minutes between 5 and 1440.")
        if not self.get_watch():
            raise BackendError("Add at least one watched folder first (My Rules, then Watched folders).")
        cfg = self.load_config()
        cfg["schedule_minutes"] = minutes
        self.save_config(cfg)
        ok, message = self._setup_module().create_task(minutes)
        if not ok:
            raise BackendError("Windows could not create the task: " + str(message))
        return message

    def remove_background(self):
        if not self._on_windows():
            raise BackendError("Background tidying uses Windows Task Scheduler, which only exists on Windows.")
        return bool(self._setup_module().delete_task())

    def install_menu(self):
        if not self._on_windows():
            raise BackendError("The right-click menu is a Windows feature.")
        try:
            self._setup_module().add_menu()
        except OSError as exc:
            raise BackendError(f"The right-click menu could not be added: {exc}")

    def remove_menu(self):
        if not self._on_windows():
            raise BackendError("The right-click menu is a Windows feature.")
        return bool(self._setup_module().remove_menu())

    def repair(self, fix=False):
        """Run the repair tool inside the app. Returns (text, exit code). fix=False only looks."""
        import importlib
        old_home = os.environ.get("ORGANIZER_HOME")
        os.environ["ORGANIZER_HOME"] = str(self.data_dir)
        try:
            import repair
            importlib.reload(repair)                    # it works out its folders when it is loaded
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                try:
                    code = repair.main(["--fix", "--yes"] if fix else ["--check"])
                except SystemExit as exc:
                    code = exc.code
            return buf.getvalue(), (code or 0)
        finally:
            if old_home is None:
                os.environ.pop("ORGANIZER_HOME", None)
            else:
                os.environ["ORGANIZER_HOME"] = old_home

    def support_report(self):
        """Write a report (to send when asking for help) and return where it is."""
        import importlib
        old_home = os.environ.get("ORGANIZER_HOME")
        os.environ["ORGANIZER_HOME"] = str(self.data_dir)
        try:
            import repair
            importlib.reload(repair)
            with contextlib.redirect_stdout(io.StringIO()):
                try:
                    repair.main(["--report"])
                except SystemExit:
                    pass
            return self.data_dir / "Organizer-report.txt"
        finally:
            if old_home is None:
                os.environ.pop("ORGANIZER_HOME", None)
            else:
                os.environ["ORGANIZER_HOME"] = old_home

    @staticmethod
    def shortcut_script(link, target, arguments, workdir):
        """The tiny Windows script that creates a shortcut (kept separate so it can be checked)."""
        def q(text):
            return str(text).replace('"', '""')
        return ('Set shell = CreateObject("WScript.Shell")\r\n'
                f'Set link = shell.CreateShortcut("{q(link)}")\r\n'
                f'link.TargetPath = "{q(target)}"\r\n'
                f'link.Arguments = "{q(arguments)}"\r\n'
                f'link.WorkingDirectory = "{q(workdir)}"\r\n'
                'link.Description = "Organizer"\r\n'
                'link.Save\r\n')

    def create_desktop_shortcut(self, desktop=None, runner=None):
        if not self._on_windows() and desktop is None:
            raise BackendError("Desktop shortcuts are created on Windows only.")
        desktop = Path(desktop) if desktop else Path(os.environ.get("USERPROFILE") or Path.home()) / "Desktop"
        link = desktop / "Organizer.lnk"
        if getattr(sys, "frozen", False):
            target, arguments = sys.executable, ""
        else:
            pyw = Path(sys.executable).with_name("pythonw.exe")
            target = str(pyw if pyw.exists() else sys.executable)
            arguments = f'"{APP_DIR / "organizer_app.py"}"'
        script = self.shortcut_script(link, target, arguments, APP_DIR)
        desktop.mkdir(parents=True, exist_ok=True)
        vbs = Path(tempfile.gettempdir()) / "organizer_make_shortcut.vbs"
        vbs.write_text(script, encoding="utf-16")
        try:
            done = (runner or subprocess.run)(["cscript", "//nologo", str(vbs)], capture_output=True, text=True)
            if getattr(done, "returncode", 0) != 0:
                raise BackendError("Windows could not create the shortcut: " + str(getattr(done, "stderr", "")).strip())
        except OSError as exc:
            raise BackendError(f"Windows could not create the shortcut: {exc}")
        finally:
            vbs.unlink(missing_ok=True)
        return link
