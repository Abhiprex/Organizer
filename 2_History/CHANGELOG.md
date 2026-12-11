# Organizer - update history (what changed in each version)

| Version | What was added |
|---|---|
| 1.0 | Core sorting by type/name/size, sub-folders, Documents folder with per-type sub-folders, ignore list, dry-run, undo, safety stops, log |
| 2.0 | Windows scheduled task (runs on battery), right-click menu, topic folders (RTOS, IoT, ARM, RISC-V, Resume), install/uninstall bats |
| 2.1 | folders.bat menu: own folders for specific files, switch folders off/on, "where would this file go" check, config backups |
| 2.2 | --history, --undo RUN_ID, --restore FILE, duplicate detection (+ set aside), right-click Undo / Find duplicates |
| 2.3 | Loose FOLDERS organized, several watched folders (--all), --suggest, recursive mode keeps projects whole |
| 2.4 | --doctor/--status, pause (--snooze/--resume), run interval choice, --space report, --archive-old |
| 2.5 | repair.bat / repair.py, Notepad (BOM) settings load, clear message for damaged settings |
| 2.6 | Unknown file types go to Other/<EXT> automatically; odd and reserved Windows names stay loose |
| 2.7 | Stress-test hardening: file named like a destination folder, error-flood limiter, undo records saved after EVERY move |
| 2.7.1 | Fixes for 20 problems found by 450+ extra tests: crash lock freed, undo saved BEFORE each move, slow-regex guard, future dates, long-name clashes, odd file names in the log, vanished files, permission messages, damaged history warning, ~$ temp files, Makefile, many new file types + Firmware folder, rules without a dot, rule destinations kept inside the folder, read-only Organizer folder message, undo/--clean-empty tidy empty folders, logging never fatal |
| 2.8 | Desktop app (app.bat): window with Organize / History / My Rules / Dashboard / Settings tabs, tray icon (optional pystray + pillow), 7 ready-made ways of organizing (presets), per-user settings and history in %APPDATA%\Organizer, export / import of settings, start with Windows, background tidying, build_exe.bat to make Organizer.exe. One shared per-user setup: the app, the command line, folders.bat, repair and the scheduled task use the same settings, pause switch and undo history (old history is copied over once; portable.txt keeps the old layout). selftest.bat + startup_error.txt, one-copy check, high-DPI text. Engine otherwise unchanged |
| 2.8.1 | Fixes found by four heavy test rounds, random-damage tests and a code review: Organizer can no longer organize its own program folder (an empty -s name used to mean 'this folder' and moved the program's own files; now refused, even with --force); a slow pattern (regex) is stopped in the window's background threads too; a wrong value in a hand-edited settings file gives a clear message instead of a crash screen (every setting is type-checked), and the window opens and offers a one-click reset; damaged history / ledger / pause files never crash it; only one copy of the app can start (atomic lock); folder paths pasted with quotes or %VARIABLES% work; one failing background job cannot freeze the window; no double runs; lists show at most 3000 rows; read-only self-test; proper welcome window |
| 2.9 | A complete graphical interface (new feature): Home screen (automatic tidying, last run, files moved this week, big buttons); Setup and Repair tab (turn background tidying on/off with the run interval, add/remove the right-click menu, desktop shortcut, check / fix problems, support report) so install.bat, doctor.bat and repair.bat are no longer needed; Stop button and live progress during a run (safe: what was moved can be undone); launchers that never show a black console (Organizer.vbs, Organizer.pyw, app.bat); roomier look |
| 3.0 | Scan (new feature): a report-only overview of what WOULD be organized - summary with sizes, files grouped by destination, a 'Not touched' section with the reasons, and the full file list; nothing is moved or recorded. Fixes from your first real run on Windows: tabs that were cut off now scroll, the watched-folder drop-down is filled on every tab, 'files moved this week' no longer counts undone runs, destinations are shown relative to the folder, taller window |

Naming rule: small fixes and edits = 2.8.1, 2.8.2 ...; a whole new feature = 2.9, 3.0 ...

Rule for every release: bump the version in ALL .py files and the README, keep .bat and README in CRLF,
run the regression + test suites, package as Organizer_X.Y.zip.
