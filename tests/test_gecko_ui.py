"""A Kelunji Gecko in the windows (2.7.7): Add source by IP address and port, its station name, the
rows of the Sources list and the status bar. The detection is a fake; nothing touches the network."""

import copy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMessageBox
from test_ui_dialogs import (channel, child_rows, detect, dot, fake_probe, make_engine, pump, qapp,  # noqa: F401
                             row, seedlink_instrument)

from seiszone.core import probe as probe_mod
from seiszone.ui.add_source_dialog import AddSourceDialog
from seiszone.ui.sources_panel import C_ADDR, C_KIND, C_NAME, C_STATE, SourcesPanel


def gecko_instrument(host="192.168.1.51", serial="02000143", sta="SMR03", locs=("00",), site="Tank Hill"):
    inst = probe_mod.Instrument(host)
    inst.method, inst.port = "gecko", 58772
    inst.stations = [{"net": "SS", "sta": sta, "desc": site, "channels": [
        channel(loc, c, 100.0, units="") for loc in locs for c in ("HNE", "HNN", "HNZ")]}]
    inst.details = {"product": "Kelunji Gecko", "serial": serial, "site": site, "loc": locs[0]}
    return inst


def source(host="192.168.1.50", serial="02000142", sta="SMR03", name="First Hill", **kw):
    return {"kind": "gecko", "host": host, "port": 58772, "name": name,
            "gecko": {"serial": serial, "net": "SS", "sta": sta, "loc": "00", "desc": name}, **kw}


def answers(monkeypatch, *says):
    """The user's answers to the next questions; returns the texts that were asked."""
    asked, says = [], list(says)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(a[2]) or says.pop(0)))
    return asked


@pytest.fixture
def found(make_engine, qapp, monkeypatch):                                                    # noqa: F811
    """The dialog after Detect has found `inst`. prepare(engine): the settings before; calling: a
    Gecko 0000A1B2 named SS.SMR03 calls this PC from 10.10.100.254."""
    def show(inst, prepare=None, calling=False):
        engine = make_engine(with_source=False)
        if not calling:
            with_status(engine, lambda st: st["gecko"].update(links=[]))
        if prepare:
            prepare(engine)
        engine.calls.clear()
        fake_probe(monkeypatch, inst)
        dlg = AddSourceDialog(engine, engine.config)
        detect(qapp, dlg, f"{inst.host}:58772")
        return engine, dlg
    return show


def kinds(engine):
    return [c[0] for c in engine.calls]


# ============================================================================ Add source

def test_a_gecko_is_added_with_its_address_and_port(found, qapp):                             # noqa: F811
    engine, dlg = found(gecko_instrument())
    assert dlg.state == "found" and dlg.name.text() == "Tank Hill"
    assert dlg.names_box.isVisible() and dlg.gecko_names() == ("SS", "SMR03", "00")
    assert not dlg.names_warning.isVisible()
    assert all(r.checkState(0) == Qt.Checked and not r.text(3) for r in child_rows(dlg).values())
    dlg.add_button.click()
    assert dlg.result() == QDialog.Accepted and kinds(engine) == ["add_source"]
    src = engine.config.sources()[0]
    assert (src["kind"], src["host"], src["port"], src["name"]) == ("gecko", "192.168.1.51", 58772, "Tank Hill")
    assert src["gecko"]["serial"] == "02000143" and src["gecko"]["skip"] == [] and "stations" not in src


def test_only_a_gecko_has_the_name_boxes(make_engine, qapp, monkeypatch):                     # noqa: F811
    engine = make_engine(with_source=False)
    fake_probe(monkeypatch, seedlink_instrument())
    dlg = AddSourceDialog(engine, engine.config)
    detect(qapp, dlg, "10.8.0.182")
    assert dlg.state == "found" and not dlg.names_box.isVisible() and not dlg.names_warning.isVisible()


def test_channels_can_be_left_out(found):
    engine, dlg = found(gecko_instrument())
    child_rows(dlg)["00.HNN"].setCheckState(0, Qt.Unchecked)
    dlg.add()
    assert engine.config.sources()[0]["gecko"]["skip"] == [["00", "HNN"]]


def test_a_name_that_is_used_already_is_reported_and_can_be_changed(found, monkeypatch):
    engine, dlg = found(gecko_instrument(), lambda e: e.config.add_source(source()))
    text = dlg.names_warning.text()
    assert dlg.names_warning.isVisible()
    assert dlg.focusWidget() is dlg.sta_edit and dlg.sta_edit.selectedText() == "SMR03"
    assert "SS.SMR03" in text and "'First Hill' (192.168.1.50:58772)" in text and "G0143" in text
    asked = answers(monkeypatch, QMessageBox.No)
    dlg.add()                                              # asks; No: nothing is added
    assert "'First Hill'" in asked[0] and dlg.isVisible() and not kinds(engine)
    dlg.sta_edit.setText("gk02")
    assert not dlg.names_warning.isVisible()
    dlg.add()
    assert len(asked) == 1 and dlg.result() == QDialog.Accepted
    assert kinds(engine) == ["name_gecko", "add_source"], "the name must be there before the first record"
    assert engine.config.get("gecko", "rename") == {"02000143": {"sta": "GK02"}}
    assert len(engine.config.sources()) == 2


def test_the_same_name_on_purpose(found, monkeypatch):
    """A recorder that takes the place of a broken one keeps the name of the station."""
    engine, dlg = found(gecko_instrument(), lambda e: e.config.add_source(source()))
    answers(monkeypatch, QMessageBox.Yes)
    dlg.add()
    assert dlg.result() == QDialog.Accepted and kinds(engine) == ["add_source"]


def test_a_gecko_that_calls_this_pc_has_its_name_too(found):
    _engine, dlg = found(gecko_instrument(), calling=True)
    assert dlg.names_warning.isVisible() and "Gecko 0000A1B2, which calls this PC" in dlg.names_warning.text()
    _engine, dlg = found(gecko_instrument(serial="0000A1B2"), calling=True)
    assert not dlg.names_warning.isVisible(), "the same recorder"


def test_names_from_the_naming_table(found):
    engine, dlg = found(gecko_instrument(), lambda e: e.config.update_section(
        "gecko", {"rename": {"2000143": {"net": "XX", "sta": "HILL", "loc": ""}}}))
    assert dlg.gecko_names() == ("XX", "HILL", "")
    for edit, text in ((dlg.net_edit, "SS"), (dlg.sta_edit, "SMR03"), (dlg.loc_edit, "00")):
        edit.setText(text)                                 # back to its own names
    dlg.add()
    assert engine.config.get("gecko", "rename") == {}


def test_a_name_is_needed(found):
    engine, dlg = found(gecko_instrument())
    dlg.sta_edit.clear()
    dlg.add()
    assert "station name" in dlg.error.text() and not kinds(engine)
    assert dlg.sta_edit.maxLength() == 5 and dlg.net_edit.maxLength() == dlg.loc_edit.maxLength() == 2


def test_two_sensors_keep_their_locations(found):
    engine, dlg = found(gecko_instrument(locs=("00", "10")))
    assert not dlg.loc_edit.isEnabled()
    dlg.sta_edit.setText("GK05")
    dlg.add()
    assert engine.config.get("gecko", "rename") == {"02000143": {"sta": "GK05"}}


def test_a_gecko_with_a_new_address_keeps_its_source(found, monkeypatch):
    ids = []
    engine, dlg = found(gecko_instrument(host="192.168.1.77"), lambda e: ids.append(
        e.config.add_source(source(serial="02000143", name="Hill"))["id"]))
    assert not dlg.names_warning.isVisible()               # it is the same recorder
    asked = answers(monkeypatch, QMessageBox.No, QMessageBox.Yes)
    dlg.add()
    assert "'Hill'" in asked[0] and "192.168.1.50:58772" in asked[0] and "192.168.1.77:58772" in asked[0]
    assert dlg.isVisible() and engine.config.sources()[0]["host"] == "192.168.1.50"
    dlg.add()
    (src,) = engine.config.sources()
    assert (src["id"], src["host"]) == (ids[0], "192.168.1.77")


def test_a_gecko_that_does_not_answer_can_be_added_anyway(found):
    nothing = probe_mod.Instrument("192.168.1.51")
    nothing.port, nothing.notes = 58772, ["Nothing answered at 192.168.1.51:58772 (Gecko). TCP Server ..."]
    engine, dlg = found(nothing)
    assert dlg.state == "nothing" and "TCP Server" in dlg.card_summary.text()
    assert dlg.manual_button.text() == "Add anyway as Gecko" and "SeedLink" not in dlg.card_notes.text()
    dlg.manual_button.click()
    (src,) = engine.config.sources()
    assert (src["kind"], src["host"], src["port"]) == ("gecko", "192.168.1.51", 58772)


def test_a_gecko_that_calls_by_itself_need_not_be_added(found):
    nothing = probe_mod.Instrument("10.10.100.254")
    nothing.port = 58772
    _engine, dlg = found(nothing, calling=True)
    assert "already calls this PC" in dlg.card_notes.text() and "0000A1B2" in dlg.card_notes.text()


def test_the_button_says_seedlink_again_for_other_ports(make_engine, qapp, monkeypatch):      # noqa: F811
    engine = make_engine(with_source=False)
    fake_probe(monkeypatch, probe_mod.Instrument("10.8.0.199"))
    dlg = AddSourceDialog(engine, engine.config)
    detect(qapp, dlg, "10.8.0.199:58772")
    assert dlg.manual_button.text() == "Add anyway as Gecko"
    detect(qapp, dlg, "10.8.0.199:16000")
    assert dlg.manual_button.text() == "Add anyway as SeedLink"


# ============================================================================ Sources list, status bar

def with_status(engine, change):
    old = engine.status

    def status():
        st = old()
        change(st)
        return st
    engine.status = status


def test_the_row_of_a_gecko(make_engine):                                                     # noqa: F811
    engine = make_engine(with_source=False)
    src = engine.config.add_source(source())
    hub = copy.copy(engine.hub)
    snap = {k: dict(v, source=src["id"]) for k, v in engine.hub.stats_snapshot().items() if v["net"] == "SS"}
    hub.stats_snapshot = lambda: snap
    engine.hub = hub
    note = {"text": ""}
    with_status(engine, lambda st: st["sources"][src["id"]].update(
        serial="02000142", station="SS.SMR03", sitename="First Hill", note=note["text"]))
    panel = SourcesPanel(engine, engine.config)
    r = row(panel, "First Hill")
    assert (r.text(C_ADDR), r.text(C_KIND), r.text(C_STATE)) == ("192.168.1.50:58772", "Gecko", "Listening")
    assert r.childCount() == 1 and r.child(0).text(C_NAME) == "SS.SMR03" and dot(r) == "ok"
    note["text"] = "same station name as Gecko 02000143"
    panel.refresh()
    assert r.text(C_STATE) == "Listening - same station name as Gecko 02000143"
    panel.tree.setCurrentItem(r)
    assert panel.can_remove() and panel.listen_target() == ("source", src["id"], True)
    assert panel.stop_button.isEnabled()


def test_the_row_of_a_gecko_that_calls_says_so_too(make_engine):                              # noqa: F811
    engine = make_engine(with_source=False)
    with_status(engine, lambda st: st["gecko"]["links"][0].update(note="same station name as Gecko 02000143"))
    hub = copy.copy(engine.hub)
    snap = {k: dict(v, source="gecko:0000A1B2") for k, v in engine.hub.stats_snapshot().items() if v["net"] == "SS"}
    hub.stats_snapshot = lambda: snap
    engine.hub = hub
    panel = SourcesPanel(engine, engine.config)
    assert row(panel, "Gecko").child(0).text(C_STATE) == "Listening - same station name as Gecko 02000143"


def test_the_status_bar_counts_both_kinds(make_engine, qapp):                                 # noqa: F811
    from seiszone.ui.main_window import MainWindow
    engine = make_engine(with_source=False)
    src = engine.config.add_source(source())
    engine.config.add_source(source(host="192.168.1.60", serial="02000160", sta="GK60", enabled=False))
    with_status(engine, lambda st: st["sources"][src["id"]].update(serial="02000142", station="SS.SMR03"))
    window = MainWindow(engine, engine.config)
    window._update_status(engine.status(), [])
    assert window.st["gecko"].text() == "Gecko links: 2"
    assert "192.168.1.50:58772" in window.st["gecko"].toolTip() and "0000A1B2" in window.st["gecko"].toolTip()
    window.close()
