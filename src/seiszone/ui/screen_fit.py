"""Keep a window on the screen: never taller or wider than the screen's free area (without the
taskbar), and never with its title bar above the top edge or off a side - the title bar must
stay reachable so the window can be moved. Used for every window the main window opens
(MainWindow._open) and by the Data server window itself.

Rule (2.7.0, the user's: "every new window and menu must fit every screen resolution"): a
window's content can always become smaller than the screen - long content scrolls
(scroll_body: the content in a QScrollArea, the buttons below it, always visible) and long
texts wrap - so fit_to_screen can really make it fit. tests/test_ui_shell.py checks every
window at MIN_SCREEN (a 1024 x 768 screen at 125 % scaling with the taskbar, or a 1024 x 600
netbook).

On a small screen or with Windows display scaling (125 % on a 1920 x 1080 screen leaves 824
points of height) a window centred over the main window could start above the top of the
screen; its title bar was then out of reach."""

from PySide6.QtCore import QEvent, QObject, QRect, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QFrame, QMainWindow, QScrollArea

MARGIN = 8               # points kept free around the window
TITLE_GUESS = 32         # title bar + frame height before Windows has drawn the frame
MIN_SCREEN = (800, 560)  # the smallest free screen area every window must fit (points)


def scroll_body(widget):
    """`widget` (a window's content, without its buttons) in a QScrollArea without a frame: the
    window can then be as small as the screen, and the buttons below stay in view."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(widget)
    return area


def available_rect(w):
    """The free area (without the taskbar) of the screen the window is on."""
    scr = None
    try:
        scr = w.screen()
    except RuntimeError:
        scr = None
    if scr is None:
        scr = QGuiApplication.screenAt(w.frameGeometry().center()) or QGuiApplication.primaryScreen()
    return scr.availableGeometry() if scr is not None else QRect()


def fit_to_screen(w, avail=None):
    """Shrink the window to the free screen area if it is larger, and move it so its whole frame
    (title bar included) is inside. Returns True when the window was changed."""
    avail = QRect(avail) if avail is not None else available_rect(w)
    if not avail.isValid() or avail.isEmpty():
        return False
    frame, geo = w.frameGeometry(), w.geometry()
    extra_w = frame.width() - geo.width()
    extra_h = frame.height() - geo.height()
    if extra_h <= 0 and w.isWindow():
        extra_h = TITLE_GUESS            # not drawn yet: allow for the title bar
    max_w = max(1, avail.width() - extra_w - 2 * MARGIN)
    max_h = max(1, avail.height() - extra_h - 2 * MARGIN)
    changed = False
    if geo.width() > max_w or geo.height() > max_h:
        w.resize(min(geo.width(), max_w), min(geo.height(), max_h))
        changed = True
    frame = w.frameGeometry()
    fw = frame.width() if frame.width() > w.width() else w.width() + extra_w
    fh = frame.height() if frame.height() > w.height() else w.height() + extra_h
    x = min(max(frame.x(), avail.left() + MARGIN), avail.left() + avail.width() - fw - MARGIN)
    y = min(max(frame.y(), avail.top() + MARGIN), avail.top() + avail.height() - fh - MARGIN)
    x, y = max(x, avail.left()), max(y, avail.top())     # a window still too large: top-left first
    if (x, y) != (frame.x(), frame.y()):
        w.move(x, y)                     # move() places the frame (title bar) of a window
        changed = True
    return changed


def keep_on_screen(w):
    """fit_to_screen now and once more when Windows has drawn the frame (its real size)."""
    fit_to_screen(w)
    QTimer.singleShot(0, lambda: _later(w))


def _later(w):
    try:
        if w.isVisible() and not w.isMaximized() and not w.isFullScreen():
            fit_to_screen(w)
    except RuntimeError:                 # closed (deleted) in the meantime
        pass


class FitOnShow(QObject):
    """Application event filter: every dialog and main window is kept on the screen when it is
    shown (keep_on_screen) - also those opened from the viewers, the Sources panel and windows
    added later, without each having to remember it."""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Show and isinstance(obj, (QDialog, QMainWindow)):
            try:
                if obj.isWindow() and not obj.isMaximized() and not obj.isFullScreen():
                    keep_on_screen(obj)
            except RuntimeError:         # being deleted
                pass
        return False


def install(app):
    """Keep every window the application shows on the screen (once per application)."""
    f = getattr(app, "_seismoverse_fit", None)
    if f is None:
        f = FitOnShow(app)
        app.installEventFilter(f)
        app._seismoverse_fit = f
    return f


def uninstall(app):
    """Undo install() (tests that share one application)."""
    f = getattr(app, "_seismoverse_fit", None)
    if f is not None:
        app.removeEventFilter(f)
        app._seismoverse_fit = None
