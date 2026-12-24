"""What's new in each version, newest first: shown by Help > What's new (ui/update_dialog.py
WhatsNewDialog) and published as the notes of the GitHub release (installer/publish.py takes them
from here), which is what the update window of an older SeismoVerse shows under "What's new" when
it offers the update (Help > Check for updates, and the daily check).

Every new version gets its entry here BEFORE it is published: publish.py refuses a version
without one, and tests/test_whats_new.py checks that the program's own version has one.
Plain Markdown, written for the user (QTextBrowser.setMarkdown and GitHub both show it).
"""

from . import APP_NAME, VERSION

# (version, what is new in it); newest first
ENTRIES = (
    ("2.7.8", """\
**Recordings in folders by date, project and hour.** Every recording is now stored as **Year > Month > Day >
Project > Hour**, for example `2026\\12\\24\\Kumari\\10`, with one file per channel and with one file per station:

- The **project** is the site name of the instrument, the one in its box in the viewer. An instrument without a
  site name uses its station code.
- Days and hours are **UTC**, like the times in the file names. The file names are the same as before.
- **Older recordings stay where they are.** The viewers and the export read both. A recording that is running goes
  on by itself: the hour already begun is finished in its old folder, the next one goes into the new folders.

**The channel column of a viewer can be made wider or narrower.** Drag its right edge with the mouse, so that long
site names can be read or the traces get more room. Double-click the edge for the standard width. Every viewer
keeps its own width.

Also new since 2.7.3 (2.7.4 to 2.7.7 were not published):

- **Kelunji Geckos in Add source**: with their IP address and port **58772** (USR-W610 set to **TCP Server**), as
  many as you like on the same port. Two Geckos with the same station name are reported.
- **Data from before the connection**: after you add an instrument, SeismoVerse fetches what it measured before
  that, up to one day back, the newest minutes first; from its SeedLink server, from the **memory card** of Güralp
  units with a web page, or from a GCF server that numbers its blocks. It goes on after a broken connection.
- **Sources panel**: the **Listen** button is now called **Start** (**Start / Stop / Remove**).
- **Help > What's new** shows what changed in each version, and **Help > Check for updates...** shows what is new in
  an update before you install it.
- **About** shows the owner of this copy, the email addresses and the copyright, when it has an owner.
- **Help > Open-source licences** shows the licences of the open-source parts.
- **Activation**: some copies ask for an activation file at the first start. It needs no internet.
"""),
    ("2.7.7", """\
**Kelunji Geckos in Add source.** A Gecko can now be added like any other instrument, with its IP address and
port:

- Set the Gecko's USR-W610 to **TCP Server** with port **58772**, click **Add source**, type its IP address and
  58772, then **Detect** and **Add**. SeismoVerse shows the serial number, site and channels, and calls the Gecko
  again by itself when the line breaks.
- **As many as you like, all on the same port**: each Gecko only needs its own IP address.
- Every Gecko needs its own **station name**. Add source shows the name, warns when another instrument uses it
  already, and lets you type a new one.
- Two Geckos with the same station name are now reported in the **Sources** list and in the **Log**: until now their
  data were mixed in one station without a word.
- Geckos that call this PC by themselves (USR-W610 as TCP Client) work as before, side by side with these.

Also new since 2.7.3 (2.7.4 to 2.7.6 were not published):

- **Data from before the connection**: after you add an instrument, SeismoVerse fetches what it measured before
  that, up to one day back, the newest minutes first; from its SeedLink server, from the **memory card** of Güralp
  units with a web page, or from a GCF server that numbers its blocks. It goes on after a broken connection.
- **Sources panel**: the **Listen** button is now called **Start** (**Start / Stop / Remove**).
- **Help > What's new** shows what changed in each version, and **Help > Check for updates...** shows what is new in
  an update before you install it.
- **About** shows the owner of this copy, the email addresses and the copyright, when it has an owner.
- **Help > Open-source licences** shows the licences of the open-source parts.
- **Activation**: some copies ask for an activation file at the first start. It needs no internet.
"""),
    ("2.7.6", """\
**Data from before the connection.** After you add an instrument, SeismoVerse now fetches what it measured
before that, up to one day back, and open viewers fill up by themselves:

- The **newest minutes come first**, then hour by hour. Over a slow line the time just before the connection used
  to come last, after many hours of older data, or not at all.
- Güralp units with a web page (Minimus, Fortimus, Certimus): what their SeedLink server no longer holds comes from
  their **memory card**.
- **GCF** sources get their earlier data too: from the memory card, or from a server that numbers its blocks.
- A broken connection no longer ends the fetch: it goes on where it stopped. Gaps of a later outage are filled as well.
- Servers that refuse a start time, and sources without a station list, are fetched from too.
- The **Log** panel says where the earlier data begin, or why there are none.
- A filtered view of a whole day no longer keeps an hour that was still filling up when it was first drawn.

Also new since 2.7.3 (2.7.4 and 2.7.5 were not published):

- **Sources panel**: the **Listen** button is now called **Start** (**Start / Stop / Remove**).
- **Help > What's new** shows what changed in each version, and **Help > Check for updates...** shows what is new in
  an update before you install it.
- **About** shows the owner of this copy, the email addresses and the copyright, when it has an owner.
- **Help > Open-source licences** shows the licences of the open-source parts.
- **Activation**: some copies ask for an activation file at the first start. It needs no internet.
"""),
    ("2.7.5", """\
Everything since 2.7.3 (2.7.4 was not published on its own):

- **Sources panel**: the **Listen** button is now called **Start** (**Start / Stop / Remove**), and so is the
  item in the right-click menu. **Start** receives again on a stopped source or port.
- **Help > What's new** shows what changed in this version, and in the earlier ones below it.
- **Help > Check for updates...** shows what is new in an update before you install it. When you already have
  the newest version, its **What's new** button shows what changed in it.
- **About** shows the owner of this copy of SeismoVerse, the email addresses and the copyright, when it has an owner.
- **Help > Open-source licences** shows the licences of Qt and the other open-source parts of SeismoVerse.
- **Activation**: some copies of SeismoVerse ask for an activation file at the first start. The window shows the
  code of your PC to send, and opens the file you get back. It needs no internet. **Help > Activation...** shows
  until when the PC is activated.
- Updates: every copy keeps getting its own installer from the same release; **Help > Check for updates...**
  works as before.
"""),
    ("2.7.4", """\
- **Sources panel**: the **Listen** button is now called **Start** (**Start / Stop / Remove**), and so is the
  item in the right-click menu. **Start** receives again on a stopped source or port.
- **Help > What's new** shows what changed in this version, and in the earlier ones below it.
- **Help > Check for updates...** shows what is new in an update before you install it. When you already have
  the newest version, its **What's new** button shows what changed in it.
"""),
    ("2.7.3", """\
Everything since 2.3.0:

- **Share data between SeismoVerse PCs** - a Data server that sends live data over the network: GCF over UDP,
  and SeedLink over TCP ("Send to a computer"). Another PC receives with Add source or the Data server.
- **Two-way links** between two SeismoVerse PCs; removing a link cleans up the channels and the connection on
  both sides.
- **Recording sample rate**: choose Original or a Custom rate (a warning shows in red if the custom rate is
  above the instrument's own rate).
- **Sources panel**: a green "Listening" light only while data arrive (red otherwise), with Listen / Stop for
  each port and for the Gecko receiver.
- **Remove a client** that another PC added, from the list or the toolbar.
- **Send at the same time** - GCF to one computer and SeedLink to another.
- **Every window, menu and dialog fits every screen resolution** (long content scrolls; the buttons stay in
  view).
- Station names/descriptions now appear over both GCF and SeedLink connections.
- Several reliability and security fixes.
"""),
    ("2.3.0", """\
- SeismoVerse now looks for updates once a day **while it keeps running** too, so a computer that is never
  restarted still gets new versions.
- **Later** in the update window offers the update again the next day.
- The About window shows the program's name and version only.
"""),
    ("2.2.0", """\
- SeismoVerse can now update itself: **Help > Check for updates...**, and a check once a day
  (Settings > Program).
- Every update is checked before it is installed: it must carry the publisher's signature and match its
  checksum.
- **Data server**: send all data to a computer you add by hand (GCF over UDP tab, *Send to a computer*).
- Windows always open inside the screen; the Data server window's tabs scroll on small screens.
- New computers keep their files in *SeismoVerse* folders (Documents\\SeismoVerse, AppData\\SeismoVerse).
- The site name is shown on top of each channel's label box in the viewers.
"""),
)

# no installer named: the release lists every edition's installer (2.7.5), and the one to run is the
# one installed before
UPDATE_HINT = ("**To update:** Help > Check for updates... > Download and install (or download and run the "
               "installer below with the same name as the one you installed before). Your instruments, "
               "settings and recordings are kept.")


def _key(version):
    return tuple(int(x) for x in version.split("."))


def notes(version=VERSION):
    """What's new in this version (Markdown), or None when it has no entry."""
    for v, text in ENTRIES:
        if v == version:
            return text.strip()
    return None


def release_notes(version=VERSION):
    """The notes of the GitHub release of this version (what an older SeismoVerse shows when it
    offers the update), or None when the version has no entry."""
    text = notes(version)
    if text is None:
        return None
    return f"## What's new in {APP_NAME} {version}\n\n{text}\n\n{UPDATE_HINT}\n"


def page(version=VERSION):
    """Help > What's new: this version first, then the earlier ones (newer ones are left out: a
    test build of an older version does not show what it does not have)."""
    text = notes(version) or "No notes were written for this version."
    parts = [f"## What's new in {APP_NAME} {version}", text]
    earlier = [(v, t) for v, t in ENTRIES if _key(v) < _key(version)]
    if earlier:
        parts.append("---")
        parts.append("## Earlier versions")
        for v, t in earlier:
            parts.append(f"### {APP_NAME} {v}")
            parts.append(t.strip())
    return "\n\n".join(parts) + "\n"
