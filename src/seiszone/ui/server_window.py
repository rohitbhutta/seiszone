"""DataServerWindow: how SeismoVerse shares data with other computers, in one window (like the
Network Control of the user's earlier viewer: its "My Server" and "My Client" pages):

  * Send - GCF over UDP (core/gcf_server.py, port 1567, off by default): every channel to other
    computers - another SeismoVerse (its Receive tab), or the earlier viewer (Network Control >
    right-click > Add UDP Server > <this PC's IP>:1567).
  * Receive - GCF over UDP (core/gcf_receiver.py, port 1567, off by default): the data other
    SeismoVerse PCs send here (this PC is in their "Send to a computer" list), and the data of the
    computers this PC asks ("Ask a computer for its data", config["gcf_client"]["servers"],
    saved at once like "Send to a computer"). The channels keep their own names. Send and
    Receive may use the same port (one socket, as on the earlier viewer).
  * SeedLink over TCP (core/seedlink_server.py, port 18000, on by default): for SeisZone,
    SeisComP, Swarm, ObsPy ... - Add source / server <this PC's IP>:18000. A SeedLink client asks
    again for what it missed, so its data are backfilled after an outage - from the disk buffer
    (core/packet_store.py, "Keep on disk" days) also after hours away and across restarts.

Settings are saved in config["gcf_server"], config["gcf_client"] and config["seedlink_server"]
(its "Listen on" and "Organization" stay in Settings > SeedLink server) and applied at once
(Apply).

GCF tab, "Send to a computer": the user types another computer's IP address (and port, empty =
1567; a broadcast address such as 255.255.255.255 or 192.168.0.255 works too) and clicks Add:
it is saved in config["gcf_server"]["clients"] at once and gets all data without asking first,
until the user selects it in Clients and clicks Remove (Edit changes its address). Added while
the server is off, the window offers to switch it on (a computer added to a server that is off
gets nothing - the reason nothing arrived before 2.4.0). SeedLink cannot send to a computer that
did not ask, so the SeedLink tab has no Add: its programs connect by themselves.

2.6.0: both GCF tabs have "Find SeismoVerse PCs" (core/peer_find.py): every SeismoVerse on this
PC's networks whose Send or Receive is on, with its address, computer name and stations; one
click sends to it or asks it. An address that cannot be another computer (this PC, its router -
the user typed 192.168.1.1, the Wi-Fi router, and nothing arrived -, a network address) is
refused with the reason (core/netinfo.py). For each computer added by hand the Clients list says
what answers there: SeismoVerse that receives, SeismoVerse with Receive off, or nothing.

Like the earlier viewer's My Server page: Packet format (datagram version 45 like the
instruments, or 40), "Channels up to" (0 = status blocks only), a Time-out column (seconds left
for a computer that pulls, "None" for one added by hand), Block Tx (the last datagrams sent,
with their numbers) beside Control.
"""

import logging
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
                               QTabWidget, QVBoxLayout, QWidget)

from ..core import netinfo, peer_find
from ..core.gcf_receiver import RECEIVING
from ..core.gcf_server import DEFAULT_PORT, DEFAULT_PROTOCOL, client_list, parse_client
from . import theme
from .settings_dialog import parse_port

log = logging.getLogger("seiszone")

COLUMNS = ("Client", "Params", "Time-out", "Connected since", "Last request", "Blocks sent")
PROTOCOLS = ((45, "Version 45 - like the instruments (recommended)"),
             (40, "Version 40 - for older receivers"))
SL_COLUMNS = ("Client", "Stations", "Connected since", "Packets sent")
RX_COLUMNS = ("Computer", "How", "State", "Stations", "Channels", "Blocks", "Last data")
FOUND_COLUMNS = ("Computer", "Name", "Send", "Receive", "Stations")
CHECK_TEXT = {"receiving": "SeismoVerse {name} - receives", "receive off": "SeismoVerse {name} - its Receive is OFF",
              "no answer": "no SeismoVerse answers here", "checking": "checking..."}
TAB_GCF, TAB_RECEIVE, TAB_SEEDLINK = range(3)
WHEN = "%d-%m-%Y %H:%M:%S"


def local_addresses():
    """IPv4 addresses of this PC (other computers type one of them), the local network's first."""
    try:
        return netinfo.local_addresses()
    except Exception:  # noqa: BLE001 - only a hint for the user
        log.exception("this PC's addresses could not be read")
        return []


class FindBox(QWidget):
    """"Find SeismoVerse PCs": the SeismoVerse PCs on this PC's networks (core/peer_find.py) in a
    list, and a button that uses the selected one (send to it / ask it). find(results=...) shows
    given results at once (tests, screenshots); without, the network is asked in a background
    thread (about 2 s) and the list is filled when the answers are in."""

    def __init__(self, use_text, on_use, port, parent=None):
        super().__init__(parent)
        self.on_use = on_use
        self.port = port                       # fn() -> the GCF port to ask
        self.results = []
        self._box = None
        self.button = QPushButton("Find SeismoVerse PCs")
        self.button.setToolTip("Asks every SeismoVerse (2.6.0 or newer) on this PC's networks for its address, "
                               "computer name, stations and whether its Send / Receive is on (about 2 seconds)")
        self.button.setAutoDefault(False)
        self.button.clicked.connect(lambda _=False: self.find())
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.table = _table(FOUND_COLUMNS)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setMaximumHeight(130)
        head = self.table.horizontalHeader()
        for col in range(len(FOUND_COLUMNS)):
            head.setSectionResizeMode(col, QHeaderView.Stretch if col == 4 else QHeaderView.ResizeToContents)
        self.table.hide()
        self.table.cellDoubleClicked.connect(lambda *_: self.use())
        self.use_button = QPushButton(use_text)
        self.use_button.setAutoDefault(False)
        self.use_button.clicked.connect(lambda _=False: self.use())
        self.use_button.hide()
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.button)
        row.addWidget(self.state, 1)
        row.addWidget(self.use_button)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(row)
        lay.addWidget(self.table)

    def find(self, results=None):
        if results is not None:
            self.show_results(results)
            return
        if self._box is not None:
            return
        self._box = {}
        port = int(self.port() or DEFAULT_PORT)
        box = self._box

        def work():
            try:
                box["r"] = peer_find.find(port)
            except Exception as e:  # noqa: BLE001 - shown to the user
                box["e"] = str(e)
        threading.Thread(target=work, name="seismoverse-find", daemon=True).start()
        self.button.setEnabled(False)
        self.state.setText("Asking the network...")
        self.timer.start()

    def _poll(self):
        box = self._box
        if box is None or not ("r" in box or "e" in box):
            return
        self.timer.stop()
        self._box = None
        self.button.setEnabled(True)
        if "e" in box:
            self.state.setText(f"Could not ask the network: {box['e']}")
            return
        self.show_results(box["r"])

    def show_results(self, results):
        self.results = list(results)
        rows = [(r["ip"], r.get("name", ""),
                 f"on (port {r.get('send_port') or DEFAULT_PORT})" if r.get("send") else "off",
                 f"on (port {r.get('receive_port') or DEFAULT_PORT})" if r.get("receive") else "off",
                 ", ".join(r.get("stations") or []) or "-")
                for r in self.results]
        _fill(self.table, rows)
        self.table.setVisible(bool(rows))
        self.use_button.setVisible(bool(rows))
        if rows:
            self.table.selectRow(0)
            n = len(rows)
            self.state.setText(f"{n} SeismoVerse PC{'s' if n != 1 else ''} found. Select one, then click the button.")
        else:
            self.state.setText("No SeismoVerse PC answered. Is SeismoVerse (2.6.0 or newer) running on the other PC, "
                               "on the same network? A PC behind another router is not found this way: type its "
                               "address (shown on that PC in Data server > Receive).")

    def selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.results[rows[0].row()] if rows and rows[0].row() < len(self.results) else None

    def use(self):
        r = self.selected()
        if r is not None:
            self.on_use(r)

    def done(self):
        self.timer.stop()


def _scrolling(page):
    """A tab page in a scroll area: on a small screen the window stays on the screen and the tab
    scrolls instead of the window growing past the screen's edge."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(page)
    return area


def _table(columns):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.NoSelection)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    return t


def _log_box():
    box = QPlainTextEdit()
    box.setReadOnly(True)
    box.setMaximumBlockCount(500)
    return box


def _fill(table, rows):
    table.setRowCount(len(rows))
    for r, cells in enumerate(rows):
        for k, v in enumerate(cells):
            table.setItem(r, k, QTableWidgetItem(v))


def _show_lines(box, lines, last):
    """Put lines into a Control box when they changed (scrolled to the end); returns them."""
    if lines != last:
        box.setPlainText("\n".join(lines))
        box.verticalScrollBar().setValue(box.verticalScrollBar().maximum())
    return list(lines)


def _ip_list(ips, port):
    return " or ".join(f"<b>{ip}:{port}</b>" for ip in ips) if ips else f"<b>this PC's IP:{port}</b>"


def _age(t, now):
    if not t:
        return "-"
    s = max(0.0, now - t)
    if s < 120:
        return f"{s:.0f} s ago"
    if s < 7200:
        return f"{s / 60:.0f} min ago"
    return time.strftime(WHEN, time.localtime(t))


def _stations_text(stations):
    """KA.KAND (KANGSABATI DOWN), KA.KDT for the Receive tab."""
    return ", ".join(f"{k} ({v})" if v else k for k, v in sorted((stations or {}).items())) or "-"


def _size(n):
    if n is None:
        return "?"
    for unit, div in (("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if n >= div:
            return f"{n / div:.1f} {unit}"
    return f"{n} bytes"


def buffer_text(b):
    """One line about the disk buffer for the SeedLink tab."""
    if not b:
        return ""
    if b.get("error"):
        return f"Disk buffer not available: {b['error']}. Packets are kept in memory only (about the last 1-2 hours)."
    if not b.get("enabled"):
        return ("Disk buffer off: only the packets in memory (about the last 1-2 hours) can be sent again, "
                "and none after SeismoVerse restarts.")
    days = float(b.get("days") or 0)
    text = f"Disk buffer: {_size(b.get('bytes'))} in {b.get('folder', '')}"
    if b.get("oldest"):
        text += time.strftime(", from %d-%m-%Y %H:%M UTC", time.gmtime(b["oldest"]))
    text += (f". Kept {days:g} day{'s' if days != 1 else ''}: other computers catch up on that much, "
             "also after SeismoVerse restarts, and the viewers show it. Older files are removed "
             "(recordings are never touched).")
    if b.get("paused"):
        text += " Paused: less than 2 GB free on the disk."
    return text


class DataServerWindow(QDialog):
    def __init__(self, engine, config, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.setWindowTitle("Data server")
        self.setWindowIcon(theme.icon("server"))
        self.resize(760, 600)
        c = theme.COLORS
        self._ips = local_addresses()
        try:
            self._nets, self._routers = netinfo.local_networks(), netinfo.gateways()
        except Exception:  # noqa: BLE001 - the checks are a help only
            log.exception("this PC's networks could not be read")
            self._nets, self._routers = [], []
        self._lines = None
        self._tx_lines = None
        self._sl_lines = None
        self._rx_lines = None

        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {c['danger']}; font-weight: 600;")
        self.error.hide()
        self.tabs = QTabWidget()
        self.tabs.addTab(_scrolling(self._gcf_tab()), "Send - GCF over UDP")
        self.tabs.addTab(_scrolling(self._receive_tab()), "Receive - GCF over UDP")
        self.tabs.addTab(_scrolling(self._seedlink_tab()), "SeedLink over TCP")

        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        box.addButton(self.apply_button, QDialogButtonBox.ApplyRole)
        lay = QVBoxLayout(self)
        lay.addWidget(self.error)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(box)
        for w in (self.port, self.rx_port, self.sl_port):
            w.textEdited.connect(self.error.hide)

        self.setMinimumSize(480, 360)      # the tabs scroll below this; the window fits any screen
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    # ------------------------------------------------------------------ the tabs
    def _gcf_tab(self):
        s = self.config.get("gcf_server") or {}
        w = QWidget()
        self.enabled = QCheckBox("Send all data to other computers on the network (GCF over UDP)")
        self.enabled.setChecked(bool(s.get("enabled", False)))
        self.port = QLineEdit(str(s.get("port") or 1567))
        self.port.setFixedWidth(90)
        self.max_rate = QSpinBox()
        self.max_rate.setRange(0, 5000)
        self.max_rate.setSuffix(" sps")
        self.max_rate.setSpecialValueText("0 - status blocks only, no data")
        try:
            rate = int(float(s.get("max_rate", 1000)))
        except (TypeError, ValueError):
            rate = 1000
        self.max_rate.setValue(max(0, rate))
        self.max_rate.setToolTip("Channels with a higher sample rate are not sent (transmitted block limit); "
                                 "0 sends only the status blocks")
        self.protocol = QComboBox()
        for value, text in PROTOCOLS:
            self.protocol.addItem(text, value)
        try:
            proto = int(s.get("protocol", DEFAULT_PROTOCOL))
        except (TypeError, ValueError):
            proto = DEFAULT_PROTOCOL
        self.protocol.setCurrentIndex(max(0, self.protocol.findData(proto)))
        self.protocol.setToolTip("How each datagram is numbered for the receiver (Scream protocol trailer). "
                                 "Version 45 is what the instruments send; choose 40 only for an older "
                                 "receiver that does not show the data.")
        form = QFormLayout()
        form.addRow("", self.enabled)
        row = QHBoxLayout()
        row.addWidget(self.port)
        row.addStretch(1)
        form.addRow("UDP port", row)
        form.addRow("Channels up to", self.max_rate)
        form.addRow("Packet format", self.protocol)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.how = QLabel()
        self.how.setWordWrap(True)
        self.how.setTextFormat(Qt.RichText)
        self.clients = _table(COLUMNS)
        self.clients.setSelectionMode(QAbstractItemView.SingleSelection)
        self.clients.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.control = _log_box()
        self.block_tx = _log_box()
        self.block_tx.setLineWrapMode(QPlainTextEdit.NoWrap)      # one datagram per line
        self.block_tx.setToolTip("The last datagrams sent: time, number, system and stream id, start (UTC), "
                                 "rate, samples, size and to how many computers")
        # a computer added by hand: it gets all data without asking first
        self.add_ip = QLineEdit()
        self.add_ip.setPlaceholderText("IP address, e.g. 192.168.1.20")
        self.add_ip.setToolTip("Another computer's IP address. 192.168.1.255 sends to every computer of the "
                               "192.168.1 network, 255.255.255.255 to every computer on this network (broadcast).")
        self.add_ip.setClearButtonEnabled(True)
        self.add_port = QLineEdit()
        self.add_port.setPlaceholderText(str(DEFAULT_PORT))
        self.add_port.setFixedWidth(90)
        self.add_button = QPushButton(theme.icon("add"), "Add")
        self.add_button.setToolTip("Send all data to this computer from now on, without it asking first")
        self.add_button.clicked.connect(self.add_client)
        self.remove_button = QPushButton(theme.icon("remove"), "Remove")
        self.remove_button.setToolTip("Stop sending to the computer selected in Clients (only those added by hand)")
        self.remove_button.clicked.connect(self.remove_client)
        self.edit_button = QPushButton("Edit...")
        self.edit_button.setToolTip("Change the address or port of the computer selected in Clients "
                                    "(only those added by hand)")
        self.edit_button.clicked.connect(lambda _=False: self.edit_client())
        for b in (self.add_button, self.remove_button, self.edit_button):
            b.setAutoDefault(False)         # Enter in another field never adds or removes a computer
        self.add_ip.returnPressed.connect(self.add_client)
        self.add_port.returnPressed.connect(self.add_client)
        for e in (self.add_ip, self.add_port):
            e.textEdited.connect(self.error.hide)
        add_row = QHBoxLayout()
        add_row.addWidget(QLabel("Send to a computer"))
        add_row.addWidget(self.add_ip, 1)
        add_row.addWidget(QLabel("Port"))
        add_row.addWidget(self.add_port)
        add_row.addWidget(self.add_button)
        add_row.addWidget(self.edit_button)
        add_row.addWidget(self.remove_button)
        self.clients_hint = QLabel(
            "Computers you add here get all data without asking first (Time-out: None) and stay until you "
            "select them and click Remove. Other computers appear by themselves while they read this PC "
            "(Time-out: seconds left; each request starts it again).")
        self.clients_hint.setWordWrap(True)
        self.clients_hint.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.add_note = QLabel()
        self.add_note.setWordWrap(True)
        self.add_note.hide()
        self.send_find = FindBox("Send to this PC", self._send_to_found, self._find_port)
        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addWidget(self.state)
        lay.addWidget(self.how)
        lay.addWidget(self.send_find)
        lay.addLayout(add_row)
        lay.addWidget(self.add_note)
        lay.addWidget(QLabel("Clients"))
        lay.addWidget(self.clients, 1)
        lay.addWidget(self.clients_hint)
        panes = QHBoxLayout()                     # as on the earlier viewer's My Server page
        for title, box in (("Block Tx", self.block_tx), ("Control", self.control)):
            col = QVBoxLayout()
            col.addWidget(QLabel(title))
            col.addWidget(box, 1)
            panes.addLayout(col, 1)
        lay.addLayout(panes, 1)
        return w

    def _receive_tab(self):
        r = self.config.get("gcf_client") or {}
        w = QWidget()
        self.rx_enabled = QCheckBox("Receive data from other computers (GCF over UDP)")
        self.rx_enabled.setChecked(bool(r.get("enabled", False)))
        self.rx_port = QLineEdit(str(r.get("port") or DEFAULT_PORT))
        self.rx_port.setFixedWidth(90)
        self.rx_port.setToolTip("The UDP port the other computers send to (usually 1567). It may be the same "
                                "port as Send: then one port does both.")
        form = QFormLayout()
        form.addRow("", self.rx_enabled)
        row = QHBoxLayout()
        row.addWidget(self.rx_port)
        row.addStretch(1)
        form.addRow("UDP port", row)
        self.rx_state = QLabel()
        self.rx_state.setWordWrap(True)
        self.rx_how = QLabel()
        self.rx_how.setWordWrap(True)
        self.rx_how.setTextFormat(Qt.RichText)
        # a computer this PC asks for its data
        self.ask_ip = QLineEdit()
        self.ask_ip.setPlaceholderText("IP address of the other SeismoVerse PC, e.g. 192.168.0.199")
        self.ask_ip.setToolTip("This PC asks that computer for all its data (it needs Send switched on there; "
                               "nothing has to be added on that computer).")
        self.ask_ip.setClearButtonEnabled(True)
        self.ask_port = QLineEdit()
        self.ask_port.setPlaceholderText(str(DEFAULT_PORT))
        self.ask_port.setFixedWidth(90)
        self.ask_button = QPushButton(theme.icon("add"), "Add")
        self.ask_button.setToolTip("Ask this computer for all its data from now on")
        self.ask_button.clicked.connect(self.add_server)
        self.ask_edit = QPushButton("Edit...")
        self.ask_edit.setToolTip("Change the address or port of the computer selected below (only those asked "
                                 "by this PC)")
        self.ask_edit.clicked.connect(lambda _=False: self.edit_server())
        self.ask_remove = QPushButton(theme.icon("remove"), "Remove")
        self.ask_remove.setToolTip("Stop asking the computer selected below (only those asked by this PC)")
        self.ask_remove.clicked.connect(self.remove_server)
        for b in (self.ask_button, self.ask_edit, self.ask_remove):
            b.setAutoDefault(False)
        self.ask_ip.returnPressed.connect(self.add_server)
        self.ask_port.returnPressed.connect(self.add_server)
        for e in (self.ask_ip, self.ask_port):
            e.textEdited.connect(self.error.hide)
        ask_row = QHBoxLayout()
        ask_row.addWidget(QLabel("Ask a computer for its data"))
        ask_row.addWidget(self.ask_ip, 1)
        ask_row.addWidget(QLabel("Port"))
        ask_row.addWidget(self.ask_port)
        ask_row.addWidget(self.ask_button)
        ask_row.addWidget(self.ask_edit)
        ask_row.addWidget(self.ask_remove)
        self.ask_note = QLabel()
        self.ask_note.setWordWrap(True)
        self.ask_note.hide()
        self.rx_computers = _table(RX_COLUMNS)
        self.rx_computers.setSelectionMode(QAbstractItemView.SingleSelection)
        self.rx_computers.setSelectionBehavior(QAbstractItemView.SelectRows)
        head = self.rx_computers.horizontalHeader()
        for col in range(len(RX_COLUMNS)):          # the texts in full; the stations take the rest
            head.setSectionResizeMode(col, QHeaderView.Stretch if col == 3 else QHeaderView.ResizeToContents)
        self.rx_hint = QLabel(
            "Computers you ask are asked again every 20 s and stay until you select them and click Remove. "
            "Computers that send to this PC without being asked appear by themselves. Their channels keep "
            "their own names and show in Channels and Sources like your own: view, record and send them on.")
        self.rx_hint.setWordWrap(True)
        self.rx_hint.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.rx_control = _log_box()
        self.rx_find = FindBox("Ask this PC for its data", self._ask_found, self._find_port)
        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addWidget(self.rx_state)
        lay.addWidget(self.rx_how)
        lay.addWidget(self.rx_find)
        lay.addLayout(ask_row)
        lay.addWidget(self.ask_note)
        lay.addWidget(QLabel("Computers"))
        lay.addWidget(self.rx_computers, 1)
        lay.addWidget(self.rx_hint)
        lay.addWidget(QLabel("Control"))
        lay.addWidget(self.rx_control, 1)
        return w

    def _seedlink_tab(self):
        s = self.config.get("seedlink_server") or {}
        w = QWidget()
        self.sl_enabled = QCheckBox("Share all data with other computers and programs (SeedLink over TCP)")
        self.sl_enabled.setChecked(bool(s.get("enabled", True)))
        self.sl_port = QLineEdit(str(s.get("port") or 18000))
        self.sl_port.setFixedWidth(90)
        self.sl_days = QSpinBox()
        self.sl_days.setRange(0, 30)
        self.sl_days.setSuffix(" days")
        self.sl_days.setSpecialValueText("off (memory only)")
        self.sl_days.setFixedWidth(170)
        try:
            self.sl_days.setValue(int(round(float(s.get("buffer_days", 2)))))
        except (TypeError, ValueError):
            self.sl_days.setValue(2)
        self.sl_days.setToolTip("Every packet is also kept on disk this long, so other computers can catch up "
                                "after an outage (also after SeismoVerse restarts) and the viewers show older data. "
                                "About 1.5 GB per day with the current stations.")
        form = QFormLayout()
        form.addRow("", self.sl_enabled)
        row = QHBoxLayout()
        row.addWidget(self.sl_port)
        row.addStretch(1)
        form.addRow("TCP port", row)
        form.addRow("Keep on disk", self.sl_days)
        self.sl_state = QLabel()
        self.sl_state.setWordWrap(True)
        self.sl_how = QLabel()
        self.sl_how.setWordWrap(True)
        self.sl_how.setTextFormat(Qt.RichText)
        self.sl_buffer = QLabel()
        self.sl_buffer.setWordWrap(True)
        self.sl_clients = _table(SL_COLUMNS)
        self.sl_control = _log_box()
        sl_hint = QLabel("SeedLink programs connect by themselves and appear here while they are connected; "
                         "SeedLink cannot send to a computer that did not ask. To send to a computer without "
                         "it asking, use the GCF over UDP tab (Send to a computer).")
        sl_hint.setWordWrap(True)
        sl_hint.setStyleSheet(f"color: {theme.COLORS['muted']};")
        lay = QVBoxLayout(w)
        lay.addLayout(form)
        lay.addWidget(self.sl_state)
        lay.addWidget(self.sl_buffer)
        lay.addWidget(self.sl_how)
        lay.addWidget(QLabel("Clients"))
        lay.addWidget(self.sl_clients, 2)
        lay.addWidget(sl_hint)
        lay.addWidget(QLabel("Control"))
        lay.addWidget(self.sl_control, 1)
        return w

    # ------------------------------------------------------------------ settings
    def values(self):
        """{"gcf_server": ..., "seedlink_server": ...} from the fields; ValueError(tab, message)
        for the user."""
        try:
            port = int(self.port.text().strip())
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            raise ValueError(TAB_GCF, "The port must be a number from 1 to 65535.")
        try:
            rx_port = int(self.rx_port.text().strip())
        except ValueError:
            rx_port = 0
        if not 1 <= rx_port <= 65535:
            raise ValueError(TAB_RECEIVE, "The port must be a number from 1 to 65535.")
        try:
            sl_port = parse_port(self.sl_port.text(), "The SeedLink port")
        except ValueError as e:
            raise ValueError(TAB_SEEDLINK, str(e)) from None
        g = self.config.get("gecko") or {}
        if (self.sl_enabled.isChecked() and g.get("enabled", True)
                and sl_port in [int(p) for p in g.get("ports") or []]):
            raise ValueError(TAB_SEEDLINK, f"Port {sl_port} is the Gecko receiver's port: choose another one "
                                           "(the usual SeedLink port is 18000).")
        old = self.config.get("gcf_server") or {}
        rx_old = self.config.get("gcf_client") or {}
        sl_old = dict(self.config.get("seedlink_server") or {})
        sl_old.update({"enabled": self.sl_enabled.isChecked(), "port": sl_port,
                       "buffer_days": self.sl_days.value()})
        sl_old.setdefault("bind", "0.0.0.0")
        sl_old.setdefault("organization", "SeismoVerse")
        return {"gcf_server": {"enabled": self.enabled.isChecked(), "bind": old.get("bind") or "0.0.0.0",
                               "port": port, "max_rate": self.max_rate.value(),
                               "protocol": int(self.protocol.currentData() or DEFAULT_PROTOCOL)},
                "gcf_client": {"enabled": self.rx_enabled.isChecked(), "bind": rx_old.get("bind") or "0.0.0.0",
                               "port": rx_port},
                "seedlink_server": sl_old}

    def apply(self):
        try:
            vals = self.values()
        except ValueError as e:
            tab, text = e.args if len(e.args) == 2 else (TAB_GCF, str(e))
            self.tabs.setCurrentIndex(tab)
            self.error.setText(text)
            self.error.show()
            return False
        self.error.hide()
        for section, v in vals.items():
            self.config.update_section(section, v)
        log.info("data server settings saved: %s", vals)
        try:
            self.engine.apply_settings()
        except Exception:
            log.exception("applying the data server settings failed")
        QTimer.singleShot(300, self.refresh)
        return True

    # ------------------------------------------------------------------ clients added by hand
    def _fixed(self):
        """["ip:port"] of the computers added by hand (the saved list)."""
        return [f"{ip}:{port}" for ip, port in
                client_list((self.config.get("gcf_server") or {}).get("clients"))]

    def _show_error(self, text, tab=TAB_GCF):
        self.tabs.setCurrentIndex(tab)
        self.error.setText(text)
        self.error.show()

    def _save_fixed(self, fixed):
        self.config.update_section("gcf_server", {"clients": list(fixed)})
        log.info("GCF server clients added by hand: %s", ", ".join(fixed) or "none")
        try:
            self.engine.apply_settings()
        except Exception:
            log.exception("applying the GCF server clients failed")
        QTimer.singleShot(300, self.refresh)

    def add_client(self):
        """Add the typed computer to the computers added by hand (saved at once)."""
        try:
            ip, port = parse_client(self.add_ip.text(), self.add_port.text())
        except ValueError as e:
            self._show_error(str(e))
            return False
        problem = netinfo.address_problem(ip, allow_broadcast=True, nets=self._nets, routers=self._routers)
        if problem:
            self._show_error(problem)
            return False
        key = f"{ip}:{port}"
        fixed = self._fixed()
        if key in fixed:
            self._show_error(f"{key} is already in the list.")
            return False
        self.error.hide()
        self._save_fixed(fixed + [key])
        self.add_ip.clear()
        self.add_port.clear()
        c = theme.COLORS
        st = (self.engine.status() or {}).get("gcf_server") or {}
        if not st.get("listening") and not self.enabled.isChecked() and self.ask_switch_on(key):
            self.enabled.setChecked(True)          # a computer added to a server that is off gets nothing
            self.apply()
            st = {"listening": True}
        if st.get("listening"):
            self.add_note.setText(f"{key} added: it gets all data from now on. The Clients list shows what answers "
                                  "there within seconds (SeismoVerse that receives, or not).")
            self.add_note.setStyleSheet(f"color: {c['ok']};")
        else:
            self.add_note.setText(f"{key} added. It gets data once the GCF server is on: tick \"Send all data to "
                                  "other computers on the network\" above and click Apply.")
            self.add_note.setStyleSheet(f"color: {c['warn']};")
        self.add_note.show()
        return True

    def _find_port(self):
        return (self.config.get("find") or {}).get("port") or peer_find.FIND_PORT

    def _send_to_found(self, r):
        """Send to a PC found by "Find SeismoVerse PCs" (Send tab), on the port it receives on."""
        port = r.get("receive_port") or DEFAULT_PORT
        self.add_ip.setText(r["ip"])
        self.add_port.setText(str(port))
        if not self.add_client():
            return False
        if not r.get("receive"):
            self.add_note.setText(f"{r['ip']}:{port} added. Its Receive is off: {r.get('name') or 'that PC'} is asked to "
                                  "switch it on - click Yes there (or tick Data server > Receive > \"Receive data "
                                  "from other computers\" there).")
            self.add_note.setStyleSheet(f"color: {theme.COLORS['warn']};")
        return True

    def _ask_found(self, r):
        """Ask a PC found by "Find SeismoVerse PCs" for its data (Receive tab), on its Send port."""
        port = r.get("send_port") or DEFAULT_PORT
        self.ask_ip.setText(r["ip"])
        self.ask_port.setText(str(port))
        if not self.add_server():
            return False
        if not r.get("send"):
            self._ask_note(f"{r['ip']}:{port} added. Its Send is off: {r.get('name') or 'that PC'} is asked to switch it "
                           "on - click Yes there (or tick Data server > Send > \"Send all data to other computers on "
                           "the network\" there).", theme.COLORS["warn"])
        return True

    def sync_switches(self):
        """Tick Send / Receive as the settings say now (they were switched on at another PC's request)."""
        self.enabled.setChecked(bool((self.config.get("gcf_server") or {}).get("enabled")))
        self.rx_enabled.setChecked(bool((self.config.get("gcf_client") or {}).get("enabled")))
        for box, section in ((self.port, "gcf_server"), (self.rx_port, "gcf_client")):
            box.setText(str((self.config.get(section) or {}).get("port") or DEFAULT_PORT))

    def ask_switch_on(self, key):
        """True when the user wants the GCF server switched on now (it is off, so the computer just
        added would get nothing)."""
        ans = QMessageBox.question(
            self, "Data server",
            f"The GCF server is off, so {key} gets nothing yet.\n\nSwitch it on now (\"Send all data to other "
            "computers on the network\")?", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        return ans == QMessageBox.Yes

    def _selected_key(self):
        rows = self.clients.selectionModel().selectedRows() if self.clients.selectionModel() else []
        if not rows:
            return None
        item = self.clients.item(rows[0].row(), 0)
        return item.text() if item is not None else ""

    def edit_client(self, new_text=None):
        """Change the address / port of the computer selected in Clients (only one added by hand;
        saved at once). new_text: the new "ip:port" (None: ask)."""
        key = self._selected_key()
        if key is None:
            self._show_error("Select a computer in Clients first, then click Edit.")
            return False
        fixed = self._fixed()
        if key not in fixed:
            self._show_error(f"{key} was not added by hand: change it on that computer instead.")
            return False
        if new_text is None:
            new_text, ok = QInputDialog.getText(self, "Edit computer",
                                                "IP address and port of the computer, e.g. 192.168.0.113:1567",
                                                text=key)
            if not ok:
                return False
        try:
            ip, port = parse_client(new_text)
        except ValueError as e:
            self._show_error(str(e))
            return False
        new = f"{ip}:{port}"
        if new != key and new in fixed:
            self._show_error(f"{new} is already in the list.")
            return False
        self.error.hide()
        fixed[fixed.index(key)] = new
        self._save_fixed(fixed)
        self.add_note.setText(f"{key} changed to {new}.")
        self.add_note.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.add_note.show()
        return True

    def remove_client(self):
        """Remove the computer selected in Clients (only one added by hand)."""
        key = self._selected_key()
        if key is None:
            self._show_error("Select a computer in Clients first, then click Remove.")
            return False
        fixed = self._fixed()
        if key not in fixed:
            self._show_error(f"{key} was not added by hand: it stops by itself when it stops asking "
                             "(after 3 minutes at the latest).")
            return False
        self.error.hide()
        fixed.remove(key)
        self._save_fixed(fixed)
        self.add_note.setText(f"{key} removed: nothing more is sent to it.")
        self.add_note.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.add_note.show()
        return True

    # ------------------------------------------------------------------ computers this PC asks (Receive)
    def _asked(self):
        """["ip:port"] of the computers this PC asks for their data (the saved list)."""
        return [f"{ip}:{port}" for ip, port in
                client_list((self.config.get("gcf_client") or {}).get("servers"))]

    def _save_asked(self, servers):
        self.config.update_section("gcf_client", {"servers": list(servers)})
        log.info("GCF receiver: computers asked for their data: %s", ", ".join(servers) or "none")
        try:
            self.engine.apply_settings()
        except Exception:
            log.exception("applying the computers to ask failed")
        QTimer.singleShot(300, self.refresh)

    def _ask_note(self, text, color):
        self.ask_note.setText(text)
        self.ask_note.setStyleSheet(f"color: {color};")
        self.ask_note.show()

    def add_server(self):
        """Ask the typed computer for its data from now on (saved at once)."""
        try:
            ip, port = parse_client(self.ask_ip.text(), self.ask_port.text())
        except ValueError as e:
            self._show_error(str(e), TAB_RECEIVE)
            return False
        key = f"{ip}:{port}"
        asked = self._asked()
        if key in asked:
            self._show_error(f"{key} is already in the list.", TAB_RECEIVE)
            return False
        problem = netinfo.address_problem(ip, allow_broadcast=False, nets=self._nets,
                                          routers=self._routers + [x for x in self._ips if x not in self._routers])
        if problem:
            self._show_error(problem, TAB_RECEIVE)
            return False
        self.error.hide()
        self._save_asked(asked + [key])
        self.ask_ip.clear()
        self.ask_port.clear()
        c = theme.COLORS
        st = (self.engine.status() or {}).get("gcf_client") or {}
        if not st.get("listening") and not self.rx_enabled.isChecked() and self.ask_receive_on(key):
            self.rx_enabled.setChecked(True)        # nothing is asked while receiving is off
            self.apply()
            st = {"listening": True}
        if st.get("listening"):
            self._ask_note(f"{key} added: this PC asks it for its data now (its Send must be switched on).", c["ok"])
        else:
            self._ask_note(f"{key} added. It is asked once receiving is on: tick \"Receive data from other "
                           "computers\" above and click Apply.", c["warn"])
        return True

    def ask_receive_on(self, key):
        """True when the user wants receiving switched on now (it is off, so the computer just added
        would not be asked)."""
        ans = QMessageBox.question(
            self, "Data server",
            f"Receiving is off, so {key} is not asked for its data yet.\n\nSwitch it on now (\"Receive data from "
            "other computers\")?", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        return ans == QMessageBox.Yes

    def _selected_computer(self):
        rows = self.rx_computers.selectionModel().selectedRows() if self.rx_computers.selectionModel() else []
        if not rows:
            return None
        item = self.rx_computers.item(rows[0].row(), 0)
        return item.text() if item is not None else ""

    def edit_server(self, new_text=None):
        """Change the address / port of the computer selected in Computers (one this PC asks;
        saved at once). new_text: the new "ip:port" (None: ask)."""
        key = self._selected_computer()
        if key is None:
            self._show_error("Select a computer in Computers first, then click Edit.", TAB_RECEIVE)
            return False
        asked = self._asked()
        if key not in asked:
            self._show_error(f"{key} sends without being asked: change it on that computer (Send) instead.",
                             TAB_RECEIVE)
            return False
        if new_text is None:
            new_text, ok = QInputDialog.getText(self, "Edit computer",
                                                "IP address and port of the computer, e.g. 192.168.0.199:1567",
                                                text=key)
            if not ok:
                return False
        try:
            ip, port = parse_client(new_text)
        except ValueError as e:
            self._show_error(str(e), TAB_RECEIVE)
            return False
        new = f"{ip}:{port}"
        if new != key and new in asked:
            self._show_error(f"{new} is already in the list.", TAB_RECEIVE)
            return False
        self.error.hide()
        asked[asked.index(key)] = new
        self._save_asked(asked)
        self._ask_note(f"{key} changed to {new}.", theme.COLORS["muted"])
        return True

    def remove_server(self):
        """Stop asking the computer selected in Computers (one this PC asks)."""
        key = self._selected_computer()
        if key is None:
            self._show_error("Select a computer in Computers first, then click Remove.", TAB_RECEIVE)
            return False
        asked = self._asked()
        if key not in asked:
            self._show_error(f"{key} sends without being asked: remove this PC from its \"Send to a computer\" "
                             "list on that computer.", TAB_RECEIVE)
            return False
        self.error.hide()
        asked.remove(key)
        self._save_asked(asked)
        self._ask_note(f"{key} removed: it is told to stop sending.", theme.COLORS["muted"])
        return True

    # ------------------------------------------------------------------ live state
    def refresh(self):
        status = self.engine.status() or {}
        self._refresh_gcf(status.get("gcf_server") or {})
        self._refresh_receive(status.get("gcf_client") or {})
        self._refresh_seedlink(status.get("server") or {})

    def _state(self, label, text, color):
        label.setText(text)
        label.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _refresh_gcf(self, st):
        c = theme.COLORS
        port = st.get("port") or self.port.text()
        self.how.setText(
            f"This PC sends from {_ip_list(self._ips, port)}.<br>"
            "<b>To another SeismoVerse PC:</b> type its IP address in \"Send to a computer\" below and click Add "
            "(that PC ticks Data server &gt; Receive &gt; \"Receive data from other computers\"), "
            f"or on that PC type {_ip_list(self._ips, port)} in Receive &gt; \"Ask a computer for its data\". "
            "Its channels then have the same names as here.<br>"
            "Earlier viewer: Network Control &gt; My Client &gt; tick Receive UDP data &gt; right-click &gt; "
            "Add UDP Server, then right-click it &gt; GCFPING (answer GCFACKN) and GCFSEND:B.<br>"
            "Only one program on a PC can use a port: if the earlier viewer runs on this PC with "
            "port 1567, choose another port here (for example 1568) and type that on the other computer.")
        fixed = list(st.get("fixed") if "fixed" in st else self._fixed())
        if st.get("error"):
            self._state(self.state, f"Not sending: {st['error']}", c["danger"])
        elif st.get("listening"):
            k = int(st.get("clients") or 0)
            self._state(self.state, f"Server active on UDP port {port} - {k} client{'s' if k != 1 else ''}, "
                                    f"{int(st.get('blocks') or 0)} blocks sent "
                                    f"(packet format version {st.get('protocol', DEFAULT_PROTOCOL)})", c["ok"])
        elif fixed:
            n = len(fixed)
            self._state(self.state, f"The GCF server is off, so the {n} computer{'s' if n != 1 else ''} below "
                                    f"get{'s' if n == 1 else ''} nothing. Tick \"Send all data to other computers "
                                    "on the network\" above and click Apply.", c["warn"])
        else:
            self._state(self.state, "The GCF server is off.", c["muted"])
        rows, seen = [], set()
        for p in st.get("peers") or []:
            addr = p.get("address", "")
            seen.add(addr)
            left = p.get("timeout")
            since = time.strftime(WHEN, time.localtime(p.get("since") or 0))
            if p.get("fixed"):
                rows.append((addr, f"{p.get('params', '')} (added by hand)", "None", since,
                             self._check_text(addr, p.get("check")), str(p.get("blocks", 0))))
            else:
                rows.append((addr, p.get("params", ""), f"{float(left or 0):.0f} s" if left is not None else "-",
                             since, f"{float(p.get('idle') or 0):.0f} s ago", str(p.get("blocks", 0))))
        waiting = "waiting: the GCF server is off" if not st.get("listening") else "waiting"
        for addr in fixed:
            if addr not in seen:
                rows.append((addr, "(added by hand)", "None", "-", waiting, "0"))
        sel = self.clients.selectionModel().selectedRows() if self.clients.selectionModel() else []
        picked = self.clients.item(sel[0].row(), 0).text() if sel and self.clients.item(sel[0].row(), 0) else None
        _fill(self.clients, rows)
        if picked is not None:
            for r, cells in enumerate(rows):
                if cells[0] == picked:
                    self.clients.selectRow(r)
                    break
        self._lines = _show_lines(self.control, st.get("control") or [], self._lines)
        self._tx_lines = _show_lines(self.block_tx, st.get("tx") or [], self._tx_lines)

    def _refresh_receive(self, st):
        c = theme.COLORS
        now = time.time()
        port = st.get("port") or self.rx_port.text()
        self.rx_how.setText(
            f"Other computers send to {_ip_list(self._ips, port)}. Two ways, both need Data server &gt; Send "
            "switched on at the other SeismoVerse PC:<br>"
            "1. On the other PC, type this PC's IP address in Send &gt; \"Send to a computer\" and click Add: its "
            "data come here without asking.<br>"
            "2. Or type the other PC's IP address below in \"Ask a computer for its data\": this PC asks it "
            "(nothing to add on the other PC).")
        asked = list(st.get("servers") if "servers" in st else self._asked())
        senders = st.get("senders") or []
        sending = [x for x in senders if x.get("sending")]
        if st.get("error"):
            self._state(self.rx_state, f"Not receiving: {st['error']}", c["danger"])
        elif st.get("listening"):
            k = len(sending)
            shared = " (the same port as Send)" if st.get("shared") else ""
            self._state(self.rx_state, f"Receiving on UDP port {port}{shared} - {k} computer{'s' if k != 1 else ''} "
                                       f"sending, {int(st.get('blocks') or 0)} blocks received", c["ok"])
        elif asked:
            n = len(asked)
            self._state(self.rx_state, f"Receiving is off, so the {n} computer{'s' if n != 1 else ''} below "
                                       f"{'is' if n == 1 else 'are'} not asked and data sent to this PC are not used. "
                                       "Tick \"Receive data from other computers\" above and click Apply.", c["warn"])
        else:
            self._state(self.rx_state, "Receiving is off.", c["muted"])
        by_ip = {x.get("ip"): x for x in senders}
        states = {a.get("address"): a for a in st.get("asked") or []}
        rows, shown = [], set()
        for addr in asked:
            ip = addr.rsplit(":", 1)[0]
            x = by_ip.get(ip) or {}
            a = states.get(addr) or {}
            state = a.get("state") or ("waiting: receiving is off" if not st.get("listening") else "asking")
            how = "asked by this PC" + (f" - {a['name']}" if a.get("name") else "")
            rows.append((addr, how, state, _stations_text(x.get("stations")),
                         str(x.get("channels", 0)), str(x.get("blocks", 0)), _age(x.get("last"), now)))
            shown.add(ip)
        for x in senders:
            if x.get("ip") in shown:
                continue
            rows.append((x.get("address", ""), "sends without asking",
                         RECEIVING if x.get("sending") else "silent", _stations_text(x.get("stations")),
                         str(x.get("channels", 0)), str(x.get("blocks", 0)), _age(x.get("last"), now)))
        picked = self._selected_computer()
        _fill(self.rx_computers, rows)
        if picked is not None:
            for r, cells in enumerate(rows):
                if cells[0] == picked:
                    self.rx_computers.selectRow(r)
                    break
        self._rx_lines = _show_lines(self.rx_control, st.get("control") or [], self._rx_lines)

    def _check_text(self, addr, check):
        """What answers at a computer added by hand (Send tab, Last request column)."""
        ip = addr.rsplit(":", 1)[0]
        if ip in self._routers:
            return "this is the ROUTER - select it and click Remove"
        if ip in self._ips or ip.startswith("127."):
            return "this is this PC - select it and click Remove"
        if ip.endswith(".255"):
            return "sent to the whole network"
        check = check or {}
        name = f"on {check['name']}" if check.get("name") else ""
        return CHECK_TEXT.get(check.get("state"), "sent without asking").format(name=name).replace("  ", " ")

    def _refresh_seedlink(self, st):
        c = theme.COLORS
        port = st.get("port") or self.sl_port.text()
        self.sl_how.setText(
            f"On the other computer (same network) add this PC as a SeedLink server: "
            f"{_ip_list(self._ips, port)}.<br>"
            "SeismoVerse: Add source. SeisComP, Swarm, ObsPy and other SeedLink programs: server "
            "address and port as above. Each client asks again for what it missed, so its data are "
            "backfilled after a network outage.<br>Listen on and Organization: Settings &gt; SeedLink server.")
        if st.get("error"):
            self._state(self.sl_state, f"Not serving: {st['error']}", c["danger"])
        elif st.get("listening"):
            k = int(st.get("clients") or 0)
            self._state(self.sl_state, f"Server active on TCP port {port} - {k} client{'s' if k != 1 else ''}",
                        c["ok"])
        else:
            self._state(self.sl_state, "The SeedLink server is off.", c["muted"])
        b = st.get("buffer") or {}
        self.sl_buffer.setText(buffer_text(b))
        self.sl_buffer.setStyleSheet(f"color: {c['danger'] if b.get('error') or b.get('paused') else c['text']};")
        _fill(self.sl_clients, [(p.get("peer", ""), p.get("stations") or "-",
                                 time.strftime(WHEN, time.localtime(p.get("since") or 0)), str(p.get("packets", 0)))
                                for p in st.get("peers") or []])
        self._sl_lines = _show_lines(self.sl_control, st.get("control") or [], self._sl_lines)

    def done(self, result):
        self.timer.stop()
        self.send_find.done()
        self.rx_find.done()
        super().done(result)
