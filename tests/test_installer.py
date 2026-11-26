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
