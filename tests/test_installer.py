"""installer/SeisZone.iss: SeisZone is closed only once the user has committed (Install clicked,
removal confirmed), so cancelling Setup or the uninstall question leaves it running; the task
that stops and disables the old Gecko SeedLink service (offered only when it is installed)."""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISS = os.path.join(ROOT, "installer", "SeisZone.iss")


def script():
    with open(ISS, encoding="utf-8-sig") as fh:
        return fh.read()


def code_section():
    text = script()
    return text[text.index("\n[Code]"):]


def section(name):
    text = script()
    start = text.index(f"\n[{name}]") + len(name) + 3
    end = text.find("\n[", start)
    return text[start:end if end >= 0 else None]


def body(code, name):
    m = re.search(rf"(function|procedure) {name}\b.*?\nend;", code, re.S)
    return m.group(0) if m else ""


def test_seiszone_closed_only_after_the_user_committed():
    code = code_section()
    for early in ("InitializeSetup", "InitializeUninstall"):
        assert "CloseSeisZone" not in body(code, early)
    assert "CloseSeisZone" in body(code, "PrepareToInstall")
    late = body(code, "CurUninstallStepChanged")
    assert "usUninstall" in late and "CloseSeisZone" in late
    # a silent update brings it back, as the normal user
    post = body(code, "CurStepChanged")
    assert "ssPostInstall" in post and "WizardSilent" in post and "ExecAsOriginalUser" in post


def test_task_stops_and_disables_the_old_gecko_service():
    tasks = [line for line in section("Tasks").splitlines() if line.startswith("Name: stopoldservice;")]
    assert len(tasks) == 1
    task = tasks[0]
    assert ('Description: "Stop and disable the old Gecko SeedLink service, so your Gecko recorder connects '
            'to SeismoVerse (frees ports 58772 and 18010; the SeismoVerse SeedLink server uses port 18000)"') in task
    assert "Check: OldServiceInstalled" in task
    assert "unchecked" not in task                     # on by default
    code = code_section()
    check = body(code, "OldServiceInstalled")
    assert r"RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\{#OldService}')" in check
    assert '#define OldService "GeckoSeedLink"' in script()
    stop = body(code, "StopOldService")
    assert stop.index("'stop {#OldService}'") < stop.index("'config {#OldService} start= disabled'")
    assert stop.count(r"{sys}\sc.exe") == 2 and stop.count("SW_HIDE, ewWaitUntilTerminated") == 2
    assert "delete" not in stop.lower()                # stopped and disabled, never removed
    post = body(code, "CurStepChanged")
    assert "WizardIsTaskSelected('stopoldservice')" in post and "StopOldService" in post
    # the firewall rule and the close-SeisZone logic are still there
    run = section("Run")
    assert 'add rule name=""{#AppName}""' in run and 'delete rule name=""{#AppName}""' in run
    assert 'delete rule name=""{#OldName}""' in run     # the rule of the old name goes
    assert "CloseSeisZone" in body(code, "PrepareToInstall")


def test_no_forbidden_names_in_the_installer_and_the_new_texts():
    banned = ("om" + "ega", "gaia" + "code", "kel" + "lith")
    files = [ISS, os.path.join(ROOT, "src", "seiszone", "core", "ports.py"),
             os.path.join(ROOT, "src", "seiszone", "core", "engine.py"),
             os.path.join(ROOT, "src", "seiszone", "ui", "sources_panel.py")]
    for path in files:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read().lower()
        for word in banned:
            assert word not in text, f"{word!r} in {path}"


def test_windows_versions_qt_612_runs_on():
    """2.3.1: Setup runs on Windows 10 version 1809 (build 17763) or newer and Windows 11, the
    Windows versions Qt 6.12 supports; on an older Windows it says so instead of installing a
    program that would not start."""
    setup = section("Setup")
    assert re.findall(r"^MinVersion=(.*)$", setup, re.M) == ["10.0.17763"]
    assert "ArchitecturesAllowed=x64compatible" in setup
    messages = section("Messages")
    assert "WinVersionTooLowError=SeismoVerse needs Windows 10 version 1809 or newer, or Windows 11" in messages


def load_build():
    import importlib.util
    spec = importlib.util.spec_from_file_location("seiszone_build", os.path.join(ROOT, "installer", "build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_built_only_with_qt_612():
    """2.3.1: Qt 6.12 is the last Qt that runs on Windows 10, so requirements.txt keeps PySide6 on
    6.12.x and installer/build.py refuses to build with any other Qt."""
    import pytest
    build = load_build()
    assert build.QT_SERIES == "6.12"
    build.check_qt("6.12.0", "6.12.0")
    build.check_qt("6.12.4", "6.12.4")
    for pyside, qt in (("6.13.0", "6.13.0"), ("6.12.0", "6.13.1"), ("6.11.2", "6.11.2"), ("7.0.0", "7.0.0")):
        with pytest.raises(build.BuildError, match="6.12.x only"):
            build.check_qt(pyside, qt)
    build.check_qt()                                      # the Qt of this PC, which builds the releases
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as fh:
        reqs = [line.strip() for line in fh if line.strip().lower().startswith("pyside6")]
    assert reqs == ["PySide6>=6.12,<6.13"]


# --------------------------------------------------------------------------------------------
# 2.7.5: one build makes every edition's installer (seiszone/edition.py)
# --------------------------------------------------------------------------------------------

def editions():
    from seiszone import edition
    return edition.EDITIONS["main"], edition.EDITIONS["arnab"]


def test_build_names_each_editions_installer():
    build = load_build()
    main, arnab = editions()
    assert build.setup_path(main) == os.path.join(ROOT, "build", "dist", "SeismoVerseSetup.exe")
    assert build.setup_path(arnab) == os.path.join(ROOT, "build", "dist", "SeismoVerseSetup-Arnab.exe")
    assert build.version_check_path(main).endswith("version_check_main.txt")
    assert build.version_check_path(arnab).endswith("version_check_arnab.txt")


def test_installer_file_name_comes_from_the_build():
    text = script()
    assert '#ifndef SetupName\n  #define SetupName "SeismoVerseSetup"\n#endif' in text
    assert re.findall(r"^OutputBaseFilename=(.*)$", section("Setup"), re.M) == ["{#SetupName}"]


def test_build_checks_each_programs_answer():
    """The second PyInstaller run must not bundle the edition of the first: each built program
    has to name its own edition when asked for its version."""
    import pytest
    from seiszone import VERSION
    build = load_build()
    main, arnab = editions()
    build.check_answer(main, f"SeismoVerse {VERSION}\nexit code 0\n")
    build.check_answer(arnab, f"SeismoVerse {VERSION} (edition arnab)\nexit code 0\n")
    for e, answer in ((arnab, f"SeismoVerse {VERSION}\nexit code 0\n"),
                      (main, f"SeismoVerse {VERSION} (edition arnab)\nexit code 0\n"),
                      (main, "SeismoVerse 0.0.1\nexit code 0\n"), (main, "")):
        with pytest.raises(build.BuildError, match="answered"):
            build.check_answer(e, answer)


def test_build_writes_and_removes_the_edition_module(tmp_path, monkeypatch):
    """The edition module exists only while its edition is built - also when the build fails."""
    import pytest
    build = load_build()
    main, arnab = editions()
    mod = tmp_path / "_build_edition.py"
    monkeypatch.setattr(build, "EDITION_MODULE", str(mod))
    seen = []

    def stops(clean, e):
        seen.append(mod.read_text(encoding="ascii"))
        raise build.BuildError("stopped")

    monkeypatch.setattr(build, "pyinstaller", stops)
    with pytest.raises(build.BuildError, match="stopped"):
        build.build_edition(arnab, clean=False, with_installer=True)
    assert 'EDITION = "arnab"' in seen[0] and not mod.exists()
    monkeypatch.setattr(build, "pyinstaller", lambda clean, e: seen.append(mod.read_text(encoding="ascii")))
    monkeypatch.setattr(build, "installer", lambda e: build.setup_path(e))
    assert build.build_edition(main, clean=False, with_installer=True) == build.setup_path(main)
    assert 'EDITION = "main"' in seen[1] and not mod.exists()
    assert build.build_edition(main, clean=False, with_installer=False) is None


def test_build_records_each_installers_sha256(tmp_path, monkeypatch):
    """publish.py signs an installer only when it is the one this build made: an installer
    compiled by hand around another edition's program folder must not pass as main."""
    import hashlib
    from seiszone import edition
    build = load_build()
    main, arnab = editions()
    for name, value in (("EDITION_MODULE", tmp_path / "_build_edition.py"), ("WORK", tmp_path),
                        ("DIST", tmp_path)):
        monkeypatch.setattr(build, name, str(value))

    def program(clean, e):
        with open(build.version_check_path(e), "w") as fh:
            fh.write(f"{edition.version_line(e)}\nexit code 0\n")

    def installer(e):
        with open(build.setup_path(e), "wb") as fh:
            fh.write(e.key.encode() * 1000)
        return build.setup_path(e)

    monkeypatch.setattr(build, "pyinstaller", program)
    monkeypatch.setattr(build, "installer", installer)
    build.build_edition(arnab, clean=False, with_installer=True)
    lines = open(build.version_check_path(arnab)).read().splitlines()
    assert lines[0] == edition.version_line(arnab)
    assert f"installer sha256 {hashlib.sha256(b'arnab' * 1000).hexdigest()}" in lines


def test_build_makes_every_edition_by_default(tmp_path, monkeypatch, capsys):
    build = load_build()
    work = tmp_path / "work"
    (work / "kept").mkdir(parents=True)
    real_work = os.path.join(ROOT, "build", "work")
    monkeypatch.setattr(build, "WORK", str(work))          # --clean empties WORK: never the real one
    built = []
    for name in ("check_version", "check_qt"):
        monkeypatch.setattr(build, name, lambda: None)
    monkeypatch.setattr(build, "run", lambda cmd, **kw: None)
    monkeypatch.setattr(build, "build_edition", lambda e, clean, with_installer: built.append(
        (e.key, clean, with_installer)))
    assert build.main([]) == 0 and built == [("main", False, True), ("arnab", False, True)]
    built.clear()
    assert build.main(["--edition", "arnab", "--no-installer"]) == 0 and built == [("arnab", False, False)]
    built.clear()
    had_real_work = os.path.isdir(real_work)
    assert build.main(["--clean"]) == 0 and built == [("main", True, True), ("arnab", False, True)]
    assert not work.exists() and os.path.isdir(real_work) == had_real_work
    # a program folder holds one edition: --no-installer needs one
    built.clear()
    assert build.main(["--no-installer"]) == 2 and built == []
    assert "--edition" in capsys.readouterr().err


# --------------------------------------------------------------------------------------------
# 2.7.5: copyright in the files' properties, and the licences of the open-source parts
# --------------------------------------------------------------------------------------------

def test_program_file_carries_its_editions_copyright(tmp_path, monkeypatch):
    """Right-click SeismoVerse.exe > Properties > Details > Copyright."""
    from PyInstaller.utils.win32 import versioninfo
    from seiszone import VERSION, edition
    build = load_build()
    monkeypatch.setattr(build, "WORK", str(tmp_path))
    main, arnab = editions()

    def details(e):
        info = versioninfo.load_version_info_from_text_file(build.write_version_file(e))
        return {s.name: s.val for s in info.kids[0].kids[0].kids}

    assert details(arnab)["LegalCopyright"] == edition.copyright_line(arnab)
    assert details(main)["LegalCopyright"] == "SeismoVerse"
    for e in (main, arnab):
        assert details(e)["FileVersion"] == VERSION and details(e)["ProductName"] == "SeismoVerse"


def test_installer_file_carries_its_editions_copyright(monkeypatch):
    from seiszone import edition
    build = load_build()
    main, arnab = editions()
    setup = section("Setup")
    assert re.findall(r"^AppCopyright=(.*)$", setup, re.M) == ["{#Copyright}"]
    assert re.findall(r"^VersionInfoCopyright=(.*)$", setup, re.M) == ["{#Copyright}"]
    assert '#ifndef Copyright\n  #define Copyright "SeismoVerse"\n#endif' in script()
    commands = []

    class Stop(Exception):
        pass

    def run(cmd, **kw):
        commands.append(cmd)
        raise Stop

    import pytest
    monkeypatch.setattr(build, "run", run)
    monkeypatch.setattr(build, "find_iscc", lambda: "ISCC.exe")
    for e in (main, arnab):
        with pytest.raises(Stop):
            build.installer(e)
    assert "/DCopyright=SeismoVerse" in commands[0]
    assert f"/DCopyright={edition.copyright_line(arnab)}" in commands[1]


def test_licences_of_the_open_source_parts(tmp_path, monkeypatch):
    """Every part packed into the program keeps its own licence, and the licences come with it."""
    build = load_build()
    monkeypatch.setattr(build, "WORK", str(tmp_path))
    path = build.write_licences()
    assert os.path.basename(path) == "open_source_licences.txt"
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    for part in ("Python ", "Qt ", "numpy ", "scipy ", "pyqtgraph ", "colorama ", "charset-normalizer ",
                 "typing_extensions "):
        assert f"\n{part}" in text, part
    assert " and PySide6 " in text
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in text and "GNU GENERAL PUBLIC LICENSE" in text
    assert "The Qt Company" in text and "https://download.qt.io/" in text      # where Qt's source code is
    assert "PYTHON SOFTWARE FOUNDATION LICENSE" in text
    assert "NumPy Developers" in text and "SciPy Developers" in text and "University of North Carolina" in text
    assert "LicenseRef-Qt-Commercial" not in text                      # SeismoVerse uses Qt under the LGPL


def test_build_packs_the_copyright_and_the_licences(monkeypatch, tmp_path):
    import pytest
    build = load_build()
    _main, arnab = editions()
    monkeypatch.setattr(build, "WORK", str(tmp_path))
    commands = []

    class Stop(Exception):
        pass

    def run(cmd, **kw):
        commands.append(cmd)
        raise Stop

    monkeypatch.setattr(build, "run", run)
    with pytest.raises(Stop):
        build.pyinstaller(False, arnab)
    cmd = commands[0]
    assert cmd[cmd.index("--version-file") + 1] == os.path.join(str(tmp_path), "version_info_arnab.txt")
    assert f"{os.path.join(str(tmp_path), 'open_source_licences.txt')}{os.pathsep}docs" in cmd


def test_gpl_only_parts_of_qt_are_not_shipped(tmp_path):
    """Qt Virtual Keyboard is not under the LGPL like the rest of Qt, only under the GPL (doc.qt.io), which
    does not go with "All rights reserved". PyInstaller packs it as an input plugin; nothing uses it."""
    import pytest
    build = load_build()
    qt = tmp_path / "_internal" / "PySide6"
    plugins = qt / "plugins" / "platforminputcontexts"
    plugins.mkdir(parents=True)
    for path in (plugins / "qtvirtualkeyboardplugin.dll", qt / "Qt6VirtualKeyboard.dll", qt / "Qt6Core.dll"):
        path.write_bytes(b"x")
    build.drop_gpl_only_parts(str(tmp_path))
    left = [p.name for p in tmp_path.rglob("*") if p.is_file()]
    assert left == ["Qt6Core.dll"]
    build.drop_gpl_only_parts(str(tmp_path))                # nothing to drop: fine
    for name in ("Qt6Graphs.dll", "Qt6Quick3D.dll", "Qt6HttpServer.dll", "Qt6NetworkAuth.dll"):
        (qt / name).write_bytes(b"x")                        # a part nobody decided about stops the build
        with pytest.raises(build.BuildError, match=name):
            build.drop_gpl_only_parts(str(tmp_path))
        (qt / name).unlink()
