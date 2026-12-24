"""Offscreen smoke tests of the application shell: MainWindow with FakeEngine data, its timers,
toolbar dialogs, layout saving, the log panel, single-instance helpers and start with Windows.

Nothing here touches the network: FakeEngine never connects, the single-instance test uses its
own random mutex / local socket names, and the start-with-Windows test writes to a test-only
registry key that is deleted again.
"""

import copy
import logging
import os
import subprocess
import sys
import threading
import time
import types
import uuid

import pytest

# the offscreen platform has no font list of its own: without this the screenshots show boxes
if sys.platform == "win32" and os.path.isdir(r"C:\Windows\Fonts"):
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QPushButton

from seiszone import VERSION, logsetup, paths
from seiszone.config import Config, State
from seiszone.ui import app as app_mod
from seiszone.ui import theme
from seiszone.ui.log_panel import LogPanel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCREENS = os.path.join(ROOT, "build", "screens")
DATA_SECONDS = 330   # synthetic data: just over the default 5-minute window (keeps the tests fast)
log = logging.getLogger("seiszone")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    theme.apply(app, "dark")
    if not logsetup.LOG_LINES and not log.handlers:
        logsetup.setup(folder=paths.log_dir())
    return app


def pump(app, seconds):
    """Run the Qt event loop for a while (timers fire, widgets repaint)."""
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def close_modals_soon(app, every_ms=100, times=30):
    """Reject any modal dialog / message box that a slot opens with exec(), so a test never
    hangs waiting for a click."""
    def tick(n=times):
        w = app.activeModalWidget()
        if isinstance(w, QDialog):
            w.reject()
        if n > 0:
            QTimer.singleShot(every_ms, lambda: tick(n - 1))
    QTimer.singleShot(every_ms, tick)


_BASE = []


def fake_engine(config, state=None):
    """A FakeEngine for this config. The synthetic data (slow to encode) is made once and its
    hub shared: the user interface only reads it."""
    from fake_engine import FakeEngine, FakeRecorder
    if not _BASE:
        _BASE.append(FakeEngine(Config(os.path.join(paths.config_dir(), "shell_base.json")),
                                seconds=DATA_SECONDS))
    base = _BASE[0]
    engine = copy.copy(base)
    engine.config, engine.recorder, engine.calls = config, FakeRecorder(), []
    engine.state = state or State(config.path + ".state.json")
    if not config.sources():
        config.add_source(base.config.sources()[0])
    return engine


@pytest.fixture
def window(qapp, tmp_path):
    from seiszone.ui.main_window import MainWindow
    config = Config(str(tmp_path / "config.json"))
    config.set("recording", "folder", str(tmp_path / "rec"))
    engine = fake_engine(config)
    w = MainWindow(engine, config)
    yield w
    w.prepare_quit()
    w.close()
    w.deleteLater()
    pump(qapp, 0.1)


# --------------------------------------------------------------------------------------------
# main window
# --------------------------------------------------------------------------------------------

def test_window_builds_and_timers_tick(qapp, window):
    assert window.windowTitle() == f"SeismoVerse {VERSION}"
    texts = [a.text() for a in window.toolbar.actions() if a.text()]
    assert texts == ["Add source", "Remove", "Reconnect", "Open viewer", "Record", "Export", "Data server", "Settings", "About"]
    assert window.centralWidget() is window.channels           # the waveforms are in viewer windows
    window.show()
    pump(qapp, 2.0)
    assert window.channels.model.rows and window.viewers == []
    assert "2/2 sources receiving" in window.st["sources"].text()          # the instrument and the Gecko (2.7.0)
    assert "Gecko 0000A1B2 SS.SMR03: receiving" in window.st["sources"].toolTip()
    assert "Gecko links: 1" in window.st["gecko"].text()
    assert ":18000" in window.st["server"].text() and "1 client" in window.st["server"].text()
    assert window.st["recording"].text() == "Not recording"
    assert window.st["disk"].text().startswith("Free 100.0 GB")


def test_toolbar_dialogs_open_and_close(qapp, window):
    window.show()
    pump(qapp, 0.5)
    for name, opener in (("about", window.open_about), ("record", window.open_record_dialog),
                         ("export", window.open_export_dialog), ("settings", window.open_settings)):
        dlg = opener()
        assert dlg is not None, name
        pump(qapp, 0.3)
        assert dlg.isVisible(), name
        assert window.dialogs.get(name) is dlg
        dlg.reject()
        pump(qapp, 0.2)
        assert name not in window.dialogs, name
    # add source may open its dialog modally: it is rejected programmatically
    close_modals_soon(qapp)
    window.act_add.trigger()
    pump(qapp, 0.5)
    assert qapp.activeModalWidget() is None


def test_record_button_and_quit_confirmation(qapp, window, monkeypatch):
    window.engine.recorder.start("test", str(window.config.get("recording", "folder")))
    window.refresh()
    assert window.act_record.text() == "Recording (1)"
    assert "Recording 1" in window.st["recording"].text()
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a) or QMessageBox.No))
    assert window.confirm_quit() is False and asked
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    assert window.confirm_quit() is True


def test_close_without_tray_closes(qapp, window):
    window.show()
    pump(qapp, 0.2)
    window.close()
    pump(qapp, 0.2)
    assert not window.isVisible()
    assert not window.fast.isActive() and not window.slow.isActive()
    assert window.config.get("ui", "geometry")


def test_close_with_tray_hides(qapp, window):
    hidden = []
    window.tray_available = True
    window.hiddenToTray.connect(lambda: hidden.append(1))
    window.show()
    pump(qapp, 0.2)
    window.close()
    pump(qapp, 0.1)
    assert hidden and not window.isVisible()
    assert window.fast.isActive()  # still running in the tray


def test_layout_saved_and_restored(qapp, window):
    from seiszone.ui.main_window import MainWindow
    window.resize(700, 520)  # within the offscreen screen (restoreGeometry clamps to the screen)
    window.show()
    pump(qapp, 0.3)
    size = (window.width(), window.height())  # the panels' minimum sizes may enlarge it
    window.save_layout()
    geo = window.config.get("ui", "geometry")
    assert geo and window.config.get("ui", "state")
    w2 = MainWindow(window.engine, window.config)
    try:
        w2.show()
        pump(qapp, 0.3)
        # restored, not the 1600x950 first-start size (minimum widths follow the live labels)
        assert abs(w2.width() - size[0]) <= 30 and abs(w2.height() - size[1]) <= 30
    finally:
        w2.prepare_quit()
        w2.close()
        w2.deleteLater()


def test_damaged_layout_ignored(qapp, window):
    from seiszone.ui.main_window import MainWindow
    window.config.update_section("ui", {"geometry": "not base64 !!", "state": "%%%"})
    w2 = MainWindow(window.engine, window.config)
    try:
        assert w2.width() >= 800
    finally:
        w2.prepare_quit()
        w2.close()
        w2.deleteLater()


def dock_layout(w):
    """Where the two panels are: (area, shown, floating, tabbed with another panel) each."""
    return [(w.dockWidgetArea(d), d.isVisible(), d.isFloating(), bool(w.tabifiedDockWidgets(d)))
            for d in (w.sources_dock, w.log_dock)]


def test_reset_window_layout(qapp, window, tmp_path):
    """2.3.1: View > Reset window layout brings back the standard layout from any state the panels
    were left in (as on the development PC: Sources pulled out into its own window and closed),
    the same as a new PC shows, and saves it."""
    from seiszone.ui.main_window import LOG_HEIGHT, SOURCES_WIDTH, MainWindow
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "&View")
    assert window.act_reset_layout in view.actions()
    window.resize(1200, 760)
    window.show()
    pump(qapp, 0.3)
    standard = [(Qt.LeftDockWidgetArea, True, False, False), (Qt.BottomDockWidgetArea, True, False, False)]
    assert dock_layout(window) == standard                     # a new PC
    sizes = (window.sources_dock.width(), window.log_dock.height())
    assert sizes[0] >= SOURCES_WIDTH - 10 and sizes[1] >= LOG_HEIGHT - 10

    window.sources_dock.setFloating(True)                    # pulled out and closed
    window.sources_dock.hide()
    window.addDockWidget(Qt.RightDockWidgetArea, window.log_dock)   # moved, then made narrow
    window.resizeDocks([window.log_dock], [200], Qt.Horizontal)
    pump(qapp, 0.3)
    window.save_layout()
    w2 = MainWindow(window.engine, window.config)                 # remembered like that
    try:
        w2.resize(1200, 760)
        w2.show()
        pump(qapp, 0.3)
        assert dock_layout(w2) != standard
        assert w2.sources_dock.isFloating() and not w2.sources_dock.isVisible()

        before = w2.config.get("ui", "state")
        w2.act_reset_layout.trigger()
        pump(qapp, 0.3)
        assert dock_layout(w2) == standard
        assert abs(w2.sources_dock.width() - sizes[0]) <= 10 and abs(w2.log_dock.height() - sizes[1]) <= 10
        saved = {"geometry": w2.config.get("ui", "geometry"), "state": w2.config.get("ui", "state")}
        assert saved["state"] != before                                # saved at once, not only at quit ...
    finally:
        w2.prepare_quit()
        w2.close()
        w2.deleteLater()
    config3 = Config(str(tmp_path / "after_reset.json"))
    config3.update_section("ui", saved)
    w3 = MainWindow(fake_engine(config3), config3)
    try:
        w3.resize(1200, 760)
        w3.show()
        pump(qapp, 0.3)
        assert dock_layout(w3) == standard                         # ... so the next start has it too
    finally:
        w3.prepare_quit()
        w3.close()
        w3.deleteLater()

    window.tabifyDockWidget(window.sources_dock, window.log_dock)     # panels as tabs: undone too
    pump(qapp, 0.2)
    assert dock_layout(window) != standard
    window.reset_layout()
    pump(qapp, 0.3)
    assert dock_layout(window) == standard


def test_theme_sets_every_colour_itself(qapp):
    """2.3.1: no colour of the program comes from Windows (light or dark mode, accent colour), so
    it looks the same on every PC: both themes set every colour role in every group (active,
    inactive, disabled) and the application uses exactly those. Links use the accent colour (they
    were Windows' dark blue, hard to read on the dark theme)."""
    from PySide6.QtGui import QColor, QPalette
    roles = [r for r in QPalette.ColorRole if r not in (QPalette.NColorRoles, QPalette.NoRole)]  # NoRole: no colour
    groups = (QPalette.Active, QPalette.Inactive, QPalette.Disabled)
    assert len(roles) == 21
    try:
        for mode in ("light", "dark"):
            theme.apply(qapp, mode)
            pal = theme.palette(theme.COLORS)
            assert [(g.name, r.name) for g in groups for r in roles if not pal.isBrushSet(g, r)] == [], mode
            assert [(g.name, r.name) for g in groups for r in roles
                    if qapp.palette().color(g, r) != pal.color(g, r)] == [], mode
            assert pal.color(QPalette.Link) == QColor(theme.COLORS["accent"])
            assert pal.color(QPalette.Window) == QColor(theme.COLORS["bg"])         # the look itself unchanged
            assert pal.color(QPalette.Disabled, QPalette.Text) == QColor(theme.COLORS["muted"])
    finally:
        theme.apply(qapp, "dark")


def test_title_bar_colour_scheme_is_pinned(qapp, monkeypatch):
    """2.3.1: the title bar (drawn by Windows) follows Qt's colour scheme, which follows the
    Windows light/dark setting unless the program sets one: theme.apply always sets the same one,
    in both themes, so the title bar looks the same on every PC (white, as before on a PC in light
    mode). The real title bar was checked on Windows 10 (see docs/history.md, 2.3.1)."""
    class Hints:
        def __init__(self):
            self.asked = []

        def setColorScheme(self, scheme):
            self.asked.append(scheme)

    hints = Hints()
    theme.pin_color_scheme(types.SimpleNamespace(styleHints=lambda: hints))
    assert hints.asked == [Qt.ColorScheme.Light] and theme.TITLE_BAR_SCHEME == Qt.ColorScheme.Light
    theme.pin_color_scheme(types.SimpleNamespace(styleHints=lambda: object()))   # an older Qt: nothing to do

    pinned = []
    monkeypatch.setattr(theme, "pin_color_scheme", lambda app: pinned.append(app))
    try:
        theme.apply(qapp, "light")
        theme.apply(qapp, "dark")
    finally:
        monkeypatch.undo()
        theme.apply(qapp, "dark")
    assert pinned == [qapp, qapp]


def test_screenshot(qapp, window):
    window.resize(1600, 950)
    window.show()
    pump(qapp, 2.0)
    os.makedirs(SCREENS, exist_ok=True)
    path = os.path.join(SCREENS, "main_window.png")
    assert window.grab().save(path)
    assert os.path.getsize(path) > 10_000
    window.open_about()
    pump(qapp, 0.3)
    about = window.dialogs["about"]
    assert about.grab().save(os.path.join(SCREENS, "about.png"))
    about.reject()


# --------------------------------------------------------------------------------------------
# log panel
# --------------------------------------------------------------------------------------------

def test_log_panel_shows_new_lines(qapp):
    logsetup.setup(folder=paths.log_dir())
    panel = LogPanel()
    marker = f"shell-test {uuid.uuid4().hex}"
    log.warning("%s warning", marker)
    log.info("%s info", marker)
    panel.refresh()
    held = [t for t in panel.lines() if marker in t]
    assert len(held) == 2 and "WARNING" in held[0]
    assert marker in panel.text.toPlainText()
    panel.refresh()  # nothing new: nothing appended twice
    assert sum(marker in t for t in panel.lines()) == 2
    panel.filter.setText("WARNING")
    assert f"{marker} warning" in panel.text.toPlainText()
    assert f"{marker} info" not in panel.text.toPlainText()
    panel.filter.setText("")
    assert f"{marker} info" in panel.text.toPlainText()

    def info_color():
        doc = panel.text.document()
        for i in range(doc.blockCount()):
            block = doc.findBlockByNumber(i)
            if f"{marker} info" in block.text():
                return block.begin().fragment().charFormat().foreground().color().name()
    assert info_color() == theme.DARK["text"]
    try:
        theme.apply(qapp, "light")          # the old lines take the light theme's text colour too
        pump(qapp, 0.05)
        assert info_color() == theme.LIGHT["text"]
    finally:
        theme.apply(qapp, "dark")
        pump(qapp, 0.05)
    assert info_color() == theme.DARK["text"]


def test_log_panel_keeps_at_most_5000_lines(qapp):
    logsetup.setup(folder=paths.log_dir())
    panel = LogPanel()
    for i in range(5200):
        log.info("flood %d", i)
    panel.refresh()
    assert len(panel.lines()) <= 5000
    assert panel.text.document().blockCount() <= 5000
    assert panel.lines()[-1].endswith("flood 5199")


# --------------------------------------------------------------------------------------------
# single instance, start with Windows, arguments
# --------------------------------------------------------------------------------------------

def test_single_instance_helpers(qapp):
    name = f"Local\\SeisZone.Test.{uuid.uuid4().hex}"
    first = app_mod.acquire_single_instance(name)
    assert first
    try:
        if sys.platform == "win32":
            assert app_mod.acquire_single_instance(name) is None
    finally:
        app_mod.release_single_instance(first)
    again = app_mod.acquire_single_instance(name)
    assert again
    app_mod.release_single_instance(again)

    shown = []
    sock_name = f"SeisZone.Test.{uuid.uuid4().hex}"
    server = app_mod.ActivationServer(lambda: shown.append(1), name=sock_name)
    # the second start is another process, like in real use (a QLocalSocket in a short-lived
    # Python thread of this process leaves Windows pipe notifications behind for a dead thread)
    code = ("import sys; sys.path.insert(0, sys.argv[1]);"
            "from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]);"
            "from seiszone.ui import app as a; sys.exit(0 if a.notify_running_instance(sys.argv[2], 5000) else 3)")
    child = subprocess.Popen([sys.executable, "-c", code, os.path.join(ROOT, "src"), sock_name])
    try:
        end = time.time() + 30
        while child.poll() is None and time.time() < end:
            qapp.processEvents()
            time.sleep(0.01)
        assert child.poll() == 0 and shown == [1]
    finally:
        if child.poll() is None:
            child.kill()
        server.close()
    assert not app_mod.notify_running_instance(f"SeisZone.Test.{uuid.uuid4().hex}", timeout_ms=200)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_autostart_registry(monkeypatch):
    import winreg
    parent = rf"Software\SeisZoneTest_{uuid.uuid4().hex[:8]}"
    key = parent + r"\Run"
    monkeypatch.setattr(app_mod, "RUN_KEY", key)
    try:
        assert app_mod.autostart_enabled() is False
        assert app_mod.set_autostart(True)
        assert app_mod.autostart_enabled() is True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            value, kind = winreg.QueryValueEx(k, app_mod.RUN_VALUE)
        # from source: pythonw with the source folder's starter ("-m seiszone" cannot start at logon)
        assert kind == winreg.REG_SZ and value.endswith("--minimized") and "run_seiszone.py" in value
        prog = app_mod.command_program(value)
        assert os.path.exists(prog) and os.path.basename(prog).lower().startswith("python")
        assert app_mod.set_autostart(False)
        assert app_mod.autostart_enabled() is False
        assert app_mod.set_autostart(False)  # removing twice is fine
    finally:
        for k in (key, parent):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass


def _fake_engine_module(monkeypatch, made):
    """seiszone.core.engine replaced by FakeEngine (no sockets, no listeners)."""
    def engine(config, state=None):
        made.append(fake_engine(config, state))
        return made[-1]
    mod = types.ModuleType("seiszone.core.engine")
    mod.Engine = engine
    monkeypatch.setitem(sys.modules, "seiszone.core.engine", mod)


def _isolate_main(monkeypatch):
    """Own single-instance names and restore the global hooks main() installs."""
    monkeypatch.setattr(app_mod, "MUTEX_NAME", f"Local\\SeisZone.Test.{uuid.uuid4().hex}")
    monkeypatch.setattr(app_mod, "ACTIVATE_NAME", f"SeisZone.Test.{uuid.uuid4().hex}")
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)


def test_main_starts_and_quits(qapp, monkeypatch):
    from seiszone.ui.main_window import MainWindow
    made, seen = [], {}
    _fake_engine_module(monkeypatch, made)
    _isolate_main(monkeypatch)

    def fake_exec(app):
        """Instead of the real event loop: let it run 1.5 s, then File > Quit."""
        pump(app, 1.5)
        wins = [w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()]
        seen["windows"] = len(wins)
        if wins:
            v = wins[0].open_viewer(["WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"])
            seen["channels"] = v.view.channels() if v else []
            wins[0].act_quit.trigger()
        pump(app, 0.2)
        seen["visible_after"] = any(w.isVisible() for w in wins)
        return 0
    monkeypatch.setattr(QApplication, "exec", fake_exec)
    try:
        assert app_mod.main(["--theme", "dark"]) == 0
    finally:
        qapp.setQuitOnLastWindowClosed(True)
    assert seen["windows"] == 1 and seen["channels"] and not seen["visible_after"]
    calls = [c[0] for c in made[0].calls]
    assert calls.count("start") == 1 and calls.count("stop") == 1
    assert Config().get("ui", "geometry")  # layout saved on quit
    assert [v["sids"] for v in Config().get("viewers")] == [["WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"]]


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_main_second_instance_only_signals(qapp, monkeypatch):
    made = []
    _fake_engine_module(monkeypatch, made)
    _isolate_main(monkeypatch)
    held = app_mod.acquire_single_instance(app_mod.MUTEX_NAME)  # "the first SeisZone"
    try:
        t = time.time()
        assert app_mod.main([]) == 0
        assert time.time() - t < 5
        assert made == []  # no engine, no window: the running instance keeps everything
    finally:
        app_mod.release_single_instance(held)


def test_external_close_filter(qapp):
    """A WM_CLOSE the filter sees once was SENT (the user closed a window: only that window
    closes); one seen twice in a row came through the message queue (taskkill, the installer)
    and asks SeisZone to end - handled once, after the event."""
    called = []
    f = app_mod.ExternalCloseFilter(lambda: called.append(1))
    assert not f.on_message(app_mod.WM_CLOSE, 11)      # the user closes window 11 (sent: seen once)
    assert not f.on_message(0x0200, 11)                 # ... then life goes on
    assert not f.on_message(app_mod.WM_CLOSE, 11)       # and closes it again later: still the user's
    assert not f.on_message(0x000F, 11)
    assert not f.on_message(app_mod.WM_CLOSE, 12)       # another window, once
    assert not f.on_message(app_mod.WM_CLOSE, 13)
    pump(qapp, 0.05)
    assert called == []
    assert not f.on_message(app_mod.WM_CLOSE, 14)       # posted: from the queue ...
    assert f.on_message(app_mod.WM_CLOSE, 14)           # ... and again in the window: another program
    pump(qapp, 0.05)
    assert called == [1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows messages")
def test_external_close_filter_with_real_windows_messages(qapp):
    """The real thing: a close sent the way Windows does for the title-bar X / Alt+F4 closes only
    that window; a posted WM_CLOSE (what taskkill does) asks SeisZone to end."""
    import ctypes
    from ctypes import wintypes
    from PySide6.QtWidgets import QDialog
    u32 = ctypes.WinDLL("user32")
    u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    called = []
    f = app_mod.ExternalCloseFilter(lambda: called.append(1))
    qapp.installNativeEventFilter(f)
    try:
        if qapp.platformName() != "windows":
            pytest.skip("needs real windows (QT_QPA_PLATFORM=windows)")
        user, other = QDialog(), QDialog()
        user.show()
        other.show()
        pump(qapp, 0.2)
        u32.SendMessageW(int(user.winId()), 0x0112, 0xF060, 0)      # WM_SYSCOMMAND / SC_CLOSE
        pump(qapp, 0.2)
        assert not user.isVisible() and called == []                # only that window closed
        u32.PostMessageW(int(other.winId()), app_mod.WM_CLOSE, 0, 0)
        pump(qapp, 0.2)
        assert called == [1] and other.isVisible()                  # swallowed; SeisZone would end
    finally:
        qapp.removeNativeEventFilter(f)


def test_parse_args():
    args, rest = app_mod.parse_args(["--minimized", "--theme", "light", "-platform", "offscreen"])
    assert args.minimized and args.theme == "light" and not args.verbose
    assert rest == ["-platform", "offscreen"]


# --------------------------------------------------------------------------------------------
# review fixes
# --------------------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_autostart_refresh_never_takes_over_a_working_entry(monkeypatch):
    import winreg
    parent = rf"Software\SeisZoneTest_{uuid.uuid4().hex[:8]}"
    key = parent + r"\Run"
    monkeypatch.setattr(app_mod, "RUN_KEY", key)
    installed = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "notepad.exe")  # "SeisZone.exe"

    def put(value):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, app_mod.RUN_VALUE, 0, winreg.REG_SZ, value)
    try:
        put(f'"{installed}" --minimized')          # the installed SeisZone's entry
        assert app_mod.refresh_autostart()       # a run from the source folder ...
        assert app_mod.current_autostart_command() == f'"{installed}" --minimized'   # ... keeps it
        put(r'"C:\gone\SeisZone.exe" --minimized')  # moved / uninstalled: repaired
        assert app_mod.refresh_autostart()
        assert app_mod.current_autostart_command() == app_mod.autostart_command()
        assert app_mod.command_program(app_mod.autostart_command()) and \
            os.path.exists(app_mod.command_program(app_mod.autostart_command()))
    finally:
        for k in (key, parent):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass


def test_quit_lets_a_running_export_finish(qapp, tmp_path):
    from seiszone.ui import export_dialog
    marker = tmp_path / "done.txt"

    def slow_export(log=print, **kw):
        log("writing ...")
        time.sleep(1.0)
        marker.write_text("complete")
        return [str(marker)], "ok"
    t = export_dialog.ExportThread(slow_export, {})
    export_dialog._RUNNING.add(t)
    t.start()
    try:
        assert app_mod.running_threads()[0] == [t]
        left = app_mod.finish_threads(probe_wait=0.1)
        assert left == [] and t.isFinished() and marker.read_text() == "complete"
    finally:
        t.wait()
        export_dialog._RUNNING.discard(t)


# --------------------------------------------------------------------------------------------
# viewer windows: opened from the ticked channels, saved at quit, opened again at the next start
# --------------------------------------------------------------------------------------------

def _add_channels(hub, net, sta, chans, rate=5.0, seconds=20):
    from seiszone.core import mseed
    now = time.time()
    for loc, cha in chans:
        for rec in mseed.encode_records(net, sta, loc, cha, rate, now - seconds, list(range(int(rate * seconds)))):
            hub.add_record(rec, "test")
    return [f"{net}.{sta}.{loc}.{cha}" for loc, cha in chans]


def _window_with_hub(config):
    """A MainWindow on FakeEngine with an own, empty DataHub (the shared one stays untouched)."""
    from seiszone.core.hub import DataHub
    from seiszone.ui.main_window import MainWindow
    engine = fake_engine(config)
    engine.hub = DataHub(buffer_seconds=600)
    return MainWindow(engine, config)


def _close(qapp, w):
    w.prepare_quit()
    w.close()
    w.deleteLater()
    pump(qapp, 0.05)


def test_viewers_open_from_the_ticked_channels_and_come_back(qapp, tmp_path):
    from seiszone.ui.channels_panel import C_SHOW, C_SID
    from seiszone.ui.viewer_window import ViewerWindow
    config = Config(str(tmp_path / "config.json"))
    w = _window_with_hub(config)
    _add_channels(w.engine.hub, "KA", "KAND", [("0J", "HNZ"), ("0J", "HNN"), ("0J", "HNE")])
    gecko = _add_channels(w.engine.hub, "SS", "SMR03", [("00", "HNZ")])
    try:
        w.show()
        pump(qapp, 0.2)
        w.refresh()
        assert w.viewers == []                                  # no viewer by itself
        assert w.open_viewer() is None and "Tick channels" in w.statusBar().currentMessage()
        proxy = w.channels.proxy
        rows = [proxy.data(proxy.index(r, C_SID)) for r in range(proxy.rowCount())]
        for sid in ("KA.KAND.0J.HNZ", "KA.KAND.0J.HNE"):
            assert proxy.setData(proxy.index(rows.index(sid), C_SHOW), Qt.Checked.value, Qt.CheckStateRole)
        assert Config(config.path).get("view", "channels") == ["KA.KAND.0J.HNZ", "KA.KAND.0J.HNE"]
        assert "2 ticked" in w.channels.count.text()
        assert not hasattr(w.channels, "view_button")           # the panel has no Open viewer button
        w.act_view.trigger()                                    # toolbar Open viewer: the ticked channels
        assert len(w.viewers) == 1
        v1 = w.viewers[0]
        assert isinstance(v1, ViewerWindow) and v1.parent() is None and v1.isVisible()
        assert v1.view.channels() == ["KA.KAND.0J.HNE", "KA.KAND.0J.HNZ"]     # table order
        assert "KA.KAND" in v1.windowTitle()
        # a double-click opens a second viewer with that channel alone
        w.channels._double_clicked(proxy.index(rows.index(gecko[0]), C_SID))
        assert len(w.viewers) == 2 and w.viewers[1].view.channels() == gecko
        # "Add to viewer" from the right-click menu
        assert w.channels.viewer_titles() == [v1.title(), w.viewers[1].title()]
        w.add_to_viewer(["KA.KAND.0J.HNN"], 1)
        assert w.viewers[1].view.channels() == gecko + ["KA.KAND.0J.HNN"]
        menu = w.channels.build_menu(["KA.KAND.0J.HNN"])
        add = [a for a in menu.actions() if a.text() == "Add to viewer"][0]
        assert add.menu().isEnabled() and len(add.menu().actions()) == 2
        # the main window's timer drives the viewers
        v1.view._version += 1
        w._refresh_viewers()
        assert all(tr.version == v1.view._version for tr in v1.view._traces)
        # the Window menu lists them
        w._fill_window_menu()
        assert [a.text() for a in w.window_menu.actions() if a.text()][1:3] == [v1.title(), w.viewers[1].title()]
        # settings of a viewer are saved; closing one by the user forgets it
        v1.view.set_filter("bp1-10")
        v1.view.set_trace_color("KA.KAND.0J.HNZ", "#ff0000")
        second = w.viewers[1]
        second.close()
        pump(qapp, 0.1)
        assert w.viewers == [v1]
        w._save_timer.timeout.emit()
        saved = Config(config.path).get("viewers")
        assert [x["sids"] for x in saved] == [["KA.KAND.0J.HNE", "KA.KAND.0J.HNZ"]]
    finally:
        _close(qapp, w)
    # quitting keeps the open viewer; the next start opens it again with its settings
    saved = Config(config.path).get("viewers")
    assert len(saved) == 1 and saved[0]["filter"] == "bp1-10" and saved[0]["geometry"]
    # by default the next start shows the main window alone; what is open at the quit is saved
    w = _window_with_hub(config)
    try:
        w.show()
        pump(qapp, 0.3)
        assert w.viewers == []
        w.open_viewer(state=saved[0])
    finally:
        _close(qapp, w)
    assert len(Config(config.path).get("viewers")) == 1
    config.set("ui", "reopen_viewers", True)            # Settings: open them again
    w = _window_with_hub(config)
    try:
        assert w.viewers == []
        w.show()
        pump(qapp, 0.3)
        assert len(w.viewers) == 1
        v = w.viewers[0].view
        assert v.channels() == ["KA.KAND.0J.HNE", "KA.KAND.0J.HNZ"] and v.filter_on() and v.filter_key() == "bp1-10"
        assert v.trace_settings("KA.KAND.0J.HNZ")["color"] == "#ff0000"
        assert w.channels.shown() == ["KA.KAND.0J.HNZ", "KA.KAND.0J.HNE"]      # the ticks are kept too
        w.close_viewers()
        pump(qapp, 0.1)
        assert w.viewers == []
    finally:
        _close(qapp, w)
    assert Config(config.path).get("viewers") == []


def test_sources_panel_and_viewer_open_the_other_windows(qapp, window, monkeypatch):
    window.show()
    pump(qapp, 0.3)
    window.sources.channelsRequested.emit(["WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"])     # "Open in a viewer"
    assert len(window.viewers) == 1
    v = window.viewers[0]
    assert v.view.channels() == ["WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"]
    rec = v.open_record()                         # Record these channels: the Recordings window, ticked
    assert rec is window.dialogs["record"] and rec.chosen_radio.isChecked()
    assert rec.ticked() == ["WB.KUM.0J.HNN", "WB.KUM.0J.HNZ"] and rec.parent() is None
    exp = v.open_export()                         # Export with the viewer's channels and time range
    assert exp is window.dialogs["export"] and exp.view_range == pytest.approx(v.view.visible_range())
    exp.reject()
    rec.reject()
    dup = v.duplicate()                           # Ctrl+D: another viewer with the same settings
    assert len(window.viewers) == 2 and dup.view.channels() == v.view.channels()
    pump(qapp, 0.1)
    # an Export window already open is replaced by one with the new viewer's channels and range
    first = window.open_export_dialog()
    second = dup.open_export()
    pump(qapp, 0.1)
    assert second is not first and window.dialogs["export"] is second
    assert second.view_range == pytest.approx(dup.view.visible_range())
    second.reject()
    # a filter saved or deleted in one viewer: every other viewer looks it up again
    seen = []
    monkeypatch.setattr(dup.view, "filters_changed", lambda: seen.append("dup"))
    monkeypatch.setattr(v.view, "filters_changed", lambda: seen.append("v"))
    v.view.filtersSaved.emit()
    assert seen == ["dup"]


def test_settings_default_window_is_for_new_viewers(qapp, window, monkeypatch):
    monkeypatch.setattr(app_mod, "autostart_enabled", lambda: False)   # never the real registry
    monkeypatch.setattr(app_mod, "set_autostart", lambda on: True)
    window.config.update_section("view", {"window_seconds": 3600})    # what Settings > OK saves
    window._settings_applied()
    v = window.open_viewer(["WB.KUM.0J.HNZ"])
    assert v.view.pps() == 0.5            # the time scale nearest to an hour on the plot


def test_data_server_window(qapp, window, tmp_path):
    """The Data server window: off by default, switched on (saved, applied), clients and control."""
    from seiszone.ui.server_window import DataServerWindow
    assert window.act_server in window.toolbar.actions()
    dlg = window.open_data_server()
    try:
        assert isinstance(dlg, DataServerWindow) and not dlg.isModal()
        assert not dlg.enabled.isChecked() and dlg.port.text() == "1567"
        assert "off" in dlg.state.text()
        dlg.port.setText("99999")
        assert not dlg.apply() and "1 to 65535" in dlg.error.text()
        dlg.port.setText("1567")
        dlg.enabled.setChecked(True)
        dlg.max_rate.setValue(500)
        assert dlg.protocol.currentData() == 45 and "like the instruments" in dlg.protocol.currentText()
        assert dlg.apply()
        assert window.config.get("gcf_server") == {"enabled": True, "bind": "0.0.0.0", "port": 1567, "max_rate": 500,
                                                   "protocol": 45, "clients": []}
        assert ("apply_settings",) in window.engine.calls
        dlg.refresh()
        assert "Server active on UDP port 1567 - 1 client" in dlg.state.text()
        assert "packet format version 45" in dlg.state.text()
        assert dlg.clients.rowCount() == 1 and dlg.clients.item(0, 0).text() == "192.168.1.100:1567"
        assert [dlg.clients.horizontalHeaderItem(k).text() for k in range(dlg.clients.columnCount())] == [
            "Client", "Params", "Time-out", "Connected since", "Last request", "Blocks sent"]
        assert dlg.clients.item(0, 1).text() == "B" and dlg.clients.item(0, 2).text() == "177 s"   # count-down
        assert "Added client 192.168.1.100:1567" in dlg.control.toPlainText()
        assert "#4320" in dlg.block_tx.toPlainText() and "KAND HN0JZ0" in dlg.block_tx.toPlainText()   # Block Tx
        assert ":1567" in dlg.how.text() and "Add UDP Server" in dlg.how.text() and "GCFSEND:B" in dlg.how.text()
        # version 40 for an older receiver; "Channels up to" 0 = status blocks only (2.4.0)
        dlg.protocol.setCurrentIndex(dlg.protocol.findData(40))
        dlg.max_rate.setValue(0)
        assert dlg.max_rate.text() == "0 - status blocks only, no data"
        assert dlg.apply()
        assert window.config.get("gcf_server")["protocol"] == 40 and window.config.get("gcf_server")["max_rate"] == 0
        dlg.protocol.setCurrentIndex(dlg.protocol.findData(45))
        dlg.max_rate.setValue(500)
        assert dlg.apply() and window.config.get("gcf_server")["protocol"] == 45
        window._update_status(window.engine.status(), [])
        assert "Data server :1567 - 1 client" in window.st["gcf_server"].text()
        # the SeedLink tab: on by default (port 18000), its clients and what they asked for
        # (2.7.0: two tabs - receiving moved to the Sources panel)
        assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == ["Send - GCF over UDP",
                                                                         "Send - SeedLink over TCP"]
        assert dlg.sl_enabled.isChecked() and dlg.sl_port.text() == "18000"
        assert "Server active on TCP port 18000 - 1 client" in dlg.sl_state.text()
        assert dlg.sl_clients.item(0, 0).text() == "127.0.0.1:50555" and dlg.sl_clients.item(0, 3).text() == "99"
        assert "streaming *" in dlg.sl_control.toPlainText()
        assert ":18000" in dlg.sl_how.text()
        # the disk buffer: 2 days by default, its size, folder and how far back it reaches
        assert dlg.sl_days.value() == 2
        text = dlg.sl_buffer.text()
        assert "Disk buffer: 2.6 GB" in text and "ServerBuffer" in text and "Kept 2 days" in text
        assert "recordings are never touched" in text
        # a wrong SeedLink port shows its tab and says why; nothing is saved
        dlg.tabs.setCurrentIndex(0)
        dlg.sl_port.setText("58772")                      # the Gecko receiver's port
        assert not dlg.apply() and dlg.tabs.currentIndex() == 1 and "Gecko" in dlg.error.text()
        dlg.sl_port.setText("abc")
        assert not dlg.apply() and "not a number" in dlg.error.text()
        assert window.config.get("seedlink_server")["port"] == 18000
        # switched off and on another port: saved (Listen on / Organization kept) and applied
        org = window.config.get("seedlink_server").get("organization")
        dlg.sl_port.setText("18001")
        dlg.sl_enabled.setChecked(False)
        assert dlg.apply()
        s = window.config.get("seedlink_server")
        assert s["enabled"] is False and s["port"] == 18001 and s["organization"] == org and s["bind"]
        dlg.refresh()
        assert "SeedLink server is off" in dlg.sl_state.text() and dlg.sl_clients.rowCount() == 0
        dlg.sl_enabled.setChecked(True)
        dlg.sl_port.setText("18000")
        assert dlg.apply() and window.config.get("seedlink_server")["enabled"] is True
        dlg.sl_days.setValue(5)
        assert dlg.apply() and window.config.get("seedlink_server")["buffer_days"] == 5
        dlg.refresh()
        assert "Kept 5 days" in dlg.sl_buffer.text()
        dlg.sl_days.setValue(0)
        assert dlg.sl_days.text() == "off (memory only)"
        assert dlg.apply() and window.config.get("seedlink_server")["buffer_days"] == 0
        dlg.refresh()
        assert dlg.sl_buffer.text().startswith("Disk buffer off")
        dlg.sl_days.setValue(2)
        assert dlg.apply()
    finally:
        dlg.close()


def test_data_server_send_to_a_computer_added_by_hand(qapp, window):
    """GCF tab: type another computer's IP (and port), Add: saved at once, applied, listed as
    added by hand (waiting while the server is off); wrong input says why; only computers added
    by hand can be removed. The SeedLink tab explains why it has no Add."""
    dlg = window.open_data_server()
    try:
        assert not window.config.get("gcf_server").get("clients")
        assert "Other computers appear by themselves" in dlg.clients_hint.text()
        assert dlg.clients.selectionMode() != dlg.clients.SelectionMode.NoSelection
        assert not dlg.add_button.autoDefault() and not dlg.remove_button.autoDefault()   # Enter elsewhere: no Add
        for ip, port, says in (("", "", "Type the other computer's IP address"),
                               ("my-pc", "", "is not an IP address"),
                               ("192.168.1.20", "0", "from 1 to 65535")):
            dlg.add_ip.setText(ip)
            dlg.add_port.setText(port)
            assert not dlg.add_client() and says in dlg.error.text()
        assert not window.config.get("gcf_server").get("clients")
        # the GCF server is off: it offers to switch it on (2.4.0: before, a computer added to a server
        # that was off got nothing and only a note said so); "No": saved and listed, it waits
        asked = []
        dlg.ask_switch_on = lambda key: asked.append(key) or False
        calls = len(window.engine.calls)
        dlg.add_ip.setText("192.168.1.20")
        dlg.add_port.setText("")
        assert dlg.add_client()
        assert asked == ["192.168.1.20:1567"] and not dlg.enabled.isChecked()
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.20:1567"]
        assert ("apply_settings",) in window.engine.calls[calls:]
        assert dlg.add_ip.text() == "" and "once the GCF server is on" in dlg.add_note.text()
        dlg.refresh()
        rows = [[dlg.clients.item(r, k).text() for k in range(6)] for r in range(dlg.clients.rowCount())]
        assert rows == [["192.168.1.20:1567", "(added by hand)", "None", "-", "waiting: the GCF server is off", "0"]]
        assert "The GCF server is off, so the 1 computer below gets nothing" in dlg.state.text()
        dlg.add_ip.setText("192.168.1.20:1567")
        assert not dlg.add_client() and "already in the list" in dlg.error.text()
        # Edit: the address of a computer added by hand (saved at once); a wrong one says why
        dlg.refresh()
        dlg.clients.selectRow(0)
        assert not dlg.edit_client("my-pc") and "is not an IP address" in dlg.error.text()
        assert dlg.edit_client("192.168.1.21:1568") and "changed to 192.168.1.21:1568" in dlg.add_note.text()
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.21:1568"]
        dlg.refresh()
        dlg.clients.selectRow(0)
        assert dlg.edit_client("192.168.1.20") and window.config.get("gcf_server")["clients"] == ["192.168.1.20:1567"]
        dlg.clients.clearSelection()
        assert not dlg.edit_client("10.0.0.1") and "Select a computer" in dlg.error.text()
        # the server on: it gets data without asking, beside a computer that asked by itself
        dlg.enabled.setChecked(True)
        assert dlg.apply()
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.20:1567"]   # Apply keeps the list
        dlg.add_ip.setText("10.8.0.50")
        dlg.add_port.setText("1600")
        assert dlg.add_client() and "gets all data from now on" in dlg.add_note.text()
        dlg.refresh()
        rows = {dlg.clients.item(r, 0).text(): (dlg.clients.item(r, 1).text(), dlg.clients.item(r, 2).text(),
                                                dlg.clients.item(r, 4).text())
                for r in range(dlg.clients.rowCount())}
        assert rows == {"192.168.1.100:1567": ("B", "177 s", "3 s ago"),
                        "192.168.1.20:1567": ("B (added by hand)", "None", "sent without asking"),
                        "10.8.0.50:1600": ("B (added by hand)", "None", "sent without asking")}
        assert not dlg.edit_button.autoDefault()
        dlg.clients.selectRow([dlg.clients.item(r, 0).text() for r in range(dlg.clients.rowCount())].index(
            "192.168.1.100:1567"))
        assert not dlg.edit_client("10.0.0.9") and "was not added by hand" in dlg.error.text()
        # Remove: nothing selected / one that asked by itself / one added by hand
        dlg.clients.clearSelection()
        assert not dlg.remove_client() and "Select a computer" in dlg.error.text()
        row = {dlg.clients.item(r, 0).text(): r for r in range(dlg.clients.rowCount())}
        dlg.clients.selectRow(row["192.168.1.100:1567"])
        assert not dlg.remove_client() and "was not added by hand" in dlg.error.text()
        dlg.clients.selectRow(row["10.8.0.50:1600"])
        dlg.refresh()                                     # the selection survives a refresh
        assert dlg.clients.item(dlg.clients.selectionModel().selectedRows()[0].row(), 0).text() == "10.8.0.50:1600"
        assert dlg.remove_client() and "removed" in dlg.add_note.text()
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.20:1567"]
        # 2.7.0: the SeedLink port is refused here (that is the SeedLink tab's job)
        dlg.add_ip.setText("10.8.0.22")
        dlg.add_port.setText("18000")
        assert not dlg.add_client() and "SeedLink port" in dlg.error.text() and "SeedLink over TCP" in dlg.error.text()
        dlg.add_port.setText("")
        dlg.add_ip.setText("")
        window.config.update_section("gcf_server", {"clients": ["192.168.1.20:1567", "10.8.0.22:18000"]})
        dlg.refresh()
        rows = {dlg.clients.item(r, 0).text(): dlg.clients.item(r, 4).text() for r in range(dlg.clients.rowCount())}
        assert "SeedLink port" in rows["10.8.0.22:18000"]
        window.config.update_section("gcf_server", {"clients": ["192.168.1.20:1567"]})
        dlg.tabs.setCurrentIndex(0)
        dlg.resize(820, 760)
        dlg.show()
        pump(qapp, 0.3)
        os.makedirs(SCREENS, exist_ok=True)
        assert dlg.grab().save(os.path.join(SCREENS, "data_server_send_to.png"))
        # added while the server is off, "Yes": switched on, saved and applied at once
        dlg.enabled.setChecked(False)
        assert dlg.apply() and not window.config.get("gcf_server")["enabled"]
        dlg.ask_switch_on = lambda key: True
        dlg.add_ip.setText("192.168.0.255")                    # a whole subnet (broadcast)
        assert dlg.add_client() and dlg.enabled.isChecked()
        assert window.config.get("gcf_server")["enabled"] is True
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.20:1567", "192.168.0.255:1567"]
        assert "gets all data from now on" in dlg.add_note.text()
    finally:
        dlg.close()


def test_data_server_sends_seedlink_to_a_computer(qapp, window):
    """2.7.0 (the user: "there are no options to add devices / IP on the SeedLink over TCP menu"):
    the SeedLink tab has Send to a computer - Add / Edit / Remove, saved at once and applied -
    and lists what each computer answers; GCF to another computer at the same time is fine."""
    from seiszone.ui.server_window import TAB_SEEDLINK
    dlg = window.open_data_server()
    try:
        dlg.tabs.setCurrentIndex(TAB_SEEDLINK)
        assert dlg.sl_add_port.placeholderText() == "18000"
        assert [dlg.sl_sends.horizontalHeaderItem(k).text() for k in range(dlg.sl_sends.columnCount())] == [
            "Computer", "Name", "State", "Packets sent", "Sending since"]
        for ip, port, says in (("", "", "Type the other computer's IP address"), ("pc", "", "is not an IP address"),
                               ("192.168.1.20", "70000", "from 1 to 65535"),
                               ("255.255.255.255", "", "sends to everybody")):
            dlg.sl_add_ip.setText(ip)
            dlg.sl_add_port.setText(port)
            assert not dlg.add_sl_client() and says in dlg.error.text(), ip
        calls = len(window.engine.calls)
        dlg.sl_add_ip.setText("192.168.1.30")
        dlg.sl_add_port.setText("")
        assert dlg.add_sl_client() and "connects to it and sends all data" in dlg.sl_add_note.text()
        assert window.config.get("seedlink_server")["clients"] == ["192.168.1.30:18000"]
        assert ("apply_settings",) in window.engine.calls[calls:]
        dlg.sl_add_ip.setText("192.168.1.30")
        assert not dlg.add_sl_client() and "already in the list" in dlg.error.text()
        dlg.refresh()
        assert dlg.sl_sends.rowCount() == 1
        assert [dlg.sl_sends.item(0, k).text() for k in range(4)] == [
            "192.168.1.30:18000", "PC-3", "sending - to SeismoVerse on PC-3", "555"]
        # Apply keeps the list; GCF to another computer at the same time
        dlg.enabled.setChecked(True)
        dlg.add_ip.setText("192.168.1.40")
        assert dlg.add_client()
        assert dlg.apply()
        assert window.config.get("seedlink_server")["clients"] == ["192.168.1.30:18000"]
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.40:1567"]
        # Edit and Remove the selected computer
        dlg.refresh()
        dlg.sl_sends.selectRow(0)
        assert not dlg.edit_sl_client("pc") and "is not an IP address" in dlg.error.text()
        assert dlg.edit_sl_client("192.168.1.31:18001") and "changed to 192.168.1.31:18001" in dlg.sl_add_note.text()
        assert window.config.get("seedlink_server")["clients"] == ["192.168.1.31:18001"]
        dlg.refresh()
        dlg.sl_sends.clearSelection()
        assert not dlg.remove_sl_client() and "Select a computer" in dlg.error.text()
        dlg.sl_sends.selectRow(0)
        dlg.refresh()                                       # the selection survives a refresh
        assert dlg.remove_sl_client() and "drops this PC's channels" in dlg.sl_add_note.text()
        assert window.config.get("seedlink_server")["clients"] == []
        labels = " ".join(w.text() for w in dlg.tabs.widget(TAB_SEEDLINK).findChildren(QLabel))
        assert "Clients (programs that connect by themselves)" in labels and "Computers this PC sends to" in labels
        dlg.sl_add_ip.setText("192.168.1.30")
        assert dlg.add_sl_client()
        dlg.resize(820, 760)
        dlg.show()
        pump(qapp, 0.3)
        os.makedirs(SCREENS, exist_ok=True)
        assert dlg.grab().save(os.path.join(SCREENS, "data_server_seedlink_send.png"))
    finally:
        dlg.close()
    window.config.update_section("seedlink_server", {"clients": []})
    window.config.update_section("gcf_server", {"enabled": False, "clients": []})


def test_data_server_finds_pcs_refuses_the_router_and_asks_the_user(qapp, window):
    """2.6.0 (the user's case: all data went to 192.168.1.1, the Wi-Fi router, and the second PC's
    Receive was off): the router is refused, a router already listed says so, Find lists the
    SeismoVerse PCs and one click sends to / asks one; another PC's request becomes a question,
    and Yes switches Receive on."""
    from PySide6.QtWidgets import QMessageBox
    from seiszone.ui.server_window import TAB_SEEDLINK
    dlg = window.open_data_server()
    try:
        dlg._nets, dlg._routers, dlg._ips = [("192.168.1.102", "255.255.255.0")], ["192.168.1.1"], ["192.168.1.102"]
        dlg.ask_switch_on = lambda key: False
        dlg.add_ip.setText("192.168.1.1")
        dlg.add_port.setText("")
        assert not dlg.add_client() and "router" in dlg.error.text() and "Find SeismoVerse PCs" in dlg.error.text()
        dlg.sl_add_ip.setText("192.168.1.1")
        assert not dlg.add_sl_client() and "router" in dlg.error.text() and dlg.tabs.currentIndex() == TAB_SEEDLINK
        dlg.sl_add_ip.setText("192.168.1.102")
        assert not dlg.add_sl_client() and "this PC" in dlg.error.text()
        assert not window.config.get("gcf_server").get("clients")
        assert not window.config.get("seedlink_server").get("clients")
        # a router already in the list (added with 2.5.0) says so in Clients
        window.config.update_section("gcf_server", {"enabled": True, "clients": ["192.168.1.1:1567"]})
        dlg.refresh()
        rows = {dlg.clients.item(r, 0).text(): dlg.clients.item(r, 4).text() for r in range(dlg.clients.rowCount())}
        assert "ROUTER" in rows["192.168.1.1:1567"]
        window.config.update_section("gcf_server", {"clients": []})
        # Find (Send tab): the PCs found; one click sends to the selected one, on its Receive port
        pc2 = {"ip": "192.168.1.103", "port": 15670, "name": "PC-2", "version": "2.6.0", "send": False,
               "receive": False, "send_port": 1567, "receive_port": 1569, "stations": [], "channels": 0}
        dlg.send_find.find(results=[pc2])
        assert dlg.send_find.table.rowCount() == 1 and dlg.send_find.table.item(0, 1).text() == "PC-2"
        assert dlg.send_find.table.item(0, 3).text() == "off (it is asked)"
        assert "1 SeismoVerse PC found" in dlg.send_find.state.text()
        dlg.send_find.use()
        assert window.config.get("gcf_server")["clients"] == ["192.168.1.103:1569"]
        assert "is asked to switch it on" in dlg.add_note.text()
        dlg.send_find.find(results=[])
        assert "No SeismoVerse PC answered" in dlg.send_find.state.text() and dlg.send_find.table.isHidden()
        # Find (SeedLink tab, 2.7.0): send SeedLink to the selected one, on its SeedLink port
        pc3 = dict(pc2, ip="192.168.1.104", name="PC-3", seedlink_in=False, seedlink_port=18001, stations=["KA.KAND"])
        dlg.sl_find.find(results=[pc3])
        assert [dlg.sl_find.table.horizontalHeaderItem(k).text() for k in range(4)] == [
            "Computer", "Name", "Receive SeedLink", "Stations"]
        assert dlg.sl_find.table.item(0, 2).text() == "off (it is asked)" and dlg.sl_find.table.item(0, 3).text() == "KA.KAND"
        dlg.sl_find.use()
        assert window.config.get("seedlink_server")["clients"] == ["192.168.1.104:18001"]
        assert "is asked to receive it" in dlg.sl_add_note.text()
    finally:
        dlg.close()
    # another PC asks this one to switch its Receive on: one question at a time, Yes switches it on
    window.config.update_section("gcf_client", {"enabled": False})
    window.engine.invites = [{"id": 7, "ip": "192.168.1.102", "want": "receive", "name": "PC-1",
                              "version": "2.6.0", "port": 1567, "time": 0}]
    window._update_status(window.engine.status(), [])
    box = window.invite_box
    assert box is not None and "PC-1 (192.168.1.102)" in box.text() and "Receive it?" in box.text()
    assert "Sources > Receive GCF" in box.text()
    assert box.textFormat() == Qt.PlainText and box.defaultButton() is box.button(QMessageBox.No)
    window._update_status(window.engine.status(), [])
    assert window.invite_box is box
    box.button(QMessageBox.Yes).click()
    assert ("answer_invite", 7, True) in window.engine.calls
    assert window.config.get("gcf_client")["enabled"] is True and window.invite_box is None
    window.engine.invites = [{"id": 8, "ip": "192.168.1.104", "want": "send", "name": "PC-3", "version": "2.6.0",
                              "port": 1567, "time": 0}]
    window._update_status(window.engine.status(), [])
    assert "Send it?" in window.invite_box.text()
    window.invite_box.button(QMessageBox.No).click()
    assert ("answer_invite", 8, False) in window.engine.calls
    window.engine.invites = [{"id": 9, "ip": "192.168.1.105", "want": "seedlink", "name": "PC-4", "version": "2.7.0",
                              "port": 18000, "time": 0}]
    window._update_status(window.engine.status(), [])
    text = window.invite_box.text()
    assert "PC-4 (192.168.1.105)" in text and "SeedLink over TCP" in text and "Sources > Receive SeedLink" in text
    window.invite_box.button(QMessageBox.No).click()
    assert ("answer_invite", 9, False) in window.engine.calls


# --------------------------------------------------------------------------------------------
# 2.0.0: the program is named SeismoVerse
# --------------------------------------------------------------------------------------------

def test_about_shows_the_name_and_version_only(window, qapp):
    from seiszone import APP_NAME
    window.open_about()
    about = window.dialogs["about"]
    text = about.title.text()
    assert APP_NAME == "SeismoVerse" and about.windowTitle() == "About SeismoVerse"
    assert f"version {VERSION}" in text and "SeismoVerse" in text
    assert "Live seismic data acquisition, viewing and recording" in text
    everything = " ".join(w.text() for w in about.findChildren(QLabel))
    for gone in ("Author", "Supported", "Arnab", "Rohit", "Owner", "Email", "@", "Open standards", "Folders",
                 "Settings and state", "StationXML", "Guralp", "Kelunji", "\u00a9", "Copyright"):
        assert gone not in everything, gone
    assert not [b for b in about.findChildren(QPushButton) if b.text() == "Open"]
    about.reject()


def test_about_in_the_arnab_edition_shows_the_owner(window, monkeypatch):
    """2.7.5: the Arnab edition names its owner in About, with the two email addresses on the lines
    below (and nothing else changes)."""
    from seiszone import edition
    monkeypatch.setattr(edition, "current", lambda: edition.EDITIONS["arnab"])
    window.open_about()
    about = window.dialogs["about"]
    text = about.title.text()
    assert "<br>Owner: Arnab Kole<br>Email: arnabkole91@gmail.com<br>Email: initiativea06@gmail.com" in text and f"version {VERSION}" in text
    assert about.title.textInteractionFlags() & Qt.TextSelectableByMouse     # the address can be copied
    assert "Live seismic data acquisition, viewing and recording" in text
    everything = " ".join(w.text() for w in about.findChildren(QLabel))
    for gone in ("Author", "Supported", "Rohit"):
        assert gone not in everything, gone
    about.reject()


def test_about_in_the_arnab_edition_shows_the_copyright(window, monkeypatch, qapp):
    """2.7.5: whoever opens About sees that the program is protected by copyright. Qt's licence (LGPL
    version 3, section 4c) asks for its own copyright beside it, and where the licence texts are."""
    from seiszone import edition
    arnab = edition.EDITIONS["arnab"]
    monkeypatch.setattr(edition, "current", lambda: arnab)
    window.open_about()
    pump(qapp, 0.2)
    about = window.dialogs["about"]
    text = about.notice.text()
    assert about.notice.isVisible() and about.notice.wordWrap()
    assert "Copyright \u00a9 2026 Arnab Kole. All rights reserved." in text
    assert "Indian Copyright Act, 1957" in text and "written permission" in text
    assert "The Qt Company" in text and "LGPL" in text and "Help &gt; Open-source licences" in text
    assert "regist" not in text.lower()
    assert about.notice.height() >= about.notice.heightForWidth(about.notice.width())      # no line is cut off
    about.reject()


def test_help_opens_the_open_source_licences(window, monkeypatch, tmp_path):
    from seiszone.ui import main_window
    helps = [a for a in window.menuBar().actions() if a.text() == "&Help"][0].menu()
    act = [a for a in helps.actions() if a.text() == "Open-source licences"]
    assert len(act) == 1
    opened = []
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toLocalFile())))
    path = tmp_path / "open_source_licences.txt"
    path.write_text("x")
    monkeypatch.setattr(main_window, "licences_path", lambda: str(path))
    window.open_licences()
    assert opened == [str(path).replace("\\", "/")]


def test_licences_file_is_found_beside_the_program(monkeypatch, tmp_path):
    from seiszone.ui import main_window
    monkeypatch.setattr(main_window.sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / "docs").mkdir()
    path = tmp_path / "docs" / "open_source_licences.txt"
    path.write_text("x")
    assert main_window.licences_path() == str(path)


def test_new_pcs_get_seismoverse_folders_and_old_ones_keep_theirs(monkeypatch, tmp_path):
    """A new PC: SeismoVerse folders. A PC that ran SeisZone keeps each folder of the old name
    it has (nothing moved); once a SeismoVerse folder exists it is used."""
    from seiszone import DATA_FOLDER, LEGACY_DATA_FOLDER, logsetup, paths
    monkeypatch.delenv("SEISZONE_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home" / "Documents").mkdir(parents=True)
    assert (DATA_FOLDER, LEGACY_DATA_FOLDER) == ("SeismoVerse", "SeisZone")
    assert logsetup.LOG_FILE == "seismoverse.log"
    # a new PC
    assert paths.config_dir() == str(tmp_path / "Roaming" / "SeismoVerse")
    assert paths.log_dir() == str(tmp_path / "Local" / "SeismoVerse" / "logs")
    assert paths.server_buffer_dir() == str(tmp_path / "Local" / "SeismoVerse" / "ServerBuffer")
    assert paths.documents_dir() == str(tmp_path / "home" / "Documents" / "SeismoVerse")
    # a PC of an earlier version: its folders stay in use
    for parent in (tmp_path / "Roaming", tmp_path / "Local", tmp_path / "home" / "Documents"):
        (parent / "SeisZone").mkdir(parents=True)
    assert paths.config_dir() == str(tmp_path / "Roaming" / "SeisZone")
    assert paths.log_dir() == str(tmp_path / "Local" / "SeisZone" / "logs")
    assert paths.documents_dir() == str(tmp_path / "home" / "Documents" / "SeisZone")
    # a SeismoVerse folder that exists wins
    (tmp_path / "Roaming" / "SeismoVerse").mkdir()
    assert paths.config_dir() == str(tmp_path / "Roaming" / "SeismoVerse")
    assert (tmp_path / "Roaming" / "SeisZone").is_dir()          # nothing removed


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_autostart_entry_of_the_old_program_is_taken_over(monkeypatch, tmp_path):
    """The installed SeismoVerse.exe replaces the "SeisZone" Run value that starts the old
    SeisZone.exe, also while that file still exists."""
    import winreg
    parent = rf"Software\SeisZoneTest_{uuid.uuid4().hex[:8]}"
    key = parent + r"\Run"
    monkeypatch.setattr(app_mod, "RUN_KEY", key)
    old = tmp_path / "SeisZone.exe"
    old.write_bytes(b"")
    new = tmp_path / "SeismoVerse.exe"
    new.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(new))
    assert app_mod.RUN_VALUE == "SeisZone"
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, app_mod.RUN_VALUE, 0, winreg.REG_SZ, f'"{old}" --minimized')
        assert app_mod.refresh_autostart()
        assert app_mod.current_autostart_command() == f'"{new}" --minimized'
    finally:
        for k in (key, parent):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass


# --------------------------------------------------------------------------------------------
# windows stay on the screen (ui/screen_fit.py)
# --------------------------------------------------------------------------------------------
def test_a_window_never_starts_above_or_beyond_the_screen(qapp):
    """The user's case: 1920 x 1080 at 125 % leaves 1536 x 824 points; the Data server window
    had its title bar above the top edge. fit_to_screen shrinks a window to the free area and
    moves its frame (title bar included) inside."""
    from PySide6.QtCore import QRect
    from seiszone.ui import screen_fit
    avail = QRect(0, 0, 1536, 824)
    dlg = QDialog()
    try:
        for x, y, w, h in ((385, -150, 760, 1000),       # above the top and taller than the screen
                           (-300, 100, 760, 600),         # off the left side
                           (1200, 500, 760, 600),         # off the right side and the bottom
                           (100, 100, 2000, 600)):        # wider than the screen
            dlg.setGeometry(x, y, w, h)
            assert screen_fit.fit_to_screen(dlg, avail)
            g = dlg.geometry()                          # offscreen: no frame, so this is the frame's place
            assert g.top() >= avail.top() and g.x() >= avail.left(), (x, y, w, h, g.getRect())
            # room is kept for the title bar Windows adds above the window
            assert g.y() + g.height() + screen_fit.TITLE_GUESS <= avail.bottom() + 1, (x, y, w, h, g.getRect())
            assert g.right() <= avail.right(), (x, y, w, h, g.getRect())
        dlg.setGeometry(385, 102, 760, 600)               # already fine: left alone
        assert not screen_fit.fit_to_screen(dlg, avail) and dlg.geometry().getRect() == (385, 102, 760, 600)
    finally:
        dlg.deleteLater()


def test_data_server_window_fits_and_scrolls(qapp, window):
    """The Data server window opens inside the screen and its tabs scroll, so a small screen or
    long texts never push its title bar out of reach; the same for a dialog opened from the
    main window."""
    from PySide6.QtWidgets import QScrollArea
    dlg = window.open_data_server()
    try:
        pump(qapp, 0.2)
        avail = dlg.screen().availableGeometry()
        g = dlg.frameGeometry()
        assert avail.contains(g), (g.getRect(), avail.getRect())
        assert all(isinstance(dlg.tabs.widget(i), QScrollArea) for i in range(dlg.tabs.count()))
        assert dlg.minimumSize().height() <= 400 and dlg.sizeHint().height() < 600
        # far off the screen and too tall: back inside when it is opened again
        dlg.setGeometry(100, -200, 760, avail.height() + 300)
        from seiszone.ui.screen_fit import fit_to_screen
        fit_to_screen(dlg)
        assert dlg.geometry().top() >= avail.top() and dlg.geometry().bottom() <= avail.bottom()
    finally:
        dlg.close()
    settings = window.open_settings()
    try:
        pump(qapp, 0.2)
        assert settings.screen().availableGeometry().contains(settings.frameGeometry())
    finally:
        settings.reject()


# --------------------------------------------------------------------------------------------
# updates (ui/update_dialog.py; GitHub is never asked: updater.latest_release is replaced)
# --------------------------------------------------------------------------------------------
def _release(version="9.1.0"):
    from seiszone.core.updater import Release
    return Release(version=version, tag=f"v{version}", title=f"SeismoVerse {version}", notes="## New\n* faster",
                   setup_url="http://127.0.0.1:9/x.exe", setup_size=70_000_000, sha256="0" * 64,
                   page_url="https://github.com/o/r/releases/tag/v" + version)


def test_check_for_updates_from_the_help_menu(qapp, window, monkeypatch):
    from seiszone.core import updater
    from seiszone.ui import update_dialog
    assert window.act_updates.text() == "Check for updates..."
    helps = [m for m in window.menuBar().findChildren(type(window.window_menu)) if m.title() == "&Help"]
    assert helps and window.act_updates in helps[0].actions()
    assert window.check_updates_at_start() is None                  # tests: never automatic
    said = []
    monkeypatch.setattr(update_dialog.QMessageBox, "information", lambda *a: said.append(a[2]))
    monkeypatch.setattr(update_dialog, "say_newest",
                        lambda w: said.append(f"SeismoVerse {VERSION} is the newest version."))

    def run(manual=True):
        window.check_updates(manual=manual)
        end = time.time() + 5
        while getattr(window, "_update_check", None) is not None and time.time() < end:
            pump(qapp, 0.05)

    # up to date
    monkeypatch.setattr(updater, "latest_release", lambda: _release(VERSION))
    run()
    assert said[-1] == f"SeismoVerse {VERSION} is the newest version."
    assert window.config.get("updates")["last_check"] > 0
    # no connection: said when asked by hand, silent at start
    def fail():
        raise updater.UpdateError("The update check did not work: no connection to GitHub (offline).")
    monkeypatch.setattr(updater, "latest_release", fail)
    run()
    assert "no connection to GitHub" in said[-1]
    n = len(said)
    run(manual=False)
    assert len(said) == n
    # a newer version: the update window opens
    monkeypatch.setattr(updater, "latest_release", lambda: _release("9.1.0"))
    run()
    dlg = window.dialogs.get("update")
    try:
        assert dlg is not None and dlg.isVisible() and not dlg.isModal()
        assert "SeismoVerse 9.1.0 is available" in dlg.findChildren(QLabel)[0].text()
        assert "faster" in dlg.notes.toPlainText() and "70 MB" in dlg.info.text()
        dlg.skip()                                                   # Skip this version
        assert window.config.get("updates")["skip"] == "9.1.0"
    finally:
        dlg.close()
    # skipped: not offered at start, but still shown when asked by hand
    pump(qapp, 0.1)
    run(manual=False)
    assert window.dialogs.get("update") is None
    run(manual=True)
    assert window.dialogs.get("update") is not None
    window.dialogs["update"].close()


def test_whats_new_in_the_help_menu_and_after_check_for_updates(qapp, window, monkeypatch):
    """2.7.4, the user: a Help item with the changelog of the last version; Check for updates
    that finds nothing newer offers it too."""
    from seiszone import whats_new
    from seiszone.core import updater
    assert window.act_whats_new.text() == "What's new"
    helps = [m for m in window.menuBar().findChildren(type(window.window_menu)) if m.title() == "&Help"]
    acts = [a for a in helps[0].actions() if a.text()]
    assert [a.text() for a in acts][:3] == ["User guide", "What's new", "Log folder"]
    window.act_whats_new.trigger()
    dlg = window.dialogs.get("whats_new")
    try:
        assert dlg is not None and dlg.isVisible() and not dlg.isModal()
        shown = dlg.text.toPlainText()
        assert f"What's new in SeismoVerse {VERSION}" in shown and "Earlier versions" in shown
        assert whats_new.notes(VERSION) and "is now called Start" in shown      # the 2.7.4 entry, as text
        assert window.open_whats_new() is dlg                       # a second time: the same window
    finally:
        dlg.close()
    pump(qapp, 0.1)
    assert window.dialogs.get("whats_new") is None
    # Help > Check for updates with nothing newer: says so, and its What's new button opens it
    monkeypatch.setattr(updater, "latest_release", lambda: _release(VERSION))
    window.check_updates(manual=True)
    end = time.time() + 5
    while getattr(window, "_update_check", None) is not None and time.time() < end:
        pump(qapp, 0.05)
    box = window._newest_box
    assert box.isVisible() and box.text() == f"SeismoVerse {VERSION} is the newest version."
    box.whats_new_button.click()                                    # closes the box, opens What's new
    pump(qapp, 0.1)
    assert window._newest_box is None
    dlg = window.dialogs.get("whats_new")
    assert dlg is not None and dlg.isVisible()
    dlg.close()
    pump(qapp, 0.1)


def test_update_window_downloads_checks_and_starts_the_installer(qapp, window, monkeypatch):
    from seiszone.core import updater
    from seiszone.ui.update_dialog import UpdateDialog
    started = []
    monkeypatch.setattr(updater, "download", lambda rel, progress=None, cancelled=None:
                        (progress(35_000_000, 70_000_000), r"C:\Temp\SeismoVerseSetup-9.1.0.exe")[1])
    monkeypatch.setattr(updater, "start_installer", lambda path: started.append(path))
    dlg = UpdateDialog(_release(), window.config, window)
    dlg.show()
    try:
        dlg.install()
        end = time.time() + 5
        while dlg.job is not None and time.time() < end:
            pump(qapp, 0.05)
        assert started == [r"C:\Temp\SeismoVerseSetup-9.1.0.exe"]
        assert "allow it when Windows asks" in dlg.status.text() and not dlg.install_button.isEnabled()
        # a download that fails says why and offers the button again
        dlg2 = UpdateDialog(_release(), window.config, window)

        def bad(rel, progress=None, cancelled=None):
            raise updater.UpdateError("The downloaded installer does not match its published checksum.")
        monkeypatch.setattr(updater, "download", bad)
        dlg2.install()
        end = time.time() + 5
        while dlg2.job is not None and time.time() < end:
            pump(qapp, 0.05)
        assert "does not match" in dlg2.status.text() and dlg2.install_button.isEnabled()
        assert len(started) == 1
        dlg2.close()
    finally:
        dlg.close()


def test_automatic_update_check_also_while_running(qapp, window, monkeypatch):
    """2.3.0: the automatic check also runs while SeismoVerse keeps running (ui.app asks every
    hour, GitHub is asked at most once a day), never beside a running check or an open update
    window."""
    from seiszone.core import updater
    assert app_mod.UPDATE_RECHECK_MS == 3600 * 1000 and updater.CHECK_EVERY < 24 * 3600
    monkeypatch.setattr(updater, "automatic_check_allowed", lambda cfg: True)
    asked = []
    monkeypatch.setattr(updater, "latest_release", lambda: asked.append(1) or _release("9.1.0"))
    window._update_check = object()
    assert window.check_updates_at_start() is None and not asked       # a check is still running
    window._update_check = None
    assert window.check_updates_at_start() is not None
    end = time.time() + 5
    while "update" not in window.dialogs and time.time() < end:
        pump(qapp, 0.05)
    try:
        assert "update" in window.dialogs and asked == [1]
        assert window.check_updates_at_start() is None and asked == [1]  # the update window is open
    finally:
        window.dialogs["update"].close()
        pump(qapp, 0.1)


def test_update_check_setting(qapp, window):
    window.config.update_section("updates", {"last_check": 123.0, "skip": "9.0.0"})
    dlg = window.open_settings()
    try:
        assert dlg.update_check.isChecked() and "once a day" in dlg.update_check.text()
        dlg.update_check.setChecked(False)
        dlg.accept()
        u = window.config.get("updates")
        assert u["check"] is False and u["last_check"] == 123.0 and u["skip"] == "9.0.0"   # the rest kept
    finally:
        dlg.close()
