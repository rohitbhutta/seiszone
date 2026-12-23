"""The activation window (ui/licence_dialog.py) and the start of an edition that needs activation."""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QMessageBox

from licence_files import KEY, make
from seiszone import edition, licence
from seiszone.config import Config
from seiszone.ui import app as app_mod
from seiszone.ui import theme
from seiszone.ui.licence_dialog import LicenceDialog, ending_soon
from test_ui_shell import _fake_engine_module, _isolate_main, pump


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    theme.apply(app, "dark")
    return app


@pytest.fixture
def arnab(monkeypatch, tmp_path):
    """An edition that needs activation, on a PC where nothing was activated yet."""
    monkeypatch.setenv("SEISZONE_HOME", str(tmp_path))
    monkeypatch.setattr(licence, "PUBLIC_KEYS", (KEY,))
    monkeypatch.setattr(edition, "current", lambda: edition.EDITIONS["arnab"])
    return tmp_path


def _file(folder, code=None, days=None, name="machine-1.lic"):
    now = datetime.now(timezone.utc)
    f = folder / name
    f.write_text(make(code or licence.pc_code(), issued=now - timedelta(hours=1),
                      expires=now + timedelta(days=days) if days is not None else None))
    return str(f)


def _choose(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (path, ""))


def _text(dlg):
    return " ".join(w.text() for w in dlg.findChildren(QLabel))


def test_window_shows_the_code_and_who_to_send_it_to(qapp, arnab):
    dlg = LicenceDialog()
    assert dlg.windowTitle() == "Activate SeismoVerse"
    assert dlg.code.text() == licence.pc_code() and dlg.code.isReadOnly()
    assert "<b>arnabkole91@gmail.com</b> or <b>initiativea06@gmail.com</b>, or to the person" in _text(dlg)
    assert "not activated on this PC" in _text(dlg)
    QApplication.clipboard().clear()
    dlg.copy_button.click()
    assert QApplication.clipboard().text() == licence.pc_code() and dlg.copy_button.text() == "Copied"


def test_right_file_activates(qapp, arnab, monkeypatch):
    dlg = LicenceDialog()
    _choose(monkeypatch, _file(arnab))
    dlg.show()
    dlg.open_button.click()
    assert dlg.result() == QDialog.Accepted and licence.problem() == ""


def test_wrong_file_says_why_and_the_window_stays(qapp, arnab, monkeypatch):
    dlg = LicenceDialog()
    dlg.show()
    _choose(monkeypatch, _file(arnab, code="SV-AAAAAA-BBBBBB-CCCCCC"))
    dlg.open_button.click()
    assert dlg.isVisible() and "another PC" in dlg.status.text() and licence.problem()
    _choose(monkeypatch, "")                                        # the file window was cancelled
    dlg.open_button.click()
    assert dlg.isVisible()
    dlg.reject()


def test_pc_without_a_code(qapp, arnab, monkeypatch):
    monkeypatch.setattr(licence, "this_pc", lambda: {"board": [], "windows": [], "network": []})
    dlg = LicenceDialog()
    assert dlg.code.text() == "" and not dlg.copy_button.isEnabled() and "PC code" in dlg.status.text()


def test_window_on_an_activated_pc_takes_a_new_file(qapp, arnab, monkeypatch):
    licence.install(_file(arnab, days=10))
    dlg = LicenceDialog()
    assert "is activated on this PC until" in _text(dlg)
    dlg.show()
    _choose(monkeypatch, _file(arnab, name="machine-2.lic"))
    dlg.open_button.click()
    assert licence.installed().expires is None


def test_message_when_the_end_is_near(qapp, arnab):
    assert ending_soon() == ""                                      # not activated: the window says it
    licence.install(_file(arnab, days=60))
    assert ending_soon() == ""
    licence.install(_file(arnab, days=5.5))
    assert "in 5 days" in ending_soon() and "Help > Activation" in ending_soon()
    licence.install(_file(arnab, days=0.5))
    assert "within a day" in ending_soon()


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_program_does_not_start_without_activation(qapp, arnab, monkeypatch):
    made, seen = [], {}
    _fake_engine_module(monkeypatch, made)
    _isolate_main(monkeypatch)

    def close_window():
        w = QApplication.activeModalWidget()
        seen["window"] = type(w).__name__
        w.reject()
    QTimer.singleShot(300, close_window)
    try:
        assert app_mod.main([]) == 0
    finally:
        qapp.setQuitOnLastWindowClosed(True)
    assert seen == {"window": "LicenceDialog"} and made == []       # no engine: nothing received or recorded
    again = app_mod.acquire_single_instance(app_mod.MUTEX_NAME)     # the next start is not blocked
    assert again is not None
    app_mod.release_single_instance(again)


@pytest.mark.skipif(sys.platform != "win32", reason="named mutex")
def test_program_starts_after_the_file_is_opened_and_asks_only_once(qapp, arnab, monkeypatch):
    from seiszone.ui.main_window import MainWindow
    made, shown = [], []
    _fake_engine_module(monkeypatch, made)
    _isolate_main(monkeypatch)
    _choose(monkeypatch, _file(arnab, days=3))
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, text, *a: shown.append(text))
    real = LicenceDialog.exec
    asked = []

    def open_the_file(dlg):
        asked.append(dlg)
        QTimer.singleShot(200, dlg.open_button.click)
        return real(dlg)
    monkeypatch.setattr(LicenceDialog, "exec", open_the_file)

    def fake_exec(app):
        pump(app, 0.5)
        win = [w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()][0]
        help_menu = [a.menu() for a in win.menuBar().actions() if a.text() == "&Help"][0]
        assert "Activation..." in [a.text() for a in help_menu.actions()]
        assert win.open_activation().windowTitle() == "Activate SeismoVerse"
        win.dialogs["activation"].reject()
        win.act_quit.trigger()
        pump(app, 0.2)
        return 0
    monkeypatch.setattr(QApplication, "exec", fake_exec)
    try:
        assert app_mod.main([]) == 0
        assert app_mod.main([]) == 0
    finally:
        qapp.setQuitOnLastWindowClosed(True)
    assert len(asked) == 1 and len(made) == 2
    assert len(shown) == 2 and "in 2 days" in shown[0]
    assert os.path.isfile(licence.licence_file()) and Config().load_error in ("", None)


def test_main_edition_has_no_activation_menu(qapp, tmp_path):
    from fake_engine import FakeEngine
    from seiszone.ui.main_window import MainWindow
    cfg = Config(str(tmp_path / "config.json"))
    win = MainWindow(FakeEngine(cfg, seconds=60), cfg)
    help_menu = [a.menu() for a in win.menuBar().actions() if a.text() == "&Help"][0]
    assert not any("Activation" in a.text() for a in help_menu.actions())
    win.close()
