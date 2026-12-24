# SeismoVerse

A Windows desktop application (Python, PySide6) that receives, shows, records and shares live seismic
data from SeedLink, Güralp GCF and Kelunji Gecko instruments. The people who use it are not programmers.
The code still uses the old name in places: repository and package `seiszone`, installer script
`SeisZone.iss`.

## Start of every session
- Read `memory.md` (status, standing rules). `plan.md` holds the goals and the contract of every module:
  read the section of a module before changing it, and update it when the contract changes.
- How the parts fit together: `docs/architecture.md`. Which tools to use when: `docs/toolkit.md`.
- After each piece of work, add a dated entry at the top of `docs/history.md`, and update `memory.md` /
  `plan.md` if the status or a contract changed.

## Commands
Run from this folder, in Git Bash. Always use the project's own Python (3.14) in `.venv`.

| Task | Command |
|---|---|
| Set up | `uv venv --python 3.14 .venv`, then `uv pip install --python .venv/Scripts/python.exe -r requirements-dev.txt` |
| Run | `.venv/Scripts/python.exe run_seiszone.py` (uses the real settings; see "Trying things out") |
| Test one area | `.venv/Scripts/python.exe -m pytest tests/test_hub.py -q` |
| Test everything | the loop below: one process per file |
| Build all installers | `.venv/Scripts/python.exe installer/build.py` (about 5 min, into `build/dist`) |
| Build the program folder only | `.venv/Scripts/python.exe installer/build.py --edition main --no-installer` |
| Check a release | `.venv/Scripts/python.exe installer/publish.py --dry-run` |
| Rebuild the manual | see `tools/manual/README.md` |

Set up from inside the Claude desktop app: first set `UV_PYTHON_INSTALL_DIR` to a permanent folder outside
AppData. Without it `uv` cannot install Python 3.14 there.

```bash
for f in tests/test_*.py; do
  .venv/Scripts/python.exe -m pytest "$f" -q --deselect tests/test_ui_shell.py::test_single_instance_helpers || echo "FAILED $f"
done
```

`test_single_instance_helpers` is left out because it can crash Qt while closing on some PCs, which
would hide the results of the tests after it. Don't run the tests during a build: the build puts an
edition file into the source folder for a while.

## Layout
- `src/seiszone/`: the program. `core/` is the engine (no Qt), `ui/` the windows.
- `tests/`: pytest, with real captured data in `tests/data/`.
- `installer/`: `build.py`, `publish.py`, the Inno Setup script.
- `tools/`: icon, profiling and survey scripts; `tools/manual/` makes the user manual.
- `docs/`: user guide, manual, architecture, history; `docs/reports/` for write-ups.
- `assets/`: the icon. `build/`: build output, not in git.
- `archive/`: old or removed files.

## Rules
**The user's data**
- Recording starts and stops only when the user says so. The program never deletes recordings or exports;
  a nearly full disk only gives a warning. (The SeedLink server's disk buffer is a cache: it drops packets
  older than the number of days in the settings.)
- The program runs as a normal user. Only the installer needs administrator rights, and the user runs
  installers, not Claude.

**Code**
- `core/` must not import Qt. The engine runs in its own thread: from the UI, use only the methods that
  `plan.md` calls thread-safe.
- Adding an instrument needs only its IP address and port.
- Every window must fit every screen. Add each new window to `tests/test_screen_fit.py`.
- Text in the program is plain language, without jargon.
- PySide6 stays on 6.12.x, the last Qt that runs on Windows 10.
- Never name a third-party viewer or the owner's other business in the program or docs. Never decompile
  another program; use only published specifications and captured data.

**Releases**
- Versions only go up. Raise the number in `src/seiszone/__init__.py`, `installer/version_info.txt` and
  `installer/SeisZone.iss`, and add the entry in `src/seiszone/whats_new.py`.
- One release carries the installer of every edition (`src/seiszone/edition.py`).
- Commit, push and publish only when the user asks for it.

**Safety**
- This repository is public. Keep client names, business arrangements, site settings and passwords out.
- The release signing key lives outside the repository. Never commit, upload or print it.
- Never delete project files. Move them to `archive/<YYYY-MM-DD>-<what>/`.
- Many files here have Windows line endings (CRLF). Keep them: `sed -i` in Git Bash changes them to LF.

## Trying things out
- To run without touching the real settings and recordings, set `SEISZONE_HOME` to an empty folder first.
- Don't connect to real instruments unless the user asks. The tests use only fake servers on this PC.
