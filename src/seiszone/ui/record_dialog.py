"""RecordDialog: watch, stop and start recordings (core.recorder.RecordingManager, plan.md 5.11).

Top: every recording with its state, channels, files, size, last write, folder and errors, with
Stop and Open folder. Bottom: "New recording" - name, folder, channels (all channels, also ones
that appear later, or a chosen list), sample rates, file length and file layout, with the free
disk space of the folder.

Sample rate (2.7.0): "Original sample rate" - every channel exactly as its instrument sends it -
or "Custom sample rate" N sps: channels faster than N are low-pass filtered and resampled down
to N (core/resample.py) into the folder "<folder>/N sps". A custom rate above the rate of a
channel of the recording is refused: the dialog says so in red, names those channels, and Start
recording stays off until the rate is lowered or they are unticked ("Untick them" does that).
The channel list shows each rate. Recordings run until the user stops them and SeisZone never
deletes their files; low disk space only warns.

The dialog is a window of its own (minimize and maximize buttons, its own taskbar button) that
can stay open beside SeisZone. A divider between the two parts is dragged up or down to give
the recordings list more or less room; size, place and divider are kept for the next time
(config ui "record_geometry" / "record_splitter").
"""

import logging
import os
import time

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QScrollArea,
                               QSizePolicy, QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import paths
from ..core.recorder import RATE_LIMIT, custom_folder, project_folder, rates_text, record_path, station_of
from . import theme

log = logging.getLogger("seiszone")

FILE_MINUTES = [(15, "15 minutes"), (30, "30 minutes"), (60, "60 minutes")]
LAYOUTS = [("channel", "One file per channel"), ("station", "One file per station (all its channels)")]
COLUMNS = ["Name", "State", "Started (UTC)", "Channels", "Files", "Size", "Last write", "Folder", "Errors"]
RATE_CHOICES = [("original", "Original sample rate"), ("custom", "Custom sample rate")]
SLOW_LISTED = 6           # channels named in the red note (the rest are counted)
ID_ROLE = Qt.UserRole + 1


def fmt_utc(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) if t else ""


def human_bytes(n):
    from .main_window import human_bytes as hb  # one formatting for the whole program
    return hb(n)


def open_folder(folder):
    from .main_window import open_folder as of
    of(folder)


def channels_text(sids, rates=None):
    rate = f", {rates_text(rates)}" if rates else ""
    if sids is None:
        return "all channels" + rate
    if len(sids) <= 3:
        return ", ".join(sids) + rate
    return f"{len(sids)} channels" + rate


def disk_text(free, warning):
    return warning or f"Free space on this drive: {human_bytes(free)}"


class RecordDialog(QDialog):
    def __init__(self, engine, config, parent=None, sids=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.setWindowTitle("Recordings")
        self.setWindowIcon(theme.icon("record"))
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinimizeButtonHint
                            | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
        self.resize(1000, 780)
        c = theme.COLORS

        # --- recordings --------------------------------------------------------------------
        self.table = QTreeWidget()
        self.table.setHeaderLabels(COLUMNS)
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.header().setSectionResizeMode(QHeaderView.Interactive)
        self.table.header().setStretchLastSection(True)
        for col, w in enumerate((150, 90, 130, 110, 45, 70, 90, 180)):
            self.table.setColumnWidth(col, w)
        self.table.currentItemChanged.connect(lambda *_: self._update_buttons())
        self.table.itemDoubleClicked.connect(lambda *_: self.open_selected_folder())
        self.empty = QLabel("No recordings yet. Start one below - it runs until you stop it, also across "
                            "restarts of SeismoVerse.")
        self.empty.setStyleSheet(f"color: {c['muted']};")
        self.stop_button = QPushButton(theme.icon("stop"), "Stop...")
        self.stop_button.clicked.connect(self.stop_selected)
        self.open_button = QPushButton("Open folder")
        self.open_button.clicked.connect(self.open_selected_folder)
        buttons = QHBoxLayout()
        buttons.addWidget(self.empty)
        buttons.addStretch(1)     # keeps the buttons small also when the "no recordings" text is hidden
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.stop_button)
        box = QGroupBox("Recordings")
        bl = QVBoxLayout(box)
        bl.addWidget(self.table, 1)
        bl.addLayout(buttons)

        # --- new recording -----------------------------------------------------------------
        rec = config.get("recording") or {}
        self.name = QLineEdit(time.strftime("Recording %Y-%m-%d %H:%M", time.gmtime()))
        self.name.setPlaceholderText("A name for this recording")
        self.folder = QLineEdit(rec.get("folder") or paths.recordings_dir())
        self.folder.textChanged.connect(lambda *_: self._update_disk())
        self.folder.textChanged.connect(lambda *_: hasattr(self, "start_button") and self._update_count())
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        frow = QHBoxLayout()
        frow.addWidget(self.folder, 1)
        frow.addWidget(browse)

        self.all_radio = QRadioButton("All channels (also channels that appear later)")
        self.chosen_radio = QRadioButton("Only the channels ticked below")
        group = QButtonGroup(self)
        group.addButton(self.all_radio)
        group.addButton(self.chosen_radio)
        self.all_radio.setChecked(True)
        self.all_radio.toggled.connect(lambda *_: self._update_channel_list())
        self.channel_list = QListWidget()
        self.channel_list.setMinimumHeight(120)
        self.channel_list.setAlternatingRowColors(True)
        self.channel_list.setUniformItemSizes(True)
        pre = set(sids or [])
        try:
            self._rates = {sid: float(st.get("rate") or 0) for sid, st in engine.hub.stats_snapshot().items()}
        except Exception:  # noqa: BLE001 - only shown, never needed to record
            self._rates = {}
        for sid in sorted(set(engine.hub.stream_ids()) | pre):
            item = QListWidgetItem(sid)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if sid in pre else Qt.Unchecked)
            desc = engine.hub.descriptions.get(".".join(sid.split(".")[:2]), "")
            rate = self._rates.get(sid)
            item.setText("    ".join(x for x in (sid, f"{rate:g} sps" if rate else "", desc) if x))
            item.setData(ID_ROLE, sid)
            self.channel_list.addItem(item)
        self.channel_list.itemChanged.connect(lambda *_: self._update_count())
        self.tick_all = QPushButton("All")
        self.tick_all.clicked.connect(lambda: self._tick(True))
        self.tick_none = QPushButton("None")
        self.tick_none.clicked.connect(lambda: self._tick(False))
        self.count = QLabel()
        self.count.setStyleSheet(f"color: {c['muted']};")
        crow = QHBoxLayout()
        crow.addWidget(self.chosen_radio)
        crow.addStretch(1)
        crow.addWidget(self.count)
        crow.addWidget(self.tick_all)
        crow.addWidget(self.tick_none)

        self.rate_mode = QComboBox()
        for key, text in RATE_CHOICES:
            self.rate_mode.addItem(text, key)
        self.rate_mode.setToolTip("Original: every channel exactly as its instrument sends it. Custom: channels "
                                  "faster than the rate you choose are filtered and resampled down to it.")
        self.rate_value = QSpinBox()
        self.rate_value.setRange(1, 5000)
        self.rate_value.setSuffix(" sps")
        rates_now = sorted({r for r in self._rates.values() if r > 0})
        self.rate_value.setValue(max(1, int(min([RATE_LIMIT] + rates_now[:1]))))
        self.rate_value.setToolTip("The sample rate of the recording. It cannot be above the rate an instrument "
                                   "sends (a sample rate is never raised).")
        rrow = QHBoxLayout()
        rrow.addWidget(self.rate_mode)
        rrow.addWidget(self.rate_value)
        rrow.addStretch(1)
        self.rate_flag = QLabel()           # red: the custom rate is above some channels' own rate
        self.rate_flag.setWordWrap(True)
        self.rate_flag.setTextFormat(Qt.PlainText)
        self.rate_flag.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.rate_flag.setStyleSheet(f"color: {c['danger']}; font-weight: 600;")
        self.rate_flag.hide()
        self.untick_slow = QPushButton("Untick them")
        self.untick_slow.setToolTip("Record only the ticked channels, without the channels slower than the custom rate")
        self.untick_slow.setAutoDefault(False)
        self.untick_slow.clicked.connect(lambda _=False: self.untick_slower())
        self.untick_slow.hide()
        frow2 = QHBoxLayout()
        frow2.addWidget(self.rate_flag, 1)
        frow2.addWidget(self.untick_slow, 0, Qt.AlignTop)
        self.rate_note = QLabel()
        self.rate_note.setWordWrap(True)
        self.rate_note.setStyleSheet(f"color: {c['muted']};")
        self.rate_mode.currentIndexChanged.connect(lambda *_: self._rates_changed())
        self.rate_value.valueChanged.connect(lambda *_: self._rates_changed())

        self.minutes = QComboBox()
        for m, text in FILE_MINUTES:
            self.minutes.addItem(text, m)
        self.minutes.setCurrentIndex(max(0, self.minutes.findData(int(rec.get("file_minutes") or 60))))
        self.layout_box = QComboBox()
        for key, text in LAYOUTS:
            self.layout_box.addItem(text, key)
        self.layout_box.setCurrentIndex(max(0, self.layout_box.findData(rec.get("layout") or "channel")))
        for choice in (self.minutes, self.layout_box):
            choice.currentIndexChanged.connect(lambda *_: self._update_hint())
        self.disk = QLabel()
        self.disk.setWordWrap(True)
        self.disk.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.start_button = QPushButton(theme.icon("record"), "Start recording")
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self.start_recording)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)

        new = QGroupBox("New recording")
        form = QFormLayout(new)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.addRow("Name", self.name)
        form.addRow("Folder", frow)
        form.addRow("", self.disk)
        form.addRow("Channels", self.all_radio)
        form.addRow("", crow)
        form.addRow("", self.channel_list)
        form.addRow("Sample rate", rrow)
        form.addRow("", frow2)
        form.addRow("", self.rate_note)
        form.addRow("File length", self.minutes)
        form.addRow("Files", self.layout_box)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.hint.setStyleSheet(f"color: {c['muted']};")
        form.addRow("", self.hint)
        self._update_hint()

        bottom = QHBoxLayout()
        bottom.addWidget(self.message, 1)
        bottom.addWidget(close)
        bottom.addWidget(self.start_button)

        inner = QWidget()          # the form scrolls when the divider leaves it little room
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.addWidget(new)
        self.new_area = QScrollArea()
        self.new_area.setWidgetResizable(True)
        self.new_area.setFrameShape(QFrame.NoFrame)
        self.new_area.setWidget(inner)
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(box)
        self.splitter.addWidget(self.new_area)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(9)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setStyleSheet(
            f"QSplitter::handle:vertical {{ background: {c['border']}; margin: 3px 120px; border-radius: 1px; }}"
            f"QSplitter::handle:vertical:hover {{ background: {c['accent']}; }}")
        self.splitter.handle(1).setToolTip("Drag up or down: a bigger or smaller recordings list")
        box.setMinimumHeight(110)
        lay = QVBoxLayout(self)
        lay.addWidget(self.splitter, 1)
        lay.addLayout(bottom)
        self._restore_size()

        self._show_rate_fields()
        self._update_channel_list()
        self._update_disk()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    # ------------------------------------------------------------------------------------
    # size and divider
    # ------------------------------------------------------------------------------------
    def _restore_size(self):
        geo = self.config.get("ui", "record_geometry") or ""
        try:
            if geo:
                self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii")))
        except (ValueError, UnicodeError):
            pass
        sizes = self.config.get("ui", "record_splitter") or []
        if (isinstance(sizes, list) and len(sizes) == 2 and all(isinstance(x, int) and x > 0 for x in sizes)):
            self.splitter.setSizes(sizes)
        else:
            self.splitter.setSizes([280, 440])

    def _save_size(self):
        try:
            self.config.update_section("ui", {
                "record_geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"),
                "record_splitter": [int(x) for x in self.splitter.sizes()]})
        except Exception:
            log.exception("could not keep the size of the Recordings window")

    def done(self, result):
        self._save_size()
        self.timer.stop()
        super().done(result)

    # ------------------------------------------------------------------------------------
    # recordings list
    # ------------------------------------------------------------------------------------
    def refresh(self):
        """Rebuild the list (a handful of rows, once a second), keeping the selection."""
        sessions = self.engine.recorder.sessions()
        current = self.selected_id()
        now = time.time()
        danger = QColor(theme.COLORS["danger"])
        self.table.clear()
        for s in sorted(sessions, key=lambda s: (s.get("state") != "recording", -(s.get("started") or 0))):
            last = s.get("last_write") or 0
            item = QTreeWidgetItem(self.table, [
                s.get("name", ""), s.get("state", ""), fmt_utc(s.get("started")),
                channels_text(s.get("sids"), s.get("rates")),
                str(s.get("files", 0)), human_bytes(s.get("bytes", 0)),
                f"{now - last:.0f} s ago" if last else "nothing yet", s.get("folder", ""),
                s.get("last_error") or ""])
            item.setData(0, ID_ROLE, s["id"])
            item.setIcon(1, theme.icon("record" if s.get("state") == "recording" else "stop"))
            item.setForeground(8, danger)
            tip = [f"{s.get('name', '')} ({s['id']})", f"Folder: {s.get('folder', '')}",
                   "Channels: " + ("all (also new ones)" if s.get("sids") is None else ", ".join(s["sids"])),
                   "Sample rate: " + rates_text(s.get("rates")),
                   f"File length: {s.get('file_minutes')} min, "
                   + ("one file per channel" if s.get("layout") == "channel" else "one file per station")]
            if s.get("stopped"):
                tip.append(f"Stopped: {fmt_utc(s['stopped'])} UTC")
            item.setToolTip(0, "\n".join(tip))
            item.setToolTip(7, s.get("folder", ""))
        if current:
            self._select(current)
        self.empty.setVisible(not sessions)
        self._update_buttons()
        self._update_disk()

    def selected_id(self):
        item = self.table.currentItem()
        return item.data(0, ID_ROLE) if item is not None else None

    def _select(self, rid):
        for i in range(self.table.topLevelItemCount()):
            if self.table.topLevelItem(i).data(0, ID_ROLE) == rid:
                self.table.setCurrentItem(self.table.topLevelItem(i))
                return

    def _session(self, rid):
        return next((s for s in self.engine.recorder.sessions() if s["id"] == rid), None)

    def _update_buttons(self):
        s = self._session(self.selected_id()) if self.selected_id() else None
        self.stop_button.setEnabled(bool(s and s.get("state") == "recording"))
        self.open_button.setEnabled(bool(s))

    def stop_selected(self):
        s = self._session(self.selected_id())
        if not s or s.get("state") != "recording":
            return False
        ans = QMessageBox.question(
            self, "Stop recording",
            f"Stop the recording '{s.get('name')}'?\n\nThe files written so far stay in\n{s.get('folder')}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return False
        self.engine.recorder.stop(s["id"])
        self._say(f"Recording '{s.get('name')}' stopped.")
        self.refresh()
        return True

    def open_selected_folder(self):
        s = self._session(self.selected_id())
        if s:
            open_folder(s.get("folder", ""))

    # ------------------------------------------------------------------------------------
    # new recording
    # ------------------------------------------------------------------------------------
    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Folder for the recordings", self.folder.text())
        if d:
            self.folder.setText(os.path.normpath(d))

    def _tick(self, on):
        for i in range(self.channel_list.count()):
            self.channel_list.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def select_channels(self, sids):
        """Tick exactly these channels for a new recording ("Record these channels")."""
        want = list(dict.fromkeys(sids))
        have = {self.channel_list.item(i).data(ID_ROLE) for i in range(self.channel_list.count())}
        for sid in want:
            if sid not in have:
                item = QListWidgetItem(sid)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setData(ID_ROLE, sid)
                self.channel_list.addItem(item)
        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            item.setCheckState(Qt.Checked if item.data(ID_ROLE) in want else Qt.Unchecked)
        if want:
            self.chosen_radio.setChecked(True)
        self._update_count()

    def ticked(self):
        return [self.channel_list.item(i).data(ID_ROLE) for i in range(self.channel_list.count())
                if self.channel_list.item(i).checkState() == Qt.Checked]

    def _update_hint(self):
        """Where the files go, with the file of now of the first channel as the example."""
        item = self.channel_list.item(0)
        sid = item.data(ID_ROLE) if item is not None else "XX.STA.00.HHZ"
        site = self.engine.hub.descriptions.get(station_of(sid), "") if item is not None else "Site name"
        example = record_path("", sid, time.time(), self.minutes.currentData(), self.layout_box.currentData(), site)
        example = example.replace("\\", "\\\u200b")            # may be broken into lines after a folder
        self.hint.setText("Folders: Year \\ Month \\ Day \\ Project \\ Hour, for example "
                          f"{example}. The project is the site name of the instrument (its station code when it has "
                          f"none). Days and hours are UTC. A new file starts every {self.minutes.currentData()} "
                          "minutes. SeismoVerse never deletes recordings.")

    def rate_choice(self):
        """The sample-rate choice of the form: None (original rates) or {"mode": "custom", "rate":
        sps} for recorder.start(rates=...)."""
        if self.rate_mode.currentData() != "custom":
            return None
        return {"mode": "custom", "rate": float(self.rate_value.value())}

    def slower_channels(self):
        """[(sid, rate)] of the recording's channels slower than the custom rate (they cannot be
        recorded at it): every channel with "All channels", the ticked ones otherwise."""
        rates = self.rate_choice()
        if rates is None:
            return []
        sids = self.ticked() if self.chosen_radio.isChecked() else \
            [self.channel_list.item(i).data(ID_ROLE) for i in range(self.channel_list.count())]
        out = [(sid, self._rates[sid]) for sid in sids
               if self._rates.get(sid) and self._rates[sid] < rates["rate"] * (1 - 1e-6)]
        return sorted(out, key=lambda x: (x[1], x[0]))

    def untick_slower(self):
        """Record only the ticked channels, without those slower than the custom rate."""
        slow = {sid for sid, _r in self.slower_channels()}
        if not slow:
            return 0
        if not self.chosen_radio.isChecked():
            for i in range(self.channel_list.count()):
                self.channel_list.item(i).setCheckState(Qt.Checked)
            self.chosen_radio.setChecked(True)
        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            if item.data(ID_ROLE) in slow:
                item.setCheckState(Qt.Unchecked)
        self._update_count()
        return len(slow)

    def _show_rate_fields(self):
        self.rate_value.setVisible(self.rate_mode.currentData() == "custom")

    def _rates_changed(self):
        self._show_rate_fields()
        self._update_count()

    def _update_channel_list(self):
        chosen = self.chosen_radio.isChecked()
        for w in (self.channel_list, self.tick_all, self.tick_none):
            w.setEnabled(chosen)
        self._update_count()

    def _update_count(self):
        n, total = len(self.ticked()), self.channel_list.count()
        self.count.setText(f"{n} of {total} ticked")
        rates = self.rate_choice()
        slow = self.slower_channels()
        if rates is None:
            self.rate_note.setText("Every channel is recorded exactly as its instrument sends it (its own sample rate, "
                                   "byte for byte).")
        else:
            r = rates["rate"]
            folder = custom_folder(self.folder.text().strip() or "<folder>", r)
            self.rate_note.setText(f"Channels faster than {r:g} sps are low-pass filtered (no aliasing) and resampled to "
                                   f"{r:g} sps; channels at {r:g} sps are recorded as they come. Files go to {folder}. "
                                   "The original data stay in the live buffer and the disk buffer.")
        if slow:
            r = rates["rate"]
            names = ", ".join(f"{sid} ({rate:g} sps)" for sid, rate in slow[:SLOW_LISTED])
            more = f" and {len(slow) - SLOW_LISTED} more" if len(slow) > SLOW_LISTED else ""
            low = min(rate for _sid, rate in slow)
            self.rate_flag.setText(
                f"{r:g} sps is above the rate the instrument sends for {len(slow)} channel{'s' if len(slow) != 1 else ''}: "
                f"{names}{more}. A custom sample rate cannot be higher than the instrument's sample rate. Choose "
                f"{low:g} sps or less, or untick these channels.")
        self.rate_flag.setVisible(bool(slow))
        self.untick_slow.setVisible(bool(slow))
        self.start_button.setEnabled(not slow)
        self.start_button.setToolTip("Lower the custom sample rate, or untick the channels named in red" if slow
                                     else "")

    def _update_disk(self):
        folder = self.folder.text().strip()
        if not folder:
            self.disk.setText("")
            return
        try:
            free, warning = self.engine.recorder.disk_status(folder)
        except OSError as e:
            free, warning = 0, f"The free space of {folder} cannot be read ({e})."
        self.disk.setText(disk_text(free, warning))
        self.disk.setStyleSheet(f"color: {theme.COLORS['danger' if warning else 'muted']};"
                                + (" font-weight: 600;" if warning else ""))

    def _say(self, text, error=False):
        self.message.setText(text)
        self.message.setStyleSheet(f"color: {theme.COLORS['danger' if error else 'ok']};")

    def start_recording(self):
        """Start a recording from the form; returns its id or None (the reason is shown)."""
        folder = self.folder.text().strip()
        if not folder:
            self._say("Choose a folder for the recording.", error=True)
            return None
        sids = None
        rates = self.rate_choice()
        if self.chosen_radio.isChecked():
            sids = self.ticked()
            if not sids:
                self._say("Tick at least one channel, or choose \"All channels\".", error=True)
                return None
        slow = self.slower_channels()
        if slow:
            self._say(f"{rates['rate']:g} sps is above the sample rate of {len(slow)} channel"
                      f"{'s' if len(slow) != 1 else ''} (see the red note): lower it or untick them.", error=True)
            return None
        name = self.name.text().strip()
        try:
            rid = self.engine.recorder.start(name, folder, sids=sids, file_minutes=self.minutes.currentData(),
                                             layout=self.layout_box.currentData(), rates=rates)
        except (ValueError, OSError) as e:
            self._say(f"The recording could not start: {e}", error=True)
            return None
        where = custom_folder(folder, rates["rate"]) if rates else folder
        self._say(f"Recording '{name or rid}' started: {channels_text(sids, rates)} -> {where}")
        self.name.setText(time.strftime("Recording %Y-%m-%d %H:%M", time.gmtime()))
        self.refresh()
        self._select(rid)
        return rid
