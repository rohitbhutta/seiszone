"""SourcesPanel: every data source SeisZone has, in one tree.

  * one row per configured source (instrument or SeedLink server SeisZone connects to): name,
    address, kind, state with a colour dot, packets, age of the last packet; child rows per
    station with the packets the hub holds for it
  * "Gecko receiver :58772": the Kelunji Gecko recorders that connected IN to this PC (a Gecko
    this PC calls is a source with a row of its own, 2.7.7)
  * "Receive GCF :1567": the other SeismoVerse PCs whose data come in over UDP, one child row each
  * "Receive SeedLink :18000": the other SeismoVerse PCs that send over TCP (2.7.0), one child row each
  * "SeedLink server :18000": the programs reading data FROM SeisZone

State (2.7.0, two colours only): a green dot and "Listening" while data arrive (within LIVE_AGE
s, or three records' time for a slow channel), with "- fetching ... to go" while data from before
the connection are fetched as well (2.7.6), or with what is wrong all the same (two Geckos with
one station name, 2.7.7); a red dot otherwise - "Stopped" when the user
stopped it, "No data" (with the reason) when it is on but nothing comes. Start / Stop (buttons
above the tree, and the context menu) switch the selected source or port on and off
(engine.set_enabled / set_listening); Remove (here and in the toolbar) removes a source, or a
computer that sends to this PC (engine.remove_peer: its channels go, it is told, it takes this PC
out of its list).

refresh() (every second) only updates texts in place - rows are added or removed only when
sources, stations or links come and go - so the selection, the expanded rows and the scroll
position survive. All changes go through the engine (plan.md 5.14).

When the old Gecko SeedLink service (an older program, see core/ports.py) holds the Gecko or
SeedLink port, the rows say so and a bar above the tree (and the rows' context menu) offers to
free the port: Windows asks for administrator permission once, the service is stopped and
disabled, and the rows show "Waiting for the port…" until the engine listens. The first time
in a run that the Gecko port is held by it, SeisZone asks once by itself.
"""

import logging
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QMenu, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import ports
from ..core.gecko import names_of
from . import theme
from .channels_panel import fmt_latency

log = logging.getLogger("seiszone")

OLD_SERVICE = "old-service"         # engine.status() "owner" of a port held by the old service
FREE_ACTION_TEXT = "Free the port – stop the old Gecko SeedLink service"
WAITING_TEXT = "Waiting for the port…"
FREE_WAIT = 60.0                    # s "Waiting for the port…" is shown before the error comes back
OFFER_TITLE = "Gecko recorder"
OFFER_TEXT = ("Your Gecko recorder is connected to the old Gecko SeedLink service, not SeismoVerse. "
              "Stop and disable the old service now so the Gecko connects to SeismoVerse? "
              "(Windows asks for administrator permission; you can re-enable it in Windows Services.)")
OFFER_STOP, OFFER_LATER = "Stop old service", "Not now"

COLUMNS = ["Name", "Address", "Kind", "State", "Packets", "Last packet"]
LISTENING, NO_DATA, STOPPED_TEXT = "Listening", "No data", "Stopped"
LIVE_AGE = 120.0                    # s: data newer than this (or 3 records' time) count as arriving
RECEIVING_STATE = "receiving"       # core/links.RECEIVING
NOTE_TIP = "Please check (names: Settings > Gecko receiver > Naming table)"
LISTEN_TIP = "Stopped: click Start (above the list, or right-click) to receive again."
STOP_TIP = "Stop (above the list, or right-click) stops receiving here; Start receives again."
REMOVE_TIP = "Remove (toolbar, or right-click): its channels go, and it is told to stop sending here."
C_NAME, C_ADDR, C_KIND, C_STATE, C_PACK, C_LAST = range(len(COLUMNS))
KIND_TEXT = {"seedlink": "SeedLink", "gcf-udp": "GCF UDP", "gcf-tcp": "GCF TCP", "gecko": "Gecko"}
KEY_ROLE = Qt.UserRole + 1
GECKO_KEY = ("gecko",)
SERVER_KEY = ("server",)
NET_KEY = ("net",)
SLIN_KEY = ("slin",)
NET_PREFIX = "net:"                 # hub source id of the data from another computer (core/gcf_receiver)
SLIN_PREFIX = "slin:"               # ... sent over SeedLink (core/seedlink_push)
ROW_ICONS = {"source": "source", "gecko": "gecko", "net": "server", "slin": "server", "server": "server",
             "station": "channel"}
PORT_OF = {"gecko": "gecko", "gecko-link": "gecko", "net": "gcf_in", "net-link": "gcf_in", "net-asked": "gcf_in",
           "slin": "seedlink_in", "slin-link": "seedlink_in", "server": "seedlink_server",
           "server-peer": "seedlink_server"}     # row kind -> what engine.set_listening switches
PORT_NAME = {"gecko": "Gecko receiver", "gcf_in": "Receive GCF", "seedlink_in": "Receive SeedLink",
             "seedlink_server": "SeedLink server"}


def state_text(live, stopped, why="", busy=""):
    """The State column: "Listening" (data arrive; with `busy`: what else is going on), "Stopped"
    (the user stopped it) or "No data" with the reason."""
    if stopped:
        return STOPPED_TEXT
    if live:
        return f"{LISTENING} - {busy}" if busy else LISTENING
    return f"{NO_DATA} - {why}" if why else NO_DATA


def _live(stats, now, last=None):
    """True when one of these channels has data newer than LIVE_AGE s (or three of its records'
    time, for a channel whose records hold minutes of data)."""
    for s in stats:
        t = s.get("last_arrival") or 0.0
        if t and now - t < max(LIVE_AGE, 3.0 * float(s.get("span") or 0.0)):
            return True
    return bool(last) and now - float(last) < LIVE_AGE


def _dot(color):
    pm = QPixmap(12, 12)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(2, 2, 8, 8)
    p.end()
    return QIcon(pm)


def fmt_age(t, now):
    """'1.2 s ago' / '4 min 12 s ago' for an epoch time, '' when there was none."""
    if not t:
        return ""
    return fmt_latency(max(0.0, now - t)) + " ago"


def source_kind_text(src):
    return KIND_TEXT.get(src.get("kind"), src.get("kind", ""))


def source_stations(src, link=None, rename=None):
    """[(net, sta, desc)] of a source dict (SeedLink stations, or the station of the GCF unit or the
    Gecko: the one its link receives now, else its own name after the naming table)."""
    if src.get("kind") == "gecko":
        g, link = src.get("gecko") or {}, link or {}
        desc = link.get("sitename") or g.get("desc", "")
        if link.get("station"):
            return [(*link["station"].split(".", 1), desc)]
        net, sta, _loc = names_of(rename, g.get("serial"), g.get("net"), g.get("sta"))
        return [(net, sta, desc)] if sta else []
    if src.get("kind") == "seedlink":
        return [(s.get("net", ""), s.get("sta", ""), s.get("desc", "")) for s in src.get("stations") or []]
    g = src.get("gcf") or {}
    return [(g.get("net", ""), g.get("sta", ""), g.get("desc", ""))] if g else []


class PropertiesDialog(QDialog):
    """Read-only key / value view of a source (its settings, what the probe found, link status)."""

    def __init__(self, title, data, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(620, 520)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Property", "Value"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        for key, value in data.items():
            self._add(self.tree.invisibleRootItem(), key, value)
        self.tree.expandToDepth(0)
        self.tree.resizeColumnToContents(0)
        self.tree.setColumnWidth(0, min(240, self.tree.columnWidth(0) + 20))
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tree, 1)
        lay.addWidget(box)

    def _add(self, parent, key, value):
        item = QTreeWidgetItem(parent, [str(key), ""])
        if isinstance(value, dict):
            for k, v in value.items():
                self._add(item, k, v)
        elif isinstance(value, (list, tuple)) and any(isinstance(v, (dict, list, tuple)) for v in value):
            for i, v in enumerate(value):
                self._add(item, i, v)
        else:
            text = ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)
            item.setText(1, text)
            item.setToolTip(1, text)


class SourcesPanel(QWidget):
    sourceSelected = Signal(str)        # id of the selected source ("" when none)
    selectionChanged = Signal()         # any row selected (the toolbar's Remove follows it)
    channelsRequested = Signal(list)    # SEED ids to open in a viewer window

    def __init__(self, engine, config, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self._dots = {}
        self._dialogs = []              # open non-blocking dialogs (kept alive until closed)
        self._last_selected = None
        self._held = []                 # rows whose port the old Gecko SeedLink service holds
        self._freeing = None            # time the old service was asked to stop (waiting for the port)
        self._waiting = []              # the rows that wait for their port since then
        self._offered = False           # the one question per run has been asked
        self.offer_box = None           # that question while it is open

        add = QPushButton(theme.icon("add"), "Add source")
        add.setToolTip("Add an instrument or SeedLink server by its IP address and port")
        add.clicked.connect(lambda: self.add_source())
        self.listen_button = QPushButton(theme.icon("reconnect"), "Start")
        self.listen_button.setToolTip("Receive again on the selected source or port")
        self.listen_button.clicked.connect(lambda _=False: self.listen_selected(True))
        self.stop_button = QPushButton(theme.icon("stop"), "Stop")
        self.stop_button.setToolTip("Stop receiving on the selected source or port (Start receives again)")
        self.stop_button.clicked.connect(lambda _=False: self.listen_selected(False))
        self.remove_button = QPushButton(theme.icon("remove"), "Remove")
        self.remove_button.setToolTip("Remove the selected source, or the selected computer that sends to this PC")
        self.remove_button.clicked.connect(lambda _=False: self.remove_selected())
        for b in (self.listen_button, self.stop_button, self.remove_button):
            b.setEnabled(False)
        self.summary = QLabel()
        self.summary.setStyleSheet(f"color: {theme.COLORS['muted']};")
        self.summary.setMinimumWidth(10)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemDoubleClicked.connect(lambda item, _col: self._request_channels(item))
        self.tree.currentItemChanged.connect(lambda *_: self._selection_changed())
        head = self.tree.header()
        head.setStretchLastSection(True)
        head.setSectionResizeMode(QHeaderView.Interactive)
        # what matters most (is it receiving?) first, so it is visible in a narrow dock; the
        # logical column numbers stay, only the order on screen changes
        for pos, col in enumerate((C_NAME, C_STATE, C_PACK, C_LAST, C_ADDR, C_KIND)):
            head.moveSection(head.visualIndex(col), pos)
        for col, width in ((C_NAME, 188), (C_STATE, 86), (C_PACK, 56), (C_LAST, 78), (C_ADDR, 120)):
            self.tree.setColumnWidth(col, width)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(add)
        top.addWidget(self.listen_button)
        top.addWidget(self.stop_button)
        top.addWidget(self.remove_button)
        top.addStretch(1)
        top.addWidget(self.summary, 0)

        # shown only while the old Gecko SeedLink service holds a port SeisZone needs
        self.old_service_bar = QWidget()
        self.old_service_label = QLabel()
        self.old_service_label.setWordWrap(True)
        self.old_service_label.setStyleSheet(f"color: {theme.COLORS['warn']};")
        self.free_button = QPushButton(FREE_ACTION_TEXT)
        self.free_button.setToolTip("Stops the old Gecko SeedLink service and switches it off (Windows asks for "
                                    "administrator permission). It is not uninstalled: you can switch it on "
                                    "again in Windows Services.")
        self.free_button.clicked.connect(lambda: self.free_ports())
        bar = QVBoxLayout(self.old_service_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(2)
        bar.addWidget(self.old_service_label)
        bar.addWidget(self.free_button)
        self.old_service_bar.setVisible(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        lay.addLayout(top)
        lay.addWidget(self.old_service_bar)
        lay.addWidget(self.tree, 1)
        self.refresh()

    # ------------------------------------------------------------------------------------
    # public contract
    # ------------------------------------------------------------------------------------
    def refresh(self):
        """Update the tree from config.sources(), engine.status() and the hub statistics."""
        now = time.time()
        status = self.engine.status() or {}
        stats = self.engine.hub.stats_snapshot()
        gecko, server = status.get("gecko") or {}, status.get("server") or {}
        self._update_old_service(gecko, server, now)
        rows = [self._source_row(src, status.get("sources") or {}, stats, now) for src in self.config.sources()]
        n = len(rows)
        rows.append(self._gecko_row(gecko, stats, now))
        rows.append(self._net_row(status.get("gcf_client") or {}, stats, now))
        rows.append(self._slin_row(status.get("seedlink_in") or {}, now))
        rows.append(self._server_row(server, now))
        self._sync(self.tree.invisibleRootItem(), rows)
        # 2.7.0 (the user: "0 of 0 sources receiving" while another PC's data arrived): every source
        # of data counts - the instruments added here, the Gecko recorders connected to this PC and
        # the computers that send here (GCF and SeedLink)
        groups = [("Instruments and servers", rows[:n])]
        for row in rows[n:]:
            kids = [c for c in row.get("children") or [] if c["key"][0] in ("gecko-link", "net-link", "slin-link")]
            if kids:
                groups.append((row["texts"][C_NAME], kids))
        total = sum(len(g) for _name, g in groups)
        receiving = sum(1 for _name, g in groups for r in g if r.get("live"))
        self.summary.setText(f"{receiving} of {total} source{'s' if total != 1 else ''} receiving")
        self.summary.setToolTip("\n".join(f"{name}: {sum(1 for r in g if r.get('live'))} of {len(g)} receiving"
                                          for name, g in groups))
        self._update_buttons()
        if GECKO_KEY in self._held and not self._offered and self._freeing is None and self._window_shown():
            self._offered = True        # asked once per run; the bar and the menu stay
            QTimer.singleShot(0, self.offer_stop_old_service)

    def _window_shown(self):
        """The window is on screen (not in the tray, not minimized): the one question waits for it."""
        win = self.window()
        return win.isVisible() and not win.isMinimized()

    def selected_source_id(self):
        """Id of the selected configured source (also when one of its station rows is selected)."""
        key = self._key(self.tree.currentItem())
        return key[1] if key and key[0] in ("source", "station") else ""

    def add_source(self, initial_text=""):
        """Open the Add source dialog (non-blocking: live data keeps flowing behind it)."""
        from .add_source_dialog import AddSourceDialog
        dlg = AddSourceDialog(self.engine, self.config, self, initial_text=initial_text)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        self._dialogs.append(dlg)

        def finished(result, d=dlg):
            if d in self._dialogs:
                self._dialogs.remove(d)
            if result == QDialog.Accepted and d.added_source:
                self.refresh()
                self._select_source(d.added_source["id"])
        dlg.finished.connect(finished)
        dlg.open()
        return dlg

    def selected_peer(self):
        """("gcf" | "seedlink", ip) of the selected computer that sends to this PC, or None."""
        key = self._key(self.tree.currentItem())
        if key and key[0] in ("net-link", "net-asked"):
            return "gcf", key[1]
        if key and key[0] == "slin-link":
            return "seedlink", key[1]          # "ip#id" of that SeismoVerse
        return None

    def can_remove(self):
        return bool(self.selected_source_id() or self.selected_peer())

    def remove_selected(self, confirm=True):
        """Remove the selected source, or the selected computer that sends to this PC."""
        peer = self.selected_peer()
        if peer is not None:
            return self.remove_peer(*peer, confirm=confirm)
        sid = self.selected_source_id()
        src = self.config.source(sid) if sid else None
        if not src:
            return False
        if confirm:
            ans = QMessageBox.question(
                self, "Remove source",
                f"Remove {self._label(src)}?\n\nSeismoVerse stops reading from it. Recordings already "
                "written stay on disk.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return False
        self.engine.remove_source(sid)
        log.info("source removed: %s", self._label(src))
        self.refresh()
        return True

    def remove_peer(self, kind, ip, confirm=True):
        """Remove a computer that sends to this PC: its channels go, its data are not used, it is
        told (and takes this PC out of its list)."""
        n = len(self.channels_of(self.tree.currentItem()))
        how = "GCF over UDP" if kind == "gcf" else "SeedLink over TCP"
        if confirm:
            ans = QMessageBox.question(
                self, "Remove computer",
                f"Remove {ip} ({how})?\n\nIts {n} channel{'s' if n != 1 else ''} leave the lists here, its data are "
                "no longer used, and it is told to stop sending to this PC (it takes this PC out of its list). "
                "Recordings already written stay on disk.\n\nTo get its data again, send from that PC again: "
                "you are then asked here.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return False
        self.engine.remove_peer(kind, ip)
        self.refresh()
        return True

    # ------------------------------------------------------------------------------------
    # Listen / Stop
    # ------------------------------------------------------------------------------------
    def listen_target(self, item=None):
        """What Listen / Stop act on for a row: ("source", sid, on) or ("port", what, on); on: it
        receives now (is not stopped). None for a row they do not apply to."""
        key = self._key(item if item is not None else self.tree.currentItem())
        if not key:
            return None
        if key[0] in ("source", "station"):
            src = self.config.source(key[1])
            return ("source", key[1], bool(src.get("enabled", True))) if src else None
        what = PORT_OF.get(key[0])
        if what is None:
            return None
        section = {"gecko": "gecko", "gcf_in": "gcf_client", "seedlink_in": "seedlink_in",
                   "seedlink_server": "seedlink_server"}[what]
        default = what in ("gecko", "seedlink_server")
        return "port", what, bool((self.config.get(section) or {}).get("enabled", default))

    def listen_selected(self, on):
        """Listen (on=True) or Stop the selected source or port. True when something changed."""
        target = self.listen_target()
        if target is None or target[2] == bool(on):
            return False
        kind, name, _now = target
        if kind == "source":
            self.engine.set_enabled(name, bool(on))
        else:
            self.engine.set_listening(name, bool(on))
        log.info("%s %s", PORT_NAME.get(name, name) if kind == "port" else f"source {name}",
                 "listening again" if on else "stopped")
        self.refresh()
        return True

    def _update_buttons(self):
        target = self.listen_target()
        self.listen_button.setEnabled(bool(target) and not target[2])
        self.stop_button.setEnabled(bool(target) and target[2])
        self.remove_button.setEnabled(self.can_remove())

    def reconnect_selected(self):
        sid = self.selected_source_id()
        if sid:
            self.engine.reconnect(sid)
        return bool(sid)

    def set_enabled_selected(self, enabled):
        sid = self.selected_source_id()
        if sid:
            self.engine.set_enabled(sid, bool(enabled))
            self.refresh()
        return bool(sid)

    # ------------------------------------------------------------------------------------
    # rows
    # ------------------------------------------------------------------------------------
    def _label(self, src):
        return f"'{src.get('name') or src.get('host')}' ({src.get('host')}:{src.get('port')})"

    def _source_row(self, src, link_status, stats, now):
        st = link_status.get(src["id"]) or {}
        enabled = src.get("enabled", True)
        mine_all = [s for s in stats.values() if s.get("source") == src["id"]]
        children = []
        for net, sta, desc in source_stations(src, st, self.config.get("gecko", "rename")):
            mine = [s for s in mine_all if s["net"] == net and s["sta"] == sta]
            last = max((s.get("last_arrival") or 0 for s in mine), default=0)
            live = enabled and _live(mine, now)
            children.append({"key": ("station", src["id"], f"{net}.{sta}"), "live": live, "stopped": not enabled,
                             "texts": [f"{net}.{sta}", desc or self.engine.hub.descriptions.get(f"{net}.{sta}", ""),
                                       f"{len(mine)} ch", state_text(live, not enabled),
                                       str(sum(s.get("packets", 0) for s in mine)), fmt_age(last, now)],
                             "tip": f"{net}.{sta} {desc}".strip() + f"\n{len(mine)} channel(s) received"})
        link = st.get("state") or ("stopped" if not enabled else "waiting")
        live = enabled and link == RECEIVING_STATE and _live(mine_all, now, st.get("last_packet"))
        detail = st.get("detail") or ""
        why = "" if live or not enabled else (detail or link)
        busy = detail.removeprefix("live - ") if detail.startswith("live - ") else st.get("note", "")  # Link.fetching()
        tip = [self._label(src), f"Kind: {source_kind_text(src)}", f"Link: {link}"]
        if st.get("detail"):
            tip.append(st["detail"])
        if st.get("note"):
            tip.append(f"{NOTE_TIP}: {st['note']}")
        if st.get("since"):
            tip.append(f"Connected since {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(st['since']))} UTC")
        if st.get("duplicates"):
            tip.append(f"Duplicate packets dropped: {st['duplicates']}")
        tip.append(STOP_TIP if enabled else LISTEN_TIP)
        return {"key": ("source", src["id"]), "icon": "gecko" if src.get("kind") == "gecko" else None, "live": live, "stopped": not enabled, "tip": "\n".join(tip),
                "texts": [src.get("name") or src.get("host", ""), f"{src.get('host')}:{src.get('port')}",
                          source_kind_text(src), state_text(live, not enabled, why, busy), str(st.get("packets", 0)),
                          fmt_age(st.get("last_packet"), now)],
                "children": children}

    def _gecko_row(self, g, stats, now):
        ports = ",".join(str(p) for p in g.get("ports") or []) or "-"
        links = g.get("links") or []
        stopped = not g.get("enabled", True)
        children = []
        for link in links:
            serial = link.get("serial") or "?"
            mine = [s for s in stats.values() if s.get("source") == f"gecko:{serial}"]
            last = max((s.get("last_arrival") or 0 for s in mine), default=0)
            live = _live(mine, now)
            children.append({"key": ("gecko-link", serial, link.get("peer", "")), "live": live,
                             "texts": [f"{serial}  {link.get('station', '')}", link.get("peer", ""),
                                       "Kelunji Gecko", state_text(live, False, "connected, no data yet",
                                                                   link.get("note", "")),
                                       str(link.get("records", 0)), fmt_age(last, now)],
                             "tip": "\n".join(x for x in (
                                 f"Gecko {serial} - {link.get('sitename', '')}".rstrip(" -"),
                                 f"Station {link.get('station', '')}", f"From {link.get('peer', '')}",
                                 f"{NOTE_TIP}: {link['note']}" if link.get("note") else "",
                                 f"Connected {fmt_age(link.get('since'), now)}" if link.get("since") else "") if x)})
        live = (not stopped and GECKO_KEY not in self._waiting and not g.get("error") and bool(g.get("listening"))
                and any(c["live"] for c in children))
        if GECKO_KEY in self._waiting:
            why = WAITING_TEXT
        elif g.get("error"):
            why = g["error"]
        elif not g.get("listening"):
            why = "not listening"
        else:
            why = "no Gecko connected" if not links else ""
        tip = (f"Kelunji Gecko recorders connect by themselves to this PC on TCP port {ports}. (A Gecko that waits "
               "to be called is added with Add source.)\n"
               f"Connected now: {len(links)}\n" + (LISTEN_TIP if stopped else STOP_TIP))
        if GECKO_KEY in self._held:
            tip += ("\n\nThe old Gecko SeedLink service holds this port, so the Gecko connects to it and "
                    f"not to SeismoVerse. Right-click: {FREE_ACTION_TEXT}.")
        return {"key": GECKO_KEY, "live": live, "stopped": stopped, "fixed": True, "tip": tip,
                "texts": [f"Gecko receiver :{ports}", "this PC", "Gecko in", state_text(live, stopped, why),
                          str(sum(x.get("records", 0) for x in links)), f"{len(links)} linked"],
                "children": children}

    def _net_row(self, g, stats, now):
        """Receive GCF: the data other computers send to this PC over UDP, one child row per
        computer (and per computer this PC asks that has sent nothing yet)."""
        stopped = not g.get("enabled", False)
        children = []
        senders = g.get("senders") or []
        for x in senders:
            ip = x.get("ip", "")
            live = bool(x.get("sending")) and not stopped
            stations = ", ".join(sorted(x.get("stations") or {})) or "-"
            children.append({"key": ("net-link", ip), "live": live, "stopped": stopped,
                             "texts": [f"{ip}  {stations}", x.get("address", ""), "GCF in",
                                       state_text(live, stopped, "nothing for a minute"), str(x.get("blocks", 0)),
                                       fmt_age(x.get("last"), now)],
                             "tip": "\n".join(y for y in (
                                 f"{x.get('software') or 'Another computer'} at {x.get('address', '')}",
                                 f"Stations: {stations}", f"Channels: {x.get('channels', 0)}",
                                 "Asked by this PC" if x.get("asked") else "Sends without being asked",
                                 REMOVE_TIP) if y)})
        have = {x.get("ip") for x in senders}
        for a in g.get("asked") or []:
            ip = str(a.get("address", "")).rsplit(":", 1)[0]
            if ip in have:
                continue
            children.append({"key": ("net-asked", ip), "live": False, "stopped": stopped,
                             "texts": [f"{ip}  {a.get('name') or ''}".strip(), a.get("address", ""), "GCF in (asked)",
                                       state_text(False, stopped, a.get("state") or "asked"), str(a.get("blocks", 0)),
                                       fmt_age(a.get("last"), now)],
                             "tip": f"This PC asks {a.get('address', '')} for its data.\n{REMOVE_TIP}"})
        k = sum(1 for x in senders if x.get("sending"))
        live = not stopped and k > 0
        why = g.get("error") or ("" if live else "no computer sends now")
        tip = (f"Other SeismoVerse PCs send their data to this PC on UDP port {g.get('port')} (their Data server > "
               f"Send - GCF over UDP).\nSending now: {k}\n" + (LISTEN_TIP if stopped else STOP_TIP))
        return {"key": NET_KEY, "live": live, "stopped": stopped, "fixed": True, "tip": tip,
                "texts": [f"Receive GCF :{g.get('port', '-')}", "this PC", "GCF in", state_text(live, stopped, why),
                          str(int(g.get("blocks") or 0)), f"{k} sending"],
                "children": children}

    def _slin_row(self, g, now):
        """Receive SeedLink: the data other SeismoVerse PCs send to this PC over TCP (they connect
        to its SeedLink port), one child row per computer."""
        stopped = not g.get("enabled", False)
        children = []
        senders = g.get("senders") or []
        for x in senders:
            ip = x.get("ip", "")
            live = (not stopped and bool(x.get("connected")) and x.get("last")
                    and now - float(x["last"]) < LIVE_AGE)
            stations = ", ".join(x.get("stations") or []) or "-"
            why = "connected, no data yet" if x.get("connected") else f"disconnected ({x.get('end_reason') or 'closed'})"
            children.append({"key": ("slin-link", x.get("key") or ip), "live": bool(live), "stopped": stopped,
                             "texts": [f"{ip}  {stations}", x.get("name") or ip, "SeedLink in",
                                       state_text(bool(live), stopped, why), str(x.get("packets", 0)),
                                       fmt_age(x.get("last"), now)],
                             "tip": "\n".join(y for y in (
                                 f"SeismoVerse on {x.get('name') or ip} ({ip}) sends over SeedLink (TCP)",
                                 f"Stations: {stations}", f"Channels: {x.get('channels', 0)}", REMOVE_TIP) if y)})
        k = sum(1 for c in children if c["live"])
        live = not stopped and k > 0
        if not g.get("server_on"):
            why = "the SeedLink server is stopped - nothing can arrive"
        else:
            why = "" if live else "no computer sends now"
        tip = (f"Other SeismoVerse PCs send their data to this PC over TCP, on its SeedLink port {g.get('port')} "
               "(their Data server > Send - SeedLink over TCP). The first time, you are asked.\n"
               f"Sending now: {k}\n" + (LISTEN_TIP if stopped else STOP_TIP))
        return {"key": SLIN_KEY, "live": live, "stopped": stopped, "fixed": True, "tip": tip,
                "texts": [f"Receive SeedLink :{g.get('port', '-')}", "this PC", "SeedLink in",
                          state_text(live, stopped, why), str(sum(int(x.get("packets") or 0) for x in senders)),
                          f"{k} sending"],
                "children": children}

    def _server_row(self, s, now):
        stopped = not s.get("enabled", True)
        peers = s.get("peers") or []
        children = [{"key": ("server-peer", p.get("peer", str(i))), "live": True,
                     "texts": [str(p.get("peer", "")), str(p.get("stations", "")), "client", "Connected",
                               str(p.get("packets", 0)), fmt_age(p.get("since"), now).replace(" ago", "")],
                     "tip": f"{p.get('peer', '')} reads {p.get('stations', '')}"}
                    for i, p in enumerate(peers)]
        k = int(s.get("clients") or len(peers))
        live = (not stopped and bool(s.get("listening")) and not s.get("error") and SERVER_KEY not in self._waiting
                and k > 0)
        if SERVER_KEY in self._waiting:
            why = WAITING_TEXT
        elif s.get("error"):
            why = s["error"]
        else:
            why = "" if live else "no program reads now"
        tip = (f"Other programs read every channel from SeismoVerse here (SeedLink, port {s.get('port')}); other "
               "SeismoVerse PCs also send here (Receive SeedLink).\n" + (LISTEN_TIP if stopped else STOP_TIP))
        if SERVER_KEY in self._held:
            tip += (f"\n\nThe old Gecko SeedLink service holds this port. Right-click: {FREE_ACTION_TEXT}.")
        return {"key": SERVER_KEY, "live": live, "stopped": stopped, "fixed": True, "tip": tip,
                "texts": [f"SeedLink server :{s.get('port', '-')}", s.get("bind", "this PC") or "this PC",
                          "SeedLink out", state_text(live, stopped, why), str(sum(p.get("packets", 0) for p in peers)),
                          f"{k} client{'s' if k != 1 else ''}"],
                "children": children}

    # ------------------------------------------------------------------------------------
    # tree upkeep
    # ------------------------------------------------------------------------------------
    @staticmethod
    def _key(item):
        return item.data(0, KEY_ROLE) if item is not None else None

    def _icon(self, state):
        color = theme.COLORS["ok"] if state == LISTENING else theme.COLORS["danger"]
        if color not in self._dots:
            self._dots[color] = _dot(color)
        return self._dots[color]

    def _sync(self, parent, rows):
        """Make the children of `parent` exactly `rows` (in order), re-using items by key."""
        existing = {self._key(parent.child(i)): parent.child(i) for i in range(parent.childCount())}
        wanted = [r["key"] for r in rows]
        for key, item in existing.items():
            if key not in wanted:
                parent.removeChild(item)
        for pos, row in enumerate(rows):
            item = existing.get(row["key"])
            new = item is None
            if new:
                item = QTreeWidgetItem()
                item.setData(0, KEY_ROLE, row["key"])
                item.setTextAlignment(C_PACK, Qt.AlignRight | Qt.AlignVCenter)
                if row.get("fixed"):
                    f = QFont(item.font(0))
                    f.setBold(True)
                    item.setFont(0, f)
                parent.insertChild(pos, item)
            elif parent.indexOfChild(item) != pos:
                expanded = item.isExpanded()
                parent.takeChild(parent.indexOfChild(item))
                parent.insertChild(pos, item)
                item.setExpanded(expanded)
            for col, text in enumerate(row["texts"]):
                if item.text(col) != text:
                    item.setText(col, text)
            item.setToolTip(C_NAME, row.get("tip", ""))
            item.setToolTip(C_STATE, row["texts"][C_STATE] + ("\n\n" + row["tip"] if row.get("tip") else ""))
            if "live" in row:
                item.setIcon(C_STATE, self._icon(LISTENING if row["live"] else NO_DATA))
                item.setForeground(C_STATE, QColor(theme.COLORS["ok" if row["live"] else "danger"]))
            icon = row.get("icon") or ROW_ICONS.get(row["key"][0])
            if icon:
                item.setIcon(C_NAME, theme.icon(icon))
            self._sync(item, row.get("children", []))
            if new and parent is self.tree.invisibleRootItem():
                item.setExpanded(True)  # top-level rows start open; the user's choice is kept after

    def _select_source(self, sid):
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            if self._key(root.child(i)) == ("source", sid):
                self.tree.setCurrentItem(root.child(i))
                return

    def _selection_changed(self):
        sid = self.selected_source_id()
        if sid != self._last_selected:
            self._last_selected = sid
            self.sourceSelected.emit(sid)
        self._update_buttons()
        self.selectionChanged.emit()

    # ------------------------------------------------------------------------------------
    # context menu and actions
    # ------------------------------------------------------------------------------------
    def channels_of(self, item):
        """SEED ids the hub holds for a row: a source, one of its stations, a Gecko link or the
        whole Gecko receiver."""
        key = self._key(item)
        if not key:
            return []
        stats = self.engine.hub.stats_snapshot()
        if key[0] == "source":
            match = [s for s in stats.values() if s.get("source") == key[1]]
        elif key[0] == "station":
            match = [s for s in stats.values()
                     if s.get("source") == key[1] and f"{s['net']}.{s['sta']}" == key[2]]
        elif key[0] == "gecko-link":
            match = [s for s in stats.values() if s.get("source") == f"gecko:{key[1]}"]
        elif key == GECKO_KEY:
            match = [s for s in stats.values() if str(s.get("source", "")).startswith("gecko:")]
        elif key[0] in ("net-link", "net-asked"):
            match = [s for s in stats.values() if s.get("source") == f"{NET_PREFIX}{key[1]}"]
        elif key == NET_KEY:
            match = [s for s in stats.values() if str(s.get("source", "")).startswith(NET_PREFIX)]
        elif key[0] == "slin-link":
            match = [s for s in stats.values() if s.get("source") == f"{SLIN_PREFIX}{key[1]}"]
        elif key == SLIN_KEY:
            match = [s for s in stats.values() if str(s.get("source", "")).startswith(SLIN_PREFIX)]
        else:
            match = []
        return sorted(s["sid"] for s in match)

    def _request_channels(self, item):
        sids = self.channels_of(item)
        if sids:
            self.channelsRequested.emit(sids)

    def build_menu(self, item):
        """The context menu for a row (separate from showing it, so it can be tested)."""
        m = QMenu(self)
        key = self._key(item)
        sids = self.channels_of(item)
        act = m.addAction(theme.icon("channel"), f"Open in a viewer ({len(sids)} channels)", lambda: self._request_channels(item))
        act.setEnabled(bool(sids))
        if key:
            self.tree.setCurrentItem(item)
        target = self.listen_target(item)
        if target is not None:
            m.addSeparator()
            m.addAction(theme.icon("reconnect"), "Start", lambda: self.listen_selected(True)).setEnabled(not target[2])
            m.addAction(theme.icon("stop"), "Stop", lambda: self.listen_selected(False)).setEnabled(target[2])
        if key and key[0] in ("source", "station"):
            src = self.config.source(key[1]) or {}
            enabled = src.get("enabled", True)
            m.addAction(theme.icon("reconnect"), "Reconnect", self.reconnect_selected).setEnabled(enabled)
            m.addAction(theme.icon("remove"), "Remove...", self.remove_selected)
            m.addSeparator()
            m.addAction("Properties...", lambda: self.show_properties(key[1]))
        elif key and key[0] in PORT_OF:
            if key[0] in ("net-link", "net-asked", "slin-link"):
                m.addAction(theme.icon("remove"), "Remove...", self.remove_selected)
            if key in self._held:
                m.addSeparator()
                m.addAction(FREE_ACTION_TEXT, self.free_ports).setEnabled(self._freeing is None)
            m.addSeparator()
            m.addAction("Properties...", lambda: self.show_properties(None, key))
        return m

    # ------------------------------------------------------------------------------------
    # the old Gecko SeedLink service
    # ------------------------------------------------------------------------------------
    def _update_old_service(self, gecko, server, now):
        """Which rows the old service holds; the bar above the tree; the end of the wait."""
        held = [key for key, st in ((GECKO_KEY, gecko), (SERVER_KEY, server))
                if st.get("error") and st.get("owner") == OLD_SERVICE]
        self._held = held
        if self._freeing is not None:
            # the wait ends when the engine listens on those ports (no error left), not as soon
            # as the old service lets go: a port can stay busy a moment longer
            waiting = [key for key, st in ((GECKO_KEY, gecko), (SERVER_KEY, server))
                       if key in self._waiting and st.get("error")]
            if not waiting or now - self._freeing > FREE_WAIT:
                if waiting:
                    log.warning("the ports are still not free %.0f s after the old Gecko SeedLink service was "
                                "asked to stop", now - self._freeing)
                self._freeing, waiting = None, []
            self._waiting = waiting
        if not held and self._freeing is None:
            self.old_service_bar.setVisible(False)
            return
        port_text = " and ".join(str(p) for p in self._held_ports(gecko, server, held or self._waiting))
        if self._freeing is not None:
            self.old_service_label.setText(f"{WAITING_TEXT} The old Gecko SeedLink service is being stopped; "
                                           f"SeismoVerse takes port {port_text} as soon as it is free.")
        elif GECKO_KEY in held:
            self.old_service_label.setText(f"Port {port_text} is used by the old Gecko SeedLink service: your Gecko "
                                           "recorder connects to it, not to SeismoVerse.")
        else:
            self.old_service_label.setText(f"Port {port_text} is used by the old Gecko SeedLink service, so "
                                           "SeismoVerse's SeedLink server cannot start.")
        self.free_button.setEnabled(self._freeing is None)
        self.old_service_bar.setVisible(True)

    @staticmethod
    def _held_ports(gecko, server, keys):
        out = []
        if GECKO_KEY in keys:
            listening = set(gecko.get("listening") or [])
            out += [p for p in gecko.get("ports") or [] if p not in listening]
        if SERVER_KEY in keys and server.get("port") is not None:
            out.append(server["port"])
        return out

    def offer_stop_old_service(self):
        """The one question per run: stop the old service so the Gecko connects to SeisZone?
        (non-blocking; "Stop old service" calls free_ports)."""
        if not self._held or self._freeing is not None or self.offer_box is not None:
            return None
        box = QMessageBox(QMessageBox.Question, OFFER_TITLE, OFFER_TEXT, QMessageBox.NoButton, self)
        stop = box.addButton(OFFER_STOP, QMessageBox.AcceptRole)
        box.addButton(OFFER_LATER, QMessageBox.RejectRole)
        box.setDefaultButton(stop)
        box.setAttribute(Qt.WA_DeleteOnClose)

        def answered(button):
            self.offer_box = None
            if box.buttonRole(button) == QMessageBox.AcceptRole:
                self.free_ports()
            else:
                log.info("the old Gecko SeedLink service keeps running (Not now)")
        box.buttonClicked.connect(answered)
        box.rejected.connect(lambda: setattr(self, "offer_box", None))
        self.offer_box = box
        box.open()
        return box

    def free_ports(self):
        """Stop and disable the old Gecko SeedLink service (Windows asks for administrator
        permission). True when that was started: the rows then wait for the port."""
        if self._freeing is not None or not self._held:   # one stop at a time; the port may be free already
            return False
        if not ports.stop_old_service():
            return False
        self._freeing, self._waiting = time.time(), list(self._held)
        self.refresh()
        return True

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            m = QMenu(self)
            m.addAction(theme.icon("add"), "Add source...", lambda: self.add_source())
        else:
            m = self.build_menu(item)
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def properties(self, sid=None, key=None):
        """The details shown by Properties: the source's settings and what the probe found,
        plus the live link status; or the receiver / server status for the fixed rows."""
        status = self.engine.status() or {}
        if sid:
            src = self.config.source(sid) or {}
            data = {k: v for k, v in src.items() if k != "details"}
            data["details"] = src.get("details") or {}
            data["link"] = (status.get("sources") or {}).get(sid, {})
            return f"Source {src.get('name') or src.get('host', '')}", data
        if key and key[0] in ("gecko", "gecko-link"):
            return "Gecko receiver", status.get("gecko") or {}
        if key and key[0] in ("net", "net-link", "net-asked"):
            return "Data from other computers (GCF)", status.get("gcf_client") or {}
        if key and key[0] in ("slin", "slin-link"):
            return "Data from other computers (SeedLink)", status.get("seedlink_in") or {}
        return "SeedLink server", status.get("server") or {}

    def show_properties(self, sid=None, key=None):
        title, data = self.properties(sid, key)
        dlg = PropertiesDialog(title, data, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.open()
        return dlg
