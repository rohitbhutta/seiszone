"""One-command build of SeismoVerse (APP_NAME; SeisZone until 1.9.0): icon -> PyInstaller
(build/dist/SeismoVerse) -> SeismoVerseSetup.exe, once for every edition (2.7.5,
seiszone/edition.py): SeismoVerseSetup.exe (main) and SeismoVerseSetup-Arnab.exe, about 5 min.

    python installer/build.py                  everything (every edition)
    python installer/build.py --edition arnab  only one edition's installer
    python installer/build.py --edition main --no-installer
                                               only the program folder build/dist/SeismoVerse
    python installer/build.py --clean          start from an empty PyInstaller work folder

Each edition: its key is written into src/seiszone/_build_edition.py (git-ignored) so it is
inside the program archive, the program is built and must answer --version with that edition's
line (edition.version_line; build/work/version_check_<key>.txt, which publish.py checks), the
installer is compiled, and the module is removed again - also when the build fails.

Steps:
  0. Checks: the version files carry seiszone.VERSION, and PySide6 / Qt is 6.12.x (the last Qt
     that runs on Windows 10; requirements.txt pins it too).
  0b. For each edition: build/work/version_info_<key>.txt (the exe's properties with the edition's
     copyright) and build/work/open_source_licences.txt (Help > Open-source licences).
  1. tools/make_icon.py draws assets/seiszone.ico and .png (so exe and installer match the app).
  2. PyInstaller, one folder, windowed, name SeismoVerse, entry installer/seiszone_launcher.py.
     All SeisZone modules are listed as hidden imports (some are imported only when a window or
     option is used); pyqtgraph's PySide6 UI templates and data files are collected explicitly
     because pyqtgraph imports them by name at run time. ObsPy and other large packages that
     are only used by the tests are excluded.
  3. Inno Setup 6 (ISCC.exe) compiles installer/SeisZone.iss -> build/dist/SeismoVerseSetup.exe.

Nothing outside build/ is changed except the two icon files (and the edition module while an
edition is built); build/screens and older setup files stay where they are.
"""

import argparse
import glob
import hashlib
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
BUILD = os.path.join(ROOT, "build")
WORK = os.path.join(BUILD, "work")
DIST = os.path.join(BUILD, "dist")

sys.path.insert(0, SRC)
from seiszone import APP_NAME, VERSION, edition  # noqa: E402

APP_DIR = os.path.join(DIST, APP_NAME)
EXE = os.path.join(APP_DIR, f"{APP_NAME}.exe")
ISS = os.path.join(ROOT, "installer", "SeisZone.iss")     # (file name kept from before the rename)
VERSION_FILE = os.path.join(ROOT, "installer", "version_info.txt")
LICENCES = os.path.join(ROOT, "installer", "licences")      # texts that no installed package brings
LAUNCHER = os.path.join(ROOT, "installer", "seiszone_launcher.py")
ICON = os.path.join(ROOT, "assets", "seiszone.ico")
EDITION_MODULE = os.path.join(SRC, "seiszone", edition.BUILD_MODULE + ".py")


def setup_path(e):
    """build/dist/SeismoVerseSetup.exe, build/dist/SeismoVerseSetup-Arnab.exe ..."""
    return os.path.join(DIST, edition.setup_asset(e))


def version_check_path(e):
    """The built program's answer to --version (publish.py checks it too)."""
    return os.path.join(WORK, f"version_check_{e.key}.txt")

EXCLUDES = ("obspy", "matplotlib", "tkinter", "PyQt5", "PyQt6", "PySide2", "IPython", "pytest",
            "pyqtgraph.examples")


class BuildError(Exception):
    pass


def run(cmd, **kw):
    print(">", " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    rc = subprocess.call(cmd, cwd=ROOT, **kw)
    if rc != 0:
        raise BuildError(f"{os.path.basename(cmd[0])} failed with exit code {rc}")


NO_OWNER_COPYRIGHT = "SeismoVerse"       # what the files of an edition without an owner carry


def write_version_file(e):
    """build/work/version_info_<key>.txt: installer/version_info.txt with this edition's copyright."""
    with open(VERSION_FILE, encoding="utf-8") as fh:
        text = fh.read()
    old = f"StringStruct('LegalCopyright', '{NO_OWNER_COPYRIGHT}')"
    if text.count(old) != 1:
        raise BuildError(f"{VERSION_FILE} has no line {old}")
    new = f"StringStruct('LegalCopyright', {edition.copyright_line(e) or NO_OWNER_COPYRIGHT!r})"
    path = os.path.join(WORK, f"version_info_{e.key}.txt")
    os.makedirs(WORK, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new))
    return path


# the packages whose files PyInstaller packs into the program, each with its own licence (Qt's is below)
LICENSED_PACKAGES = ("numpy", "scipy", "pyqtgraph", "colorama", "charset-normalizer", "typing_extensions")


def write_licences():
    """build/work/open_source_licences.txt, installed as docs/open_source_licences.txt: the licence of
    every open-source part in the program. Qt's (GNU LGPL version 3) must come with every copy,
    together with the GPL it builds on and the place where Qt's source code is."""
    from importlib import metadata
    from PySide6 import QtCore

    def read(path):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()

    parts = [(f"Qt {QtCore.qVersion()} and PySide6 {metadata.version('PySide6')}", (
        "Copyright (C) The Qt Company Ltd. and other contributors.\n"
        f"{APP_NAME} uses Qt, and Qt for Python (PySide6 and shiboken6), under the GNU Lesser General Public "
        "License (LGPL) version 3,\nunchanged and as separate files (PySide6 and shiboken6 in the program folder), "
        "so they can be replaced by another build of the same version.\n"
        "Source code: https://download.qt.io/ (official_releases). Parts of others inside Qt: "
        "https://doc.qt.io/qt-6/licenses-used-in-qt.html\n\n"
        + read(os.path.join(LICENCES, "LGPL-3.0.txt")) + "\n\n" + read(os.path.join(LICENCES, "GPL-3.0.txt"))))]
    python = "%d.%d.%d" % sys.version_info[:3]
    parts.append((f"Python {python}", "https://docs.python.org/3/license.html\n\n"
                  + read(os.path.join(sys.base_prefix, "LICENSE.txt"))))
    parts.append(("OpenSSL (part of Python)", "Copyright (C) The OpenSSL Project Authors. Apache License 2.0\n\n"
                  + read(os.path.join(LICENCES, "Apache-2.0.txt"))))
    for name in LICENSED_PACKAGES:
        dist = metadata.distribution(name)
        files = [f for f in dist.files or () if ".dist-info" in f.parts[0] and "LICEN" in f.name.upper()]
        if not files:
            raise BuildError(f"{name} {dist.version} brings no licence text")
        parts.append((f"{name} {dist.version}", "\n\n".join(read(f.locate()) for f in sorted(files, key=str))))
    line = "=" * 100
    text = (f"Open-source parts of {APP_NAME} {VERSION}\n\n"
            f"{APP_NAME} is made with the parts below. Each one belongs to its own authors and keeps its own licence;\n"
            f"the copyright of {APP_NAME} covers only {APP_NAME} itself.\n\n"
            + "\n".join(f"  - {title}" for title, _ in parts) + "\n")
    for title, body in parts:
        text += f"\n\n{line}\n{title}\n{line}\n\n{body}\n"
    path = os.path.join(WORK, "open_source_licences.txt")
    os.makedirs(WORK, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


# Qt modules that are only under the GPL (doc.qt.io/qt-6/licensing.html), as they appear in file names
GPL_ONLY_QT = ("virtualkeyboard", "canvaspainter", "coap", "graphs", "grpc", "httpserver", "lottie", "mqtt",
               "networkauth", "qmlcompiler", "quick3d", "quicktimeline", "waylandcompositor")


def drop_gpl_only_parts(folder):
    """Takes Qt's on-screen keyboard out of the built program: PyInstaller packs it as an input plugin,
    SeismoVerse does not use it, and it is only under the GPL. BuildError when another such part is there."""
    for path in glob.glob(os.path.join(folder, "**", "*.dll"), recursive=True):
        name = os.path.basename(path)
        found = [part for part in GPL_ONLY_QT if name.lower().startswith("qt") and part in name.lower()]
        if found == ["virtualkeyboard"]:
            os.remove(path)
            print(f"left out (GPL only, not used): {name}")
        elif found:
            raise BuildError(f"{name} is only under the GPL: leave it out of the program")


def check_version():
    """The exe's file version and the installer must show seiszone.VERSION."""
    with open(VERSION_FILE, encoding="utf-8") as fh:
        text = fh.read()
    nums = [int(x) for x in VERSION.split(".")] + [0] * 4
    tup = "(%d, %d, %d, %d)" % tuple(nums[:4])
    if f"'FileVersion', '{VERSION}'" not in text or f"filevers={tup}" not in text:
        raise BuildError(f"{VERSION_FILE} does not carry version {VERSION} - update it first")


QT_SERIES = "6.12"   # Qt 6.12 (long-term support) is the last Qt that runs on Windows 10: stay on it


def check_qt(pyside_version=None, qt_version=None):
    """Build only with PySide6 / Qt 6.12.x (requirements.txt pins it too): a build with a newer Qt
    would no longer start on Windows 10 PCs. The versions can be given for the tests."""
    if pyside_version is None or qt_version is None:
        import PySide6
        from PySide6 import QtCore
        pyside_version, qt_version = PySide6.__version__, QtCore.qVersion()
    for name, ver in (("PySide6", pyside_version), ("Qt", qt_version)):
        if ver.split(".")[:2] != QT_SERIES.split("."):
            raise BuildError(f"{name} {ver} is installed, but {APP_NAME} is built with {QT_SERIES}.x only "
                             f"(the last Qt for Windows 10): pip install \"PySide6>={QT_SERIES},<6.13\"")


def seiszone_modules():
    """Every module of the seiszone package, e.g. seiszone.core.recorder, seiszone.ui.app."""
    mods = []
    for pkg in ("seiszone", "seiszone.core", "seiszone.ui"):
        folder = os.path.join(SRC, *pkg.split("."))
        mods.append(pkg)
        for path in sorted(glob.glob(os.path.join(folder, "*.py"))):
            name = os.path.splitext(os.path.basename(path))[0]
            if not name.startswith("__"):
                mods.append(f"{pkg}.{name}")
    return mods


def pyqtgraph_templates():
    """pyqtgraph's UI templates (plot / axis context menus, export dialog). pyqtgraph imports them
    by name at run time, so PyInstaller's analysis cannot see them. Newer versions have one
    `*Template_generic` module, older ones one per Qt binding: take generic + PySide6."""
    import pyqtgraph
    base = os.path.dirname(pyqtgraph.__file__)
    other_bindings = ("_pyqt5", "_pyqt6", "_pyside2")
    mods = []
    for path in glob.glob(os.path.join(base, "**", "*emplate*.py"), recursive=True):
        rel = os.path.relpath(os.path.splitext(path)[0], os.path.dirname(base))
        if "examples" not in rel.split(os.sep) and not rel.endswith(other_bindings):
            mods.append(rel.replace(os.sep, "."))
    return sorted(mods)


def write_edition_module(e):
    with open(EDITION_MODULE, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f'"""Written by installer/build.py for the build of one edition; removed after it."""\n'
                 f'EDITION = "{e.key}"\n')


def remove_edition_module():
    if os.path.exists(EDITION_MODULE):
        os.remove(EDITION_MODULE)


def check_answer(e, answer):
    """BuildError unless the built program's --version answer is this edition's line."""
    lines = answer.strip().splitlines()
    if not lines or lines[0].strip() != edition.version_line(e):
        raise BuildError(f"{EXE} --version answered {answer!r}, not {edition.version_line(e)!r}")


def build_edition(e, clean, with_installer):
    """Program (and installer) of one edition; the installer's path, or None without one. The
    installer's SHA-256 is added to the edition's version check: publish.py signs only the
    installer this build made (not one compiled by hand around another edition's program)."""
    write_edition_module(e)
    try:
        pyinstaller(clean, e)
        print(f"program folder ({e.key} edition): {APP_DIR}")
        if not with_installer:
            return None
        setup = installer(e)
        with open(version_check_path(e), "a", encoding="ascii") as fh:
            fh.write(f"installer sha256 {sha256_of(setup)}\n")
        return setup
    finally:
        remove_edition_module()


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def pyinstaller(clean, e):
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        raise BuildError("PyInstaller is missing: python -m pip install -r requirements-dev.txt") from None
    # --specpath build: PyInstaller reads relative paths from the spec folder, so all are absolute
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
           "--name", APP_NAME, "--icon", ICON, "--version-file", write_version_file(e),
           "--paths", SRC, "--workpath", WORK, "--distpath", DIST, "--specpath", BUILD, "--noupx",
           "--add-data", f"{os.path.join(ROOT, 'assets')}{os.pathsep}assets",
           "--add-data", f"{os.path.join(ROOT, 'docs', 'user_guide.md')}{os.pathsep}docs",
           "--add-data", f"{write_licences()}{os.pathsep}docs",
           "--collect-data", "pyqtgraph"]
    if clean:
        cmd.append("--clean")
    for mod in seiszone_modules() + pyqtgraph_templates():
        cmd += ["--hidden-import", mod]
    for mod in EXCLUDES:
        cmd += ["--exclude-module", mod]
    cmd.append(LAUNCHER)
    run(cmd)
    if not os.path.isfile(EXE):
        raise BuildError(f"PyInstaller finished but {EXE} is missing")
    drop_gpl_only_parts(APP_DIR)
    # the exe must at least start and run its command line (catches a missing hidden import);
    # it has no console, so the answer comes back through --output
    out = version_check_path(e)
    if os.path.exists(out):
        os.remove(out)              # an answer from an earlier build never counts
    run([EXE, "--version", "--output", out], timeout=120)
    with open(out, encoding="utf-8") as fh:
        check_answer(e, fh.read())


def find_iscc():
    candidates = [os.environ.get("ISCC", "")]
    for env in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env)
        if base:
            sub = ("Programs", "Inno Setup 6") if env == "LOCALAPPDATA" else ("Inno Setup 6",)
            candidates.append(os.path.join(base, *sub, "ISCC.exe"))
    candidates.append(shutil.which("ISCC") or "")
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    raise BuildError("Inno Setup 6 (ISCC.exe) not found - install it from jrsoftware.org, "
                     "set ISCC=<path to ISCC.exe>, or use --no-installer")


def installer(e):
    started = time.time()
    setup = setup_path(e)
    run([find_iscc(), "/Q", f"/DAppVer={VERSION}", f"/DSetupName={os.path.splitext(edition.setup_asset(e))[0]}",
         f"/DCopyright={edition.copyright_line(e) or NO_OWNER_COPYRIGHT}", ISS])
    if not os.path.isfile(setup) or os.path.getmtime(setup) < started - 2:
        raise BuildError(f"Inno Setup finished but {setup} was not written")
    return setup


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--edition", choices=["all"] + list(edition.EDITIONS), default="all",
                   help="build every edition (default) or only this one")
    p.add_argument("--no-installer", action="store_true",
                   help=f"build only build/dist/{APP_NAME} (of one --edition)")
    p.add_argument("--clean", action="store_true",
                   help="empty the PyInstaller work folder and cache before building")
    args = p.parse_args(argv)
    if args.no_installer and args.edition == "all":
        print("--no-installer builds one program folder: choose its --edition (main, arnab, ...)", file=sys.stderr)
        return 2
    chosen = list(edition.EDITIONS.values()) if args.edition == "all" else [edition.EDITIONS[args.edition]]
    t0 = time.time()
    try:
        check_version()
        check_qt()
        run([sys.executable, os.path.join(ROOT, "tools", "make_icon.py")])
        if args.clean and os.path.isdir(WORK):
            shutil.rmtree(WORK)
        for i, e in enumerate(chosen):
            setup = build_edition(e, clean=args.clean and i == 0, with_installer=not args.no_installer)
            if setup:
                print(f"installer ({e.key} edition): {setup} ({os.path.getsize(setup) / 1e6:.1f} MB)")
    except (BuildError, subprocess.TimeoutExpired, OSError) as e:
        print(f"BUILD FAILED: {e}", file=sys.stderr)
        return 1
    print(f"{APP_NAME} {VERSION} built in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
