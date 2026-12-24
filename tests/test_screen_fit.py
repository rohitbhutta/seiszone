"""2.7.0, the user's rule: every window and menu must fit every screen resolution. Each window
can be made as small as MIN_SCREEN (800 x 560 points: a 1024 x 768 screen at 125 % with the
taskbar, or a 1024 x 600 netbook) with its buttons still in view - long content scrolls (the
user's case: Add source with 33 stations was 1100 points tall and its Add button was below the
screen) - and every dialog that is shown is moved and shrunk into the screen by itself."""

import os
import time

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog, QDialogButtonBox

os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from seiszone.config import Config  # noqa: E402
from seiszone.ui import screen_fit, theme  # noqa: E402

W, H = screen_fit.MIN_SCREEN


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont("Segoe UI", 9))
    theme.apply(app, "dark")
    return app


@pytest.fixture(scope="module")
def engine(qapp, tmp_path_factory):
    from fake_engine import FakeEngine
    return FakeEngine(Config(str(tmp_path_factory.mktemp("fit") / "config.json")), seconds=60)


def _buttons(dlg):
    """The buttons a user needs to finish the window: those of its button box, or its own row."""
    boxes = [b for b in dlg.findChildren(QDialogButtonBox) if b.isVisibleTo(dlg)]
    if boxes:
        return [b for box in boxes for b in box.buttons() if b.isVisibleTo(dlg)]
    return [b for b in dlg.findChildren(QAbstractButton)
            if b.isVisibleTo(dlg) and b.text() in ("Add", "Cancel", "Close", "Start recording", "OK", "Save")]


def _check(name, dlg, qapp):
    dlg.resize(1400, 1400)
    dlg.show()
    qapp.processEvents()
    screen_fit.fit_to_screen(dlg, QRect(0, 0, W, H))
    qapp.processEvents()
    g = dlg.frameGeometry()                          # the whole window, title bar included
    assert QRect(0, 0, W, H).contains(g), (name, g.getRect())
    buttons = _buttons(dlg)
    assert buttons, name
    for b in buttons:
        top_left = b.mapTo(dlg, QPoint(0, 0))
        r = QRect(top_left, b.size())
        assert dlg.rect().contains(r), (name, b.text(), r.getRect(), dlg.rect().getRect())
    dlg.close()


def _found_33(dlg):
    from seiszone.core.probe import Instrument
    inst = Instrument("10.8.0.137")
    inst.method, inst.port = "seedlink", 18000
    inst.stations = [{"net": "IS", "sta": f"S{i:02d}", "desc": f"STATION {i}",
                      "channels": [{"loc": "1", "cha": c, "rate": None} for c in ("BHZ", "BHN", "BHE")]}
                     for i in range(33)]
    dlg._probe_done(inst)
    assert dlg.state == "found" and dlg.add_button.isEnabled()


def _found_gecko(dlg):
    from seiszone.core.probe import Instrument
    dlg.config.add_source({"kind": "gecko", "host": "192.168.1.50", "port": 58772, "name": "Hill",
                           "gecko": {"serial": "02000142", "net": "SS", "sta": "SMR03"}})
    inst = Instrument("192.168.1.51")
    inst.method, inst.port = "gecko", 58772
    inst.details = {"product": "Kelunji Gecko", "serial": "02000143", "site": "Tank Hill"}
    inst.stations = [{"net": "SS", "sta": "SMR03", "desc": "Tank Hill",
                      "channels": [{"loc": "00", "cha": c, "rate": 100.0} for c in ("HNZ", "HNN", "HNE")]}]
    dlg._probe_done(inst)
    assert dlg.state == "found" and not dlg.names_warning.isHidden()


def test_every_window_fits_a_small_screen(qapp, engine):
    from seiszone.ui.add_source_dialog import AddSourceDialog
    from seiszone.ui.export_dialog import ExportDialog
    from seiszone.ui.external_tools import ExternalToolsDialog
    from seiszone.ui.filter_dialog import FilterDesignDialog
    from seiszone.ui.licence_dialog import LicenceDialog
    from seiszone.ui.main_window import AboutDialog
    from seiszone.ui.record_dialog import RecordDialog
    from seiszone.ui.server_window import DataServerWindow
    from seiszone.ui.settings_dialog import SettingsDialog
    from seiszone.ui.sources_panel import PropertiesDialog
    from seiszone.ui.update_dialog import WhatsNewDialog
    from seiszone.ui.viewer_dialogs import CalibrationDialog, ChannelPickerDialog
    cfg = engine.config
    add = AddSourceDialog(engine, cfg)
    _found_33(add)
    add_gecko = AddSourceDialog(engine, cfg)
    _found_gecko(add_gecko)
    windows = [("Add source, 33 stations found", add), ("Add source, a Gecko found", add_gecko),
               ("Recordings", RecordDialog(engine, cfg)),
               ("Data server", DataServerWindow(engine, cfg)), ("Settings", SettingsDialog(engine, cfg)),
               ("Export", ExportDialog(engine, cfg)), ("About", AboutDialog(cfg)),
               ("Properties", PropertiesDialog("x", {f"k{i}": i for i in range(80)})),
               ("External tools", ExternalToolsDialog(cfg)), ("What's new", WhatsNewDialog()),
               ("Filter", FilterDesignDialog(cfg, lambda *a: None)), ("Activation", LicenceDialog()),
               ("Channels", ChannelPickerDialog(engine, [])),
               ("Calibration", CalibrationDialog(cfg, engine, "WB.KUM.0J.HNZ"))]
    for name, dlg in windows:
        m = dlg.minimumSizeHint().expandedTo(dlg.minimumSize())
        assert m.width() <= W and m.height() <= H - screen_fit.TITLE_GUESS, (name, m.width(), m.height())
        _check(name, dlg, qapp)


def test_about_with_the_copyright_fits_a_small_screen(qapp, engine, monkeypatch):
    from seiszone import edition
    from seiszone.ui.main_window import AboutDialog
    monkeypatch.setattr(edition, "current", lambda: edition.EDITIONS["arnab"])
    dlg = AboutDialog(engine.config)
    m = dlg.minimumSizeHint().expandedTo(dlg.minimumSize())
    assert m.width() <= W and m.height() <= H - screen_fit.TITLE_GUESS, (m.width(), m.height())
    _check("About, Arnab edition", dlg, qapp)


def test_main_and_viewer_windows_shrink_to_a_small_screen(qapp, engine):
    from seiszone.ui.main_window import MainWindow
    from seiszone.ui.viewer_window import ViewerWindow
    for name, w in (("main window", MainWindow(engine, engine.config)),
                    ("viewer", ViewerWindow(engine, engine.config))):
        m = w.minimumSizeHint().expandedTo(w.minimumSize())
        assert m.width() <= W and m.height() <= H - screen_fit.TITLE_GUESS, (name, m.width(), m.height())
        w.close()


def test_a_shown_dialog_is_moved_into_the_screen_by_itself(qapp):
    screen_fit.install(qapp)
    try:
        assert screen_fit.install(qapp) is qapp._seismoverse_fit          # once
        avail = qapp.primaryScreen().availableGeometry()
        dlg = QDialog()
        dlg.setGeometry(avail.left() - 500, avail.top() - 400, avail.width() + 900, avail.height() + 700)
        dlg.show()
        end = time.time() + 1
        while time.time() < end:
            qapp.processEvents()
        g = dlg.geometry()
        assert g.left() >= avail.left() and g.top() >= avail.top(), g.getRect()
        assert g.width() <= avail.width() and g.height() <= avail.height(), g.getRect()
        dlg.close()
    finally:
        screen_fit.uninstall(qapp)       # the other tests size their windows themselves
