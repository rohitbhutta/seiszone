"""Screenshots of SeismoVerse for the user manual: offscreen Qt, the test suite's synthetic data
(FakeEngine), a temporary SEISZONE_HOME. No instrument, no network, no real settings, and an example
PC code instead of this PC's. Also editions.json: what the manual of each edition says about its
owner, copyright, installer and activation (from seiszone/edition.py)."""
import json
import os
import sys
import tempfile
import time

REPO = sys.argv[1]
OUT = sys.argv[2]
os.environ["SEISZONE_HOME"] = tempfile.mkdtemp(prefix="seismoverse_manual_")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QPA_FONTDIR"] = r"C:\Windows\Fonts"
os.environ["SEISZONE_TIME_CHECK"] = "off"
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "tests"))
os.makedirs(OUT, exist_ok=True)

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from seiszone import VERSION, edition, licence  # noqa: E402
from seiszone.config import Config  # noqa: E402
from seiszone.ui import theme  # noqa: E402

app = QApplication([])
theme.apply(app, "dark")

from fake_engine import FakeEngine  # noqa: E402
from seiszone.ui import server_window  # noqa: E402
server_window.local_addresses = lambda: ["192.168.1.50"]
from seiszone.ui.main_window import MainWindow  # noqa: E402
from seiszone.ui import main_window  # noqa: E402
main_window.keep_on_screen = lambda w: None   # the offscreen screen is only 800 x 600: keep the sizes set here


def pump(seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def tidy_paths(widget):
    """Temporary folders in the pictures read like a normal PC's."""
    from PySide6.QtWidgets import QLineEdit
    for e in widget.findChildren(QLineEdit):
        txt = e.text()
        if "seismoverse_manual" in txt:
            last = txt.replace("/", "\\").rstrip("\\").split("\\")[-1]
            e.setText(r"C:\Users\Station\Documents\SeismoVerse" + "\\" + last)
            e.setCursorPosition(0)


def shot(widget, name, height=None):
    """height: only the top of the widget (the rest is empty)."""
    tidy_paths(widget)
    app.processEvents()
    path = os.path.join(OUT, name)
    picture = widget.grab() if height is None else widget.grab(QRect(0, 0, widget.width(), height))
    assert picture.save(path), path
    print("saved", path)


home = os.environ["SEISZONE_HOME"]
config = Config(os.path.join(home, "config.json"))
config.set("recording", "folder", os.path.join(home, "Recordings"))
engine = FakeEngine(config, seconds=900)
engine.hub.descriptions["WB.KUM"] = "KUMARI"
engine.hub.descriptions["SS.SMR03"] = "NAGDHANIBA"

win = MainWindow(engine, config)
win.resize(1500, 900)
win.show()
pump(2.0)
shot(win, "01_main_window.png")

dlg = win.open_about()
pump(0.4)
shot(dlg, "02_about.png")
dlg.reject()

# every other edition: its About window, and the activation window with an example code
from seiszone.ui.licence_dialog import LicenceDialog  # noqa: E402
main_edition = edition.current
licence.pc_code = lambda pc=None: "SV-7K2MQX-4D9TWB-H3RV6P"
editions = {}
for ed in edition.EDITIONS.values():
    editions[ed.key] = {"owner": ed.owner, "emails": ed.emails, "setup": edition.setup_asset(ed),
                        "activation": ed.activation, "copyright": edition.copyright_line(ed),
                        "terms": edition.copyright_terms(ed), "suffix": ed.setup_suffix}
    if ed.key == "main":
        continue
    edition.current = lambda ed=ed: ed
    dlg = win.open_about()
    pump(0.4)
    shot(dlg, f"02_about_{ed.key}.png")
    dlg.reject()
    if ed.activation:
        dlg = LicenceDialog(win, at_start=True)
        dlg.show()
        pump(0.4)
        shot(dlg, f"12_activate_{ed.key}.png")
        dlg.reject()
    edition.current = main_edition
with open(os.path.join(OUT, "editions.json"), "w", encoding="utf-8") as fh:
    json.dump({"version": VERSION, "editions": editions}, fh, indent=1)

from seiszone.ui.add_source_dialog import AddSourceDialog  # noqa: E402
add = AddSourceDialog(engine, config)
add.edit.setText("10.8.0.182")
add.show()
add.resize(add.width(), 330)
pump(0.4)
shot(add, "03_add_source.png")
add.reject()

# a second Gecko whose station name is used already
from seiszone.core.probe import Instrument  # noqa: E402
first = config.add_source({"kind": "gecko", "host": "192.168.1.51", "port": 58772, "name": "Tank Hill",
                           "gecko": {"serial": "02000142", "net": "SS", "sta": "SMR03", "loc": "00"}})
gecko = Instrument("192.168.1.52")
gecko.method, gecko.port = "gecko", 58772
gecko.details = {"product": "Kelunji Gecko", "serial": "02000143", "site": "River Side"}
gecko.stations = [{"net": "SS", "sta": "SMR03", "desc": "River Side", "channels": [
    {"loc": "00", "cha": c, "rate": 100.0, "units": ""} for c in ("HNE", "HNN", "HNZ")]}]
add = AddSourceDialog(engine, config)
add.edit.setText(gecko.host)
add.port_edit.setText("58772")
add.progress.setPlainText("Trying Kelunji Gecko on 192.168.1.52:58772 ...\nGecko found: serial number 02000143, "
                          "3 channel(s).")
add._started = __import__("time").time() - 3
add._probe_done(gecko)
add.show()
add.resize(add.width(), 740)
pump(0.4)
shot(add, "03b_add_gecko.png")
add.reject()
config.remove_source(first["id"])

sids = sorted(engine.hub.stream_ids())
viewer = win.open_viewer(sids)
viewer.resize(1400, 820)
pump(1.0)
viewer.view._window = 840
viewer.view.redraw()
pump(3.0)
shot(viewer, "04_viewer.png")

rec = win.open_record_dialog()
rec.resize(1000, 760)
pump(0.6)
shot(rec, "05_record.png")
rec.rate_mode.setCurrentIndex(rec.rate_mode.findData("custom"))
rec.rate_value.setValue(150)                       # above the 100 sps channel: the red note
rec.splitter.setSizes([120, 640])
pump(0.4)
rec.new_area.verticalScrollBar().setValue(rec.new_area.verticalScrollBar().maximum())
pump(0.3)
shot(rec, "05b_record_custom.png")
rec.rate_mode.setCurrentIndex(rec.rate_mode.findData("original"))

exp = win.open_export_dialog()
pump(0.6)
shot(exp, "06_export.png")

config.update_section("gcf_server", {"enabled": True, "clients": ["192.168.1.20:1567"]})  # one added by hand
config.update_section("gcf_client", {"enabled": True})
config.update_section("seedlink_in", {"enabled": True})
config.update_section("seedlink_server", {"clients": ["192.168.1.30:18000"]})          # SeedLink to a computer
win.refresh()
pump(0.4)
shot(win.sources, "11_sources.png", height=255)
srv = win.open_data_server()
srv.resize(820, 800)
pump(0.6)
srv.tabs.setCurrentIndex(server_window.TAB_SEEDLINK)
pump(0.4)
shot(srv, "07_data_server_seedlink.png")
srv.tabs.setCurrentIndex(server_window.TAB_GCF)
pump(0.4)
shot(srv, "08_data_server_gcf.png")
srv.sl_find.find(results=[{"ip": "192.168.1.103", "port": 15670, "name": "LAB-PC", "version": "2.7.0",
                            "send": True, "receive": False, "send_port": 1567, "receive_port": 1567,
                            "seedlink_in": False, "seedlink_port": 18000,
                            "stations": ["KA.KAND", "WB.KUM"], "channels": 12}])
srv.tabs.setCurrentIndex(server_window.TAB_SEEDLINK)
pump(0.4)
shot(srv, "08_data_server_seedlink_send.png")

from seiszone.core.updater import Release  # noqa: E402
from seiszone.ui.update_dialog import UpdateDialog  # noqa: E402
NEXT = ".".join(VERSION.split(".")[:2] + [str(int(VERSION.split(".")[2]) + 1)])   # an example newer version
upd = UpdateDialog(Release(version=NEXT, tag=f"v{NEXT}", title=f"SeismoVerse {NEXT}",
                           notes="### What's new\n* Example: a new filter in the viewer\n* Example: faster start\n",
                           setup_url="", setup_size=69_000_000, sha256="0" * 64, page_url=""), config)
upd.show()
pump(0.4)
shot(upd, "10_update.png")
upd.reject()

st = win.open_settings()
pump(0.6)
shot(st, "09_settings.png")
os._exit(0)
