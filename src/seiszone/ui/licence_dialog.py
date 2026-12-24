"""Activation in the user interface (licence.py does the checking).

  * LicenceDialog: shows this PC's code with a Copy button and who to send it to, and opens the
    activation file that comes back. At the first start of an edition that needs activation, and
    later under Help > Activation... (to see the end date or open a new file before it ends).
  * ensure_activated(): called by app.main before the data engine starts.
  * ending_soon(): the message at start during the last 14 days.
"""

import html
import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout)

from .. import APP_NAME, edition, licence
from . import theme

log = logging.getLogger("seiszone")


class LicenceDialog(QDialog):
    def __init__(self, parent=None, at_start=False):
        super().__init__(parent)
        self.setWindowTitle(f"Activate {APP_NAME}")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumWidth(520)
        self.resize(560, 330)
        why = ""
        try:
            title = f"{APP_NAME} is activated on this PC"
            state = licence.describe(licence.installed())
            title += f" {state}" if state.startswith("until") else ""
        except licence.LicenceError as e:
            title, why = f"{APP_NAME} needs to be activated on this PC", str(e)
        head = QLabel()
        head.setPixmap(theme.app_icon().pixmap(48, 48))
        top_text = QLabel(f"<span style='font-size:13pt; font-weight:600'>{title}</span>"
                          + (f"<br>{html.escape(why)}" if why else ""))
        top_text.setWordWrap(True)
        top = QGridLayout()
        top.addWidget(head, 0, 0, Qt.AlignTop)
        top.addWidget(top_text, 0, 1)
        top.setColumnStretch(1, 1)

        emails = " or ".join(f"<b>{html.escape(e)}</b>" for e in edition.current().emails)
        step1 = QLabel("<b>1.</b> Copy this PC code and send it to "
                       + (f"{emails}, or to " if emails else "")
                       + f"the person who gave you {APP_NAME}.")
        self.code = QLineEdit()
        self.code.setReadOnly(True)
        self.code.setAlignment(Qt.AlignCenter)
        self.code.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 15pt; padding: 5px;")
        self.copy_button = QPushButton("Copy")
        self.copy_button.clicked.connect(self.copy)
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        row.addWidget(self.copy_button)
        step2 = QLabel("<b>2.</b> You get an activation file back. Save it on this PC, then open it here. "
                       "It works on this PC only and needs no internet.")
        self.open_button = QPushButton("Open activation file...")
        self.open_button.clicked.connect(self.open_file)
        for label in (step1, step2):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"color: {theme.COLORS['danger']};")
        box = QDialogButtonBox()
        box.addButton("Quit" if at_start else "Close", QDialogButtonBox.RejectRole)
        box.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.addLayout(top)
        lay.addWidget(step1)
        lay.addLayout(row)
        lay.addWidget(step2)
        lay.addWidget(self.open_button, 0, Qt.AlignLeft)
        lay.addWidget(self.status)
        lay.addStretch(1)
        lay.addWidget(box)
        try:
            self.code.setText(licence.pc_code())
        except licence.LicenceError as e:
            self.copy_button.setEnabled(False)
            self.status.setText(str(e))
        (self.copy_button if self.copy_button.isEnabled() else self.open_button).setDefault(True)

    def copy(self):
        QApplication.clipboard().setText(self.code.text())
        self.copy_button.setText("Copied")

    def open_file(self):
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        path, _filter = QFileDialog.getOpenFileName(self, "Open activation file", downloads,
                                                    "Activation files (*.lic);;All files (*)")
        if not path:
            return
        try:
            licence.install(path)
        except licence.LicenceError as e:
            log.info("activation file refused: %s", e)
            self.status.setText(str(e))
        else:
            self.accept()


def ensure_activated():
    """True when the program may start; an edition that needs activation asks for the file first."""
    why = licence.problem()
    if not why:
        return True
    log.info("activation needed: %s", why)
    return LicenceDialog(at_start=True).exec() == QDialog.Accepted


def ending_soon():
    """The message for the user when the activation ends within licence.WARN_DAYS days, or ""."""
    if not edition.current().activation:
        return ""
    try:
        lic = licence.installed()
    except licence.LicenceError:
        return ""
    days = licence.days_left(lic)
    if days is None or days >= licence.WARN_DAYS:
        return ""
    when = "within a day" if days < 1 else "in 1 day" if days == 1 else f"in {days} days"
    return (f"The activation of {APP_NAME} on this PC ends {when}. After that it does not start any more. "
            "Help > Activation... shows the PC code to send for a new activation file. Your recordings are kept.")
