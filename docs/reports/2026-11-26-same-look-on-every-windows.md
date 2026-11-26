# The same SeismoVerse look on every Windows PC - check and plan (2026-11-26, nothing changed)

The user installed 2.3.0 on a second computer (Windows 11 Pro) through Help > Check for updates.
It looked different from the development PC (Windows 10 Pro): Sources and Channels side by side
there, only Channels here. Asked: the UI must look the same on every Windows computer from
Windows 7 to Windows 11; check the code first and report, change nothing, push nothing.

## 1. Why the two screenshots differ

Not Windows 10 vs 11. Each computer keeps its own window layout in its own settings file
(config.json "ui" > "state"; this PC: %APPDATA%\SeisZone, the second: %APPDATA%\SeismoVerse).
This PC's saved layout, decoded read-only: the **Sources panel is hidden and floating** (it was
once pulled out into its own window and closed). The second computer is a new install, so it
shows the standard layout (Sources left, Channels right, Log below). An update never changes
the saved layout.

## 2. What is already the same on every Windows 10 / 11 PC (checked)

* Style: SeismoVerse draws its controls itself (Qt "Fusion" style + its own colours +
  stylesheet, ui/theme.py), so the Windows 10 or 11 look of buttons, lists, tabs is not used.
* Fonts: Segoe UI 9 pt and Consolas for logs; both are part of every Windows 10 and 11.
* Icons: drawn in code, no Windows icons.
* Test with two very different fake "Windows colours" under SeismoVerse's theme: the main
  window, menu bar, dock panels, tables with scroll bars and tick boxes, menus, radio buttons,
  tick boxes, text boxes, lists, tabs, progress bar, message boxes and log text look **pixel
  for pixel the same**.
* Screen sizes: the main window rendered at 1920x1032, 1536x824 (this PC, 125 %), 1366x720 and
  1280x672 (a 1920x1080 laptop at 150 %): every toolbar button stays visible, panels fit, tables
  scroll.

## 3. What can still differ (found)

| # | What | Why | Fix (one central place, so the whole program) |
|---|---|---|---|
| A | **Link colour** (blue underlined links, e.g. in the update window's "What's new") | ui/theme.py sets 12 of the 22 colour roles; Link, LinkVisited, Light, Midlight, Mid, Dark, Shadow, BrightText, Accent and NoRole still come from Windows (light/dark mode, accent colour). The test showed links change; the others are not drawn today, but a future window could use them | theme.apply sets every colour role in both themes; a test fails if any role is left to Windows |
| B | **Title bar colour** (white or dark) | drawn by Windows; Qt makes it dark when Windows is set to dark mode, and Windows 10 and 11 behave differently | pin one colour scheme for the program (QStyleHints.setColorScheme), so the title bar is the same everywhere whatever Windows is set to; to be tested on both computers |
| C | **Window layout** per computer | panels can be closed, pulled out, moved; it is remembered per computer and there is no way back | View > **Reset window layout** (standard layout in one click); optionally lock the panels so they cannot be closed or pulled out by accident |
| D | **Future Qt versions** | Qt 6.12 is the last Qt version that runs on Windows 10. requirements.txt says PySide6>=6.12, so a later build could take Qt 6.13 and SeismoVerse would no longer start on Windows 10 PCs like this one | pin PySide6 to 6.12.x (long-term support until about 2031); build.py refuses another Qt version |
| E | Installer minimum | MinVersion=10.0 lets setup run on old Windows 10 builds (before 1809) that Qt 6.12 does not support | MinVersion=10.0.17763, so setup gives a clear message there |

## 4. What Windows draws itself (stays as each Windows shows it)

Window frame and corners (rounded on Windows 11, square on Windows 10), the title bar buttons,
the Open/Save file windows and the Print window (Windows Explorer's own), tray notifications, the
administrator prompt and the taskbar. Making these identical would need SeismoVerse to draw its
own window frame, which breaks Windows features (snapping, accessibility): not recommended.

## 5. Windows 7, 8 and 8.1

Not possible with SeismoVerse as it is built today:

* Qt 6.12 runs only on Windows 10 (1809 or newer) and Windows 11.
* Python 3.14 runs on Windows 8.1 or newer at best; the last Python for Windows 7 is 3.8.
* The installer already refuses Windows older than 10 with a message.

A Windows 7/8 version would be a second program: Python 3.8, Qt 5.15 (PySide2), older numpy,
scipy and pyqtgraph, with much of the code adapted, built and tested separately, on systems that
get no security updates any more (Windows 7 since 2020, 8.1 since 2023). Not recommended.

## 6. How the fixes would be checked

* A test that every colour role is set in both themes, and the two-colour test above again:
  0 differing pixels in every widget, including links.
* Unit tests for Reset window layout and the pinned Qt version.
* A test build installed on both computers (Windows 10 here, Windows 11 there), screenshots
  compared, also with Windows switched to dark mode.

## 7. Made in 2.3.1 (at the user's OK "Yes, make 2.3.1"; not pushed)

* A: ui/theme.py `palette()` sets all 21 colour roles in all three groups (Qt keeps nothing for
  NoRole, which is no colour); links and the Accent role use the theme's accent. Real Windows
  palettes (Qt's light and dark scheme on this PC, the pin switched off): 2.3.0 differs in 1262
  pixels (links in labels and the update window, the menu tick box); 2.3.1 differs only in the
  menu tick box (130 px), which Qt's Fusion style draws from the colour scheme itself: covered
  by B.
* B: `theme.pin_color_scheme()` sets Qt's colour scheme to Light whatever Windows is set to, so
  the title bar stays white, as both PCs showed it before (a black one would be
  TITLE_BAR_SCHEME = Dark). Real windows on this Windows 10: not pinned white, pinned white,
  pinned to Dark black, so the pin decides, not Windows. With A + B: 0 differing pixels between
  the Windows light and dark palettes in every widget tested. Compared with 2.3.0 on this PC
  only the two links changed colour (dark blue -> teal).
* C: View > Reset window layout (`MainWindow.reset_layout`): Sources docked on the left, Log
  docked at the bottom, both shown, standard sizes, saved at once. Checked on a copy of this
  PC's saved layout (Sources hidden and floating -> docked on the left, shown). The panels are
  not locked (they can still be moved and pulled out).
* D: requirements.txt `PySide6>=6.12,<6.13`; installer/build.py `check_qt()` stops a build with
  any other PySide6 / Qt.
* E: installer MinVersion=10.0.17763 with its own message (WinVersionTooLowError).
* Tests: test_reset_window_layout, test_theme_sets_every_colour_itself,
  test_title_bar_colour_scheme_is_pinned (test_ui_shell.py); test_windows_versions_qt_612_runs_on,
  test_built_only_with_qt_612 (test_installer.py). Manual and user guide: Reset window layout,
  Windows versions, a troubleshooting row.
* Still to check on the Windows 11 PC: the title bar and the look after installing 2.3.1.

Sources: doc.qt.io "Qt for Windows" (Qt 6.12: Windows 10 1809+ and 11; last version for
Windows 10); docs.python.org "Using Python on Windows" and cpython issue 121458; qt.io blog
"Dark mode on Windows 11 with Qt 6.5"; doc.qt.io QStyleHints.
