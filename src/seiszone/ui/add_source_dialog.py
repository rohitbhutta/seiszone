"""AddSourceDialog: the user types only the IP address (and, if needed, the port) and gets a
working instrument.

Port box (or "IP:port" in the address field): empty = SeedLink on 18000, the default (and only
when nothing answers there, GCF on 1567); a typed port is used as it is - SeedLink first, then
GCF - so any SeedLink server on any port is found (SeisComP, ringserver, digitisers, another
SeisZone ...). 58772 is a Kelunji Gecko (2.7.7): any number of them, each with its own address.

A Gecko shows its station name as well (network, station, location): two recorders with one name
would become one station, so a name that another instrument of this PC uses is reported, and a
new one goes into the naming table (engine.name_gecko) before the source starts. The same recorder
at a new address keeps its source.

Detect runs core.probe.probe() in a QThread (it may take up to a few minutes over a slow VPN:
SeedLink INFO, a GCF data sample, the instrument's web page and its StationXML). Its progress
lines stream into the dialog; then a result card shows what was found, the channels to read
(ticked by default: every data channel), an editable display name and the notes. Add turns the
choice into a config source with Instrument.to_source(), saves the StationXML and hands the
source to the engine.

When nothing answers, the notes say why and "Add anyway as SeedLink" (on port 58772: "as Gecko")
adds the address as a plain source (every channel) - the engine keeps trying to connect in the
background.
"""

import html
import logging
import time

from PySide6.QtCore import QRegularExpression, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.gecko import name_holder, names_of, serial_key
from ..core.probe import GECKO_PORT
from . import theme
from .screen_fit import scroll_body

log = logging.getLogger("seiszone")

DEFAULT_SEEDLINK_PORT = 18000
NOT_DATA = ("SOH", "LOG", "ACE", "OCF")   # state-of-health / log streams: not ticked by default
CH_ROLE = Qt.UserRole + 1


class ProbeThread(QThread):
    """Runs the probe off the user-interface thread; its log lines arrive as signals."""
    line = Signal(str)
    found = Signal(object)
    failed = Signal(str)

    def __init__(self, probe_fn, text, need_xml, parent=None):
        super().__init__(parent)
        self.probe_fn = probe_fn
        self.text = text
        self.need_xml = need_xml

    def run(self):
        try:
            inst = self.probe_fn(self.text, log=self.line.emit, prefer_direct=True, need_xml=self.need_xml)
        except Exception as e:  # the probe never raises for network trouble; this is a bug or bad text
            log.exception("instrument detection failed for %s", self.text)
            self.failed.emit(str(e) or e.__class__.__name__)
        else:
            self.found.emit(inst)


# Every probe thread is held here until it has ended: a dialog closed during a detection must not
# destroy a thread that is still running (finished ones are dropped when the next one starts).
_RUNNING = set()


def default_ticked(inst, st, ch):
    """Ticked at first: data channels; not state-of-health / log streams, and for GCF only
    streams whose rate is known."""
    if ch.get("cha") in NOT_DATA:
        return False
    return bool(ch.get("rate")) or inst.method == "seedlink"


class AddSourceDialog(QDialog):
    def __init__(self, engine, config, parent=None, initial_text=""):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.inst = None
        self.added_source = None
        self.state = "idle"          # idle -> detecting -> found | nothing
        self._thread = None
        self._started = 0.0
        self._target = ""            # what was typed for the running / last detection
        self._own = ("", "", "")     # the names a found Gecko sends itself
        self.setWindowTitle("Add source")
        self.setWindowIcon(theme.icon("add"))
        self.setMinimumWidth(640)
        c = theme.COLORS

        title = QLabel("Add an instrument or SeedLink server")
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        intro = QLabel("Type its IP address. Leave the port empty for SeedLink on 18000 (the default), or "
                       f"type the port: {GECKO_PORT} for a Kelunji Gecko, or that of any SeedLink or GCF server. "
                       "SeismoVerse finds the stations, channels, sample rates and StationXML by itself.")
        intro.setWordWrap(True)
        intro.setStyleSheet(f"color: {c['muted']};")

        self.edit = QLineEdit(initial_text)
        self.edit.setPlaceholderText("IP address     e.g. 10.8.0.182")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumHeight(30)
        self.edit.setStyleSheet("font-size: 11pt;")
        self.edit.textEdited.connect(self._text_edited)
        self.port_edit = QLineEdit()
        self.port_edit.setPlaceholderText(f"{DEFAULT_SEEDLINK_PORT}")
        self.port_edit.setToolTip(f"Empty: SeedLink on {DEFAULT_SEEDLINK_PORT} (the default; GCF on 1567 only if "
                                  "nothing answers there). "
                                  f"{GECKO_PORT}: a Kelunji Gecko whose USR-W610 is a TCP Server. Any other port: "
                                  "that port is used, SeedLink first, then Gecko and GCF.")
        self.port_edit.setFixedWidth(90)
        self.port_edit.setMinimumHeight(30)
        self.port_edit.setStyleSheet("font-size: 11pt;")
        self.port_edit.textEdited.connect(self._text_edited)
        port_label = QLabel("Port")
        self.detect_button = QPushButton(theme.icon("zoom"), "Detect")
        self.detect_button.setMinimumHeight(30)
        self.detect_button.clicked.connect(self.detect)
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(port_label)
        row.addWidget(self.port_edit)
        row.addWidget(self.detect_button)

        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {c['danger']}; font-weight: 600;")
        self.error.hide()

        # progress: busy bar + the probe's own lines
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setMaximumHeight(14)
        self.busy.setTextVisible(False)
        self.busy.hide()
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet(f"color: {c['muted']};")
        self.progress = QPlainTextEdit()
        self.progress.setReadOnly(True)
        self.progress.setMaximumBlockCount(500)
        self.progress.setFixedHeight(96)
        self.progress.setPlaceholderText("Progress of the detection appears here.")
        self.progress.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 8.5pt;")
        self.tick = QTimer(self)
        self.tick.setInterval(500)
        self.tick.timeout.connect(self._show_elapsed)

        self.card = self._build_card()
        self.card.hide()

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.manual_button = QPushButton("Add anyway as SeedLink")
        self.manual_button.setToolTip("Add the address as a SeedLink source with every channel; SeismoVerse "
                                      "keeps trying to connect in the background")
        self.manual_button.clicked.connect(self.add_manual)
        self.manual_button.hide()
        self.add_button = QPushButton(theme.icon("add"), "Add")
        self.add_button.setEnabled(False)
        self.add_button.clicked.connect(self.add)
        for b in (self.cancel_button, self.manual_button, self.add_button):
            b.setAutoDefault(False)
        self.detect_button.setAutoDefault(False)
        self.detect_button.setDefault(True)   # Enter in the address field starts Detect
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.manual_button)
        buttons.addWidget(self.add_button)

        # 2.7.0: everything above the buttons scrolls, so the dialog fits any screen and Add /
        # Cancel stay in view (a server with 33 stations made it 1100 points tall: Add was below
        # the bottom of the user's screen)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(title)
        lay.addWidget(intro)
        lay.addSpacing(4)
        lay.addLayout(row)
        lay.addWidget(self.error)
        prog = QHBoxLayout()
        prog.addWidget(self.busy, 1)
        prog.addWidget(self.progress_label)
        lay.addLayout(prog)
        lay.addWidget(self.progress)
        lay.addWidget(self.card, 1)
        self.body = scroll_body(body)
        outer = QVBoxLayout(self)
        outer.setSpacing(8)
        outer.addWidget(self.body, 1)
        outer.addLayout(buttons)
        self.resize(720, 640)
        self.edit.setFocus()

    def _build_card(self):
        c = theme.COLORS
        card = QFrame()
        card.setObjectName("resultCard")
        card.setStyleSheet(f"QFrame#resultCard {{ background: {c['panel']}; border: 1px solid {c['border']}; "
                           "border-radius: 6px; }")
        self.card_title = QLabel()
        self.card_title.setStyleSheet("font-size: 11pt; font-weight: 600; border: 0;")
        self.card_summary = QLabel()
        self.card_summary.setWordWrap(True)
        self.card_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.card_summary.setStyleSheet("border: 0;")
        self.card_summary.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        # a server with many stations: the list scrolls in a box of its own (the channels below
        # stay in view)
        self.summary_area = QScrollArea()
        self.summary_area.setWidgetResizable(True)
        self.summary_area.setFrameShape(QFrame.NoFrame)
        self.summary_area.setStyleSheet("QScrollArea { border: 0; background: transparent; }")
        self.summary_area.setWidget(self.card_summary)
        self.summary_area.setMaximumHeight(170)
        self.card_notes = QLabel()
        self.card_notes.setWordWrap(True)
        self.card_notes.setStyleSheet(f"color: {c['warn']}; border: 0;")

        self.name = QLineEdit()
        self.name.setPlaceholderText("Name shown in SeismoVerse, e.g. KUMARI")
        name_label = QLabel("Display name")
        name_label.setStyleSheet("border: 0;")

        self.names_label = QLabel("Station name")
        self.names_label.setStyleSheet("border: 0;")
        self.names_box = QWidget()
        names = QHBoxLayout(self.names_box)
        names.setContentsMargins(0, 0, 0, 0)
        self.net_edit, self.sta_edit, self.loc_edit = QLineEdit(), QLineEdit(), QLineEdit()
        for edit, what, n in ((self.net_edit, "Network", 2), (self.sta_edit, "Station", 5), (self.loc_edit, "Location", 2)):
            edit.setMaxLength(n)
            edit.setValidator(QRegularExpressionValidator(QRegularExpression("[A-Za-z0-9]*"), edit))
            edit.setPlaceholderText(what)
            edit.setToolTip(f"{what} code, up to {n} letters or digits. Every Gecko needs its own station name; "
                            "change it later in Settings > Gecko receiver.")
            edit.textChanged.connect(lambda _t: self._check_names())
            names.addWidget(edit, 1)
        self.names_warning = QLabel()
        self.names_warning.setWordWrap(True)
        self.names_warning.setStyleSheet(f"color: {c['danger']}; font-weight: 600; border: 0;")

        self.channels = QTreeWidget()
        self.channels.setHeaderLabels(["Channel", "Rate (sps)", "Units", "Note"])
        self.channels.setRootIsDecorated(True)
        self.channels.setUniformRowHeights(True)
        self.channels.setMinimumHeight(150)
        self.channels.itemChanged.connect(lambda *_: self._update_add_button())
        self.channels_label = QLabel("Channels to read")
        self.channels_label.setStyleSheet("border: 0;")
        self.all_button = QPushButton("All")
        self.all_button.clicked.connect(lambda: self._tick_all(True))
        self.none_button = QPushButton("None")
        self.none_button.clicked.connect(lambda: self._tick_all(False))
        for b in (self.all_button, self.none_button):
            b.setAutoDefault(False)

        grid = QGridLayout(card)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.addWidget(self.card_title, 0, 0, 1, 4)
        grid.addWidget(self.summary_area, 1, 0, 1, 4)
        grid.addWidget(self.card_notes, 2, 0, 1, 4)
        grid.addWidget(name_label, 3, 0)
        grid.addWidget(self.name, 3, 1, 1, 3)
        grid.addWidget(self.names_label, 4, 0)
        grid.addWidget(self.names_box, 4, 1, 1, 3)
        grid.addWidget(self.names_warning, 5, 0, 1, 4)
        grid.addWidget(self.channels_label, 6, 0)
        grid.addWidget(self.all_button, 6, 2)
        grid.addWidget(self.none_button, 6, 3)
        grid.addWidget(self.channels, 7, 0, 1, 4)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(7, 1)
        return card

    # ------------------------------------------------------------------------------------
    # detection
    # ------------------------------------------------------------------------------------
    def target(self):
        """'host' or 'host:port' for the probe from the address field and the Port box (empty:
        the default, SeedLink on 18000). ValueError with a message for the user."""
        from ..core.probe import parse_target
        text = self.edit.text().strip()
        if not text:
            raise ValueError("Type the IP address of the instrument first, for example 10.8.0.182.")
        host, typed = parse_target(text)
        p = self.port_edit.text().strip()
        if not p:
            return f"{host}:{typed}" if typed else host
        if not p.isdigit() or not 1 <= int(p) <= 65535:
            raise ValueError(f"The port '{p}' is not a number from 1 to 65535 (leave it empty for "
                             f"{DEFAULT_SEEDLINK_PORT}).")
        if typed and typed != int(p):
            raise ValueError(f"The address says port {typed} and the Port box says {int(p)}: keep only one.")
        return f"{host}:{int(p)}"

    def _text_edited(self, _text):
        """A changed address makes the old result meaningless: back to Detect."""
        self.error.hide()
        if self.state in ("found", "nothing"):
            self._set_state("idle")

    def _set_state(self, state):
        self.state = state
        detecting = state == "detecting"
        self.edit.setEnabled(not detecting)
        self.port_edit.setEnabled(not detecting)
        self.detect_button.setEnabled(not detecting)
        self.busy.setVisible(detecting)
        self.card.setVisible(state in ("found", "nothing"))
        self.manual_button.setVisible(state == "nothing")
        self.channels.setVisible(state == "found")
        self.channels_label.setVisible(state == "found")
        self.all_button.setVisible(state == "found")
        self.none_button.setVisible(state == "found")
        is_gecko = state == "found" and self.inst is not None and self.inst.method == "gecko"
        self.names_label.setVisible(is_gecko)
        self.names_box.setVisible(is_gecko)
        self._check_names()
        if detecting:
            self.tick.start()
        else:
            self.tick.stop()
        self._update_add_button()
        target = self.add_button if state == "found" else self.manual_button if state == "nothing" \
            else self.detect_button
        for b in (self.detect_button, self.add_button, self.manual_button):
            b.setDefault(b is target)

    def show_error(self, text):
        self.error.setText(text)
        self.error.show()

    def detect(self):
        if self.state == "detecting":
            return
        if not self.edit.text().strip():
            self.show_error("Type the IP address of the instrument first, for example 10.8.0.182.")
            return
        try:
            from ..core import probe as probe_mod
        except ImportError as e:
            self.show_error(f"Instrument detection is not available in this build ({e}).")
            return
        try:
            text = self.target()
        except ValueError as e:
            msg = str(e).rstrip(".")
            if "Port box" not in msg and "port '" not in msg:
                msg += ". Type it like 10.8.0.182:18000 or just 10.8.0.182"
            self.show_error(msg + ".")
            return
        self.error.hide()
        self.inst = None
        self._target = text
        self.progress.clear()
        self.progress.appendPlainText(f"Detecting {text} ...")
        responses = getattr(self.engine, "responses", None)
        need_xml = (lambda net, sta: not responses.has(net, sta)) if responses else None
        self._started = time.time()
        self._set_state("detecting")
        self._show_elapsed()
        t = ProbeThread(probe_mod.probe, text, need_xml)
        t.line.connect(self._probe_line)
        t.found.connect(self._probe_done)
        t.failed.connect(self._probe_failed)
        t.finished.connect(self._thread_finished)
        self._thread = t
        for old in [x for x in _RUNNING if x.isFinished()]:
            _RUNNING.discard(old)
        _RUNNING.add(t)
        log.info("detecting the instrument at %s", text)
        t.start()

    def _show_elapsed(self):
        if self.state == "detecting":
            self.progress_label.setText(f"Detecting ... {time.time() - self._started:.0f} s")

    def _probe_line(self, text):
        self.progress.appendPlainText(text)

    def _thread_finished(self):
        if self._thread is not None and self._thread.isFinished():
            _RUNNING.discard(self._thread)
            self._thread = None

    def _probe_failed(self, message):
        self.progress.appendPlainText(f"Detection failed: {message}")
        self.inst = None
        self._show_nothing([f"The detection stopped with an error: {message}"])

    def _probe_done(self, inst):
        self.inst = inst
        self.progress_label.setText(f"Finished in {time.time() - self._started:.0f} s")
        if not inst.found:
            self.progress.appendPlainText("Nothing usable was found.")
            self._show_nothing(list(inst.summary_lines()) + list(inst.notes))
            return
        self.progress.appendPlainText("Done.")
        c = theme.COLORS
        self.card_title.setText(f"<span style='color:{c['ok']}'>&#9679;</span> Found")
        self.card_summary.setText("<br>".join(html.escape(x) for x in inst.summary_lines()))
        self.card_notes.setText("<br>".join(html.escape(x) for x in inst.notes))
        self.card_notes.setVisible(bool(inst.notes))
        try:
            suggested = inst.to_source().get("name", "")
        except ValueError:
            suggested = ""
        self.name.setText(suggested or inst.host)
        if inst.method == "gecko":
            self._fill_names(inst)
        self._fill_channels(inst)
        self._set_state("found")
        if self._name_used_by():
            self.sta_edit.setFocus()
            self.sta_edit.selectAll()
        else:
            self.name.setFocus()

    def _show_nothing(self, lines):
        c = theme.COLORS
        self.progress_label.setText(f"Finished in {time.time() - self._started:.0f} s")
        self.card_title.setText(f"<span style='color:{c['warn']}'>&#9679;</span> Nothing found")
        self.card_summary.setText("<br>".join(html.escape(x) for x in lines))
        if self._for_gecko():
            text = ("If the Gecko is only switched off or out of reach at the moment, you can still add it: "
                    "SeismoVerse keeps calling it in the background.")
            for x in ((self.engine.status() or {}).get("gecko") or {}).get("links") or []:
                if self.inst is not None and str(x.get("peer", "")).rsplit(":", 1)[0] == self.inst.host:
                    text = (f"The Gecko {x.get('serial') or ''} at this address already calls this PC by itself (see "
                            "Gecko receiver in the Sources list), so it need not be added here.")
        else:
            text = ("Check the address and the port, and that this PC can reach the instrument "
                    "(VPN connected?). If it is a SeedLink server that is slow to answer, you can "
                    "still add it: SeismoVerse keeps trying to connect in the background.")
        self.card_notes.setText(text)
        self.card_notes.show()
        kind = "Gecko" if self._for_gecko() else "SeedLink"
        self.manual_button.setText(f"Add anyway as {kind}")
        self.manual_button.setToolTip(f"Add the address as a {kind} source with every channel; SeismoVerse "
                                      "keeps trying to connect in the background")
        try:
            from ..core.probe import parse_target
            host = parse_target(self.edit.text())[0]
        except (ImportError, ValueError):
            host = ""
        self.name.setText(host)
        self._set_state("nothing")

    def _for_gecko(self):
        """The last detection was for a Gecko: its port was typed, or one answered without its name."""
        return self._target.endswith(f":{GECKO_PORT}") or getattr(self.inst, "method", None) == "gecko"

    # ------------------------------------------------------------------------------------
    # the station name of a Gecko
    # ------------------------------------------------------------------------------------
    def _fill_names(self, inst):
        """The names its data will get: its own, or those of the naming table."""
        st = inst.stations[0]
        locs = sorted({ch.get("loc") or "" for ch in st["channels"]}) or [inst.details.get("loc", "")]
        self._own = (st["net"], st["sta"], locs[0])
        names = names_of(self.config.get("gecko", "rename"), inst.details["serial"], *self._own)
        self.loc_edit.setEnabled(len(locs) == 1)      # several sensors: their locations tell them apart
        for edit, text in zip((self.net_edit, self.sta_edit, self.loc_edit), names):
            edit.setText(text)
        if len(locs) > 1:
            self.loc_edit.setText("")
            self.loc_edit.setPlaceholderText(", ".join(x or "--" for x in locs))

    def gecko_names(self):
        """(net, sta, loc) as typed."""
        return tuple(e.text().strip().upper() for e in (self.net_edit, self.sta_edit, self.loc_edit))

    def _name_used_by(self):
        """Which other instrument of this PC has the typed station name ("" = none)."""
        if self.state != "found" or self.inst is None or self.inst.method != "gecko":
            return ""
        net, sta, _loc = self.gecko_names()
        same = self.config.find_source(self.inst.host, self.inst.port) or {}      # would be replaced
        return name_holder(self.config, self.engine.status(), net, sta, self.inst.details["serial"], same.get("id", ""))

    def _check_names(self):
        who = self._name_used_by()
        if who:
            net, sta, _loc = self.gecko_names()
            self.names_warning.setText(
                f"The station name {net}.{sta} is already used by {who}. Every Gecko needs its own, otherwise their "
                f"data are mixed in one station. Type another one, for example G{self.inst.details['serial'][-4:]}.")
        self.names_warning.setVisible(bool(who))

    def _new_names(self):
        """What the naming table must say about this Gecko ({} = nothing), or None when it says so already."""
        serial, table = self.inst.details["serial"], self.config.get("gecko", "rename") or {}
        want = {f: v for f, v, own, edit in zip(("net", "sta", "loc"), self.gecko_names(), self._own,
                                                (self.net_edit, self.sta_edit, self.loc_edit))
                if v != own and edit.isEnabled()}
        have = next((v for k, v in table.items() if serial_key(k) == serial_key(serial)), {})
        return None if want == have else want

    def _fill_channels(self, inst):
        self.channels.blockSignals(True)
        self.channels.clear()
        for st in inst.stations:
            top = QTreeWidgetItem(self.channels, [f"{st['net']}.{st['sta']}  {st.get('desc') or ''}".rstrip()])
            top.setData(0, CH_ROLE, ("station", st["net"], st["sta"]))
            if st["channels"]:
                top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                for ch in st["channels"]:
                    rate = ch.get("rate") or 0
                    note = "state of health" if ch.get("cha") in NOT_DATA else \
                        ("" if rate or inst.method == "seedlink" else "rate unknown")
                    if ch.get("gcf") and str(inst.method).startswith("gcf"):   # only when read as GCF
                        note = (note + "  " if note else "") + f"GCF {ch['gcf']}"
                    item = QTreeWidgetItem(top, [f"{ch.get('loc') or '--'}.{ch['cha']}",
                                                 f"{rate:g}" if rate else "", ch.get("units") or "", note])
                    item.setData(0, CH_ROLE, ("channel", st["net"], st["sta"], ch.get("loc", ""), ch["cha"]))
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(0, Qt.Checked if default_ticked(inst, st, ch) else Qt.Unchecked)
            else:
                top.setFlags(top.flags() | Qt.ItemIsUserCheckable)
                top.setCheckState(0, Qt.Checked)
                top.setText(3, "channel list not available: every channel is read")
            top.setExpanded(True)
        self.channels.blockSignals(False)
        for col in range(4):
            self.channels.resizeColumnToContents(col)
        self.channels.setColumnWidth(0, max(170, self.channels.columnWidth(0) + 20))

    def _tick_all(self, on):
        root = self.channels.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            if top.childCount():
                for k in range(top.childCount()):
                    top.child(k).setCheckState(0, Qt.Checked if on else Qt.Unchecked)
            else:
                top.setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    def chosen(self):
        """(ticked channels [(net, sta, loc, cha)], ticked stations without a channel list [(net, sta)])."""
        chans, bare = [], []
        root = self.channels.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            if top.childCount() == 0:
                if top.checkState(0) == Qt.Checked:
                    _kind, net, sta = top.data(0, CH_ROLE)
                    bare.append((net, sta))
                continue
            for k in range(top.childCount()):
                item = top.child(k)
                if item.checkState(0) == Qt.Checked:
                    chans.append(tuple(item.data(0, CH_ROLE)[1:]))
        return chans, bare

    def _update_add_button(self):
        if self.state != "found":
            self.add_button.setEnabled(False)
            return
        chans, bare = self.chosen()
        self.add_button.setEnabled(bool(chans or bare))
        self._update_station_counts()

    def _update_station_counts(self):
        """'3 of 4 ticked' on each station row: the partly-ticked box alone is easy to miss."""
        root = self.channels.invisibleRootItem()
        self.channels.blockSignals(True)
        for i in range(root.childCount()):
            top = root.child(i)
            if top.childCount():
                n = sum(top.child(k).checkState(0) == Qt.Checked for k in range(top.childCount()))
                top.setText(3, f"{n} of {top.childCount()} ticked")
        self.channels.blockSignals(False)

    # ------------------------------------------------------------------------------------
    # adding
    # ------------------------------------------------------------------------------------
    def build_source(self):
        """The config source for the ticked channels (ValueError with a message for the user)."""
        inst = self.inst
        chans, bare = self.chosen()
        if not chans and not bare:
            raise ValueError("Tick at least one channel to read.")
        if chans:
            src = inst.to_source(selected=chans)
            if bare and src.get("kind") == "seedlink":
                have = {(s["net"], s["sta"]) for s in src["stations"]}
                for st in inst.stations:
                    if (st["net"], st["sta"]) in bare and (st["net"], st["sta"]) not in have:
                        src["stations"].append({"net": st["net"], "sta": st["sta"], "desc": st.get("desc", ""),
                                                "selectors": []})
        elif inst.method == "gecko":        # it has not sent data yet: everything that comes
            src = inst.to_source()
        else:  # only stations whose channel list the server did not give: all their channels
            src = inst.to_source()
            src["stations"] = [s for s in src.get("stations", []) if (s["net"], s["sta"]) in bare]
        src["name"] = self.name.text().strip() or src.get("name") or inst.host
        return src

    def add(self):
        if self.state != "found" or self.inst is None:
            return
        try:
            src = self.build_source()
        except ValueError as e:
            self.show_error(str(e))
            return
        names = None
        if src["kind"] == "gecko":
            net, sta, _loc = self.gecko_names()
            if not (net and sta):
                self.show_error("Give the Gecko a network and a station name, for example SS and SMR03.")
                return
            who = self._name_used_by()
            if who and QMessageBox.question(
                    self, "Station name already used",
                    f"The station name {net}.{sta} is already used by {who}.\n\nThe data of both are then mixed in one "
                    "station. Add this Gecko with the same name anyway?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self.sta_edit.setFocus()
                self.sta_edit.selectAll()
                return
            names = self._new_names()
        self._save_stationxml(src)
        self._finish(src, names)

    def add_manual(self):
        """Nothing was detected: add the address as a SeedLink source (a Gecko on its own port) with
        every channel."""
        try:
            from ..core.probe import parse_target
            host, port = parse_target(self.target())
        except ImportError:
            text = self.edit.text().strip()
            host, _, p = text.partition(":")
            p = self.port_edit.text().strip() or p
            port = int(p) if p.isdigit() else None
        except ValueError as e:
            self.show_error(str(e))
            return
        src = {"kind": "seedlink", "host": host, "port": port or DEFAULT_SEEDLINK_PORT,
               "name": self.name.text().strip() or host, "stations": [],
               "details": {"added_without_detection": True}}
        if self._for_gecko():
            del src["stations"]
            src.update(kind="gecko", port=port or GECKO_PORT,
                       gecko={"serial": self.inst.details.get("serial", "")} if self.inst else {})
        self._finish(src)

    def _save_stationxml(self, src):
        xml = getattr(self.inst, "stationxml", None)
        responses = getattr(self.engine, "responses", None)
        if not xml or responses is None:
            return
        stations = [(s["net"], s["sta"]) for s in src.get("stations", [])]
        if src.get("gcf"):
            stations.append((src["gcf"]["net"], src["gcf"]["sta"]))
        for net, sta in dict.fromkeys(stations):
            try:
                path = responses.save(net, sta, xml)
                log.info("StationXML of %s.%s saved: %s", net, sta, path)
            except (OSError, ValueError) as e:
                log.warning("StationXML of %s.%s could not be saved: %s", net, sta, e)

    def _same_gecko(self, src):
        """The source of the same recorder at another address, or None."""
        serial = (src.get("gecko") or {}).get("serial")
        for s in self.config.sources() if serial else []:
            theirs = (s.get("gecko") or {}).get("serial")
            if theirs and serial_key(theirs) == serial_key(serial):
                return s
        return None

    def _finish(self, src, names=None):
        """Hand the source to the engine; an existing source for the same address (or the same Gecko
        at its old address) is replaced (keeping its id, so SeedLink resumes where it stopped) only
        if the user agrees. names: for the naming table, see _new_names()."""
        existing = self.config.find_source(src["host"], src["port"])
        ask = "" if not existing else (
            f"{src['host']}:{src['port']} is already in SeismoVerse as "
            f"'{existing.get('name') or existing['host']}'.\n\nReplace it with what was found now?")
        if not existing:
            existing = self._same_gecko(src)
            if existing:
                ask = (f"This Gecko (serial number {src['gecko']['serial']}) is already in SeismoVerse as "
                       f"'{existing.get('name') or existing['host']}', with the address {existing['host']}:"
                       f"{existing['port']}.\n\nUse the new address {src['host']}:{src['port']} for it from now on?")
        try:
            if existing:
                ans = QMessageBox.question(self, "Source already added", ask,
                                           QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
                if ans != QMessageBox.Yes:
                    return
            if names is not None:           # before its first record comes
                self.engine.name_gecko(src["gecko"]["serial"], names)
            if existing:
                src = dict(src, id=existing["id"], enabled=True, added=existing.get("added", time.time()))
                result = self.engine.update_source(src)
                log.info("source replaced: %s:%s (%s)", src["host"], src["port"], src["name"])
            else:
                result = self.engine.add_source(src)
                log.info("source added: %s:%s (%s)", src["host"], src["port"], src["name"])
        except ValueError as e:
            self.show_error(f"The source could not be added: {e}")
            return
        self.added_source = result or src
        self.accept()

    def done(self, result):
        """Closing while the probe still runs: the thread finishes on its own (it cannot be
        interrupted); its results are simply not used any more."""
        t = self._thread
        if t is not None:
            for sig in (t.line, t.found, t.failed, t.finished):
                try:
                    sig.disconnect()
                except (RuntimeError, TypeError):
                    pass
            self._thread = None
        self.tick.stop()
        super().done(result)
