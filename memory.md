# SeismoVerse — memory.md (handover)

SeismoVerse is a Windows application for viewing, recording and sharing live seismic data. It speaks open
standards and published instrument formats: SeedLink 3, Güralp GCF / Scream UDP, Kelunji Gecko telemetry,
miniSEED 2 and FDSN StationXML. (It was named SeisZone up to version 1.9.0.)

This repository holds the **released source and the user manual**. Detailed day-to-day development notes and any
site-specific configuration are kept outside this public repository.

## Standing rules

* Recording is user-controlled (start/stop by the user); the program never deletes data; low disk space only warns.
* The program runs as a normal user (no administrator). Only the installer needs admin rights (Program Files and
  one Windows Firewall rule). Build installers; the user installs them.
* Connecting to an instrument should need only its **IP address and port**.
* **Every window, menu and dialog must fit every screen resolution.** Long content scrolls
  (`ui/screen_fit.scroll_body`), long text wraps, and every shown window is moved/shrunk into the screen
  (`screen_fit.install`). `tests/test_screen_fit.py` checks every window at 800 × 560 points with its buttons in
  view — add each new window there.
* Version numbers only ever go up (an installed copy accepts only a higher version as an update).
* **Every version gets a What's new entry** in `src/seiszone/whats_new.py` before it is published: Help > What's new
  shows it, and `installer/publish.py` makes it the release's notes, which the update window of every older copy
  shows when it offers the update. `publish.py` refuses a version without one.
* The release signing key stays in `%USERPROFILE%\.seismoverse-release\signing.key` — never commit, upload or
  print it; keep an offline copy (without it no update can be published that SeismoVerse will accept).

* **The copyright is not registered.** The program, installer and manual say "Copyright © 2026 <owner>. All rights
  reserved." and name the Copyright Act; no text may say or suggest that it is registered until it is.

## Current status — version 2.7.3 (published), 2.7.8 (built, not published)

* **2026-12-24 — 2.7.8: recording folders and the channel column.** Recordings go into Year / Month / Day / Project /
  Hour (UTC; the user's choice: project = site name of the instrument), for both file layouts. Older recordings stay
  in `NET.STA\YYYY-MM-DD` and are read together with the new ones. In a viewer the channel column is made wider or
  narrower by dragging its right edge. Not published. **Not yet tried with a real instrument.**
* **2026-12-23 — 2.7.7: Geckos in Add source.** A Kelunji Gecko is added with its IP address and port 58772 (its
  USR-W610 as TCP Server), any number of them on the same port; station names that are used twice are reported.
  Geckos that call this PC work as before. Not published. **Not yet tried with a real Gecko**: test
  one first (does it answer when it is called?), before other USR-W610 are changed to TCP Server.
* **2026-12-23 — 2.7.6: data from before the connection.** After connecting an instrument its last day is fetched,
  the newest minutes first: from its SeedLink server, and for Güralp units (SeedLink or GCF) also from the memory
  card over the unit's web page (port 80). Not published. **Not yet tried with a real instrument.**
  First thing to look at there: the Log panel, which says where the earlier data come from or why there are none.
* **2026-12-23 — 2.7.5 (went into 2.7.6), not published.** New: the Arnab edition (own installer, owner, emails
  and copyright in About, activation file per PC), Start instead of Listen, Help > What's new, Help > Open-source
  licences. User manuals for both editions: `docs/manual/`. The user tested activation on a second PC.
  Waiting: the public key of the second Keygen server, then publish when the user asks. 2.7.5 to 2.7.8 were
  merged from `feature/arnab-edition` into `main` on 2026-12-24 (both editions are built from `main`).

* **2026-12-16 — 2.7.3 PUBLISHED; available on any computer.**
  * Source + manuals: this repository's `main` is at 2.7.3 (tag **v2.7.3**) — the full app source, the user manual
    (`docs/manual/SeismoVerse_User_Manual.docx` + `.pdf`) and `docs/user_guide.md`. On another PC:
    `git pull origin main`, or `git fetch --tags && git checkout v2.7.3`.
  * Ready-to-run installer: release **v2.7.3** of **rohitbhutta/seismoverse-releases** (now "latest"):
    `SeismoVerseSetup.exe` 69.0 MB, SHA-256 `e99f9126c18af919c47a91671d666fa3557b5c4c36f6bff74d9532583273b2fe`,
    signed. Install it directly
    (`https://github.com/rohitbhutta/seismoverse-releases/releases/latest/download/SeismoVerseSetup.exe`), or on a
    PC already running an older version use **Help > Check for updates** (it verifies the signature and SHA-256,
    then updates in place; instruments, settings and recordings are kept).
  * 2.7.3 adds: two-PC links both ways, SeedLink "Send to a computer", a custom recording sample rate, the Sources
    Listening/Stop lights, removing a client another PC added, every window fitting every screen, and station
    descriptions over both GCF and SeedLink. 454 tests pass.

## Build and publish

* **Build:** `python installer/build.py` → `build/dist/SeismoVerseSetup.exe` and, since 2.7.5, every other
  edition's installer (`seiszone/edition.py`; the Arnab edition: `SeismoVerseSetup-Arnab.exe`, which shows its
  owner, two email addresses and the copyright in About), about 5 minutes; `--edition <key>` builds one (PySide6/Qt 6.12, pinned — the last
  Qt that runs on Windows 10; `build.py` refuses another Qt).
* **Activation** (2.7.5, `seiszone/licence.py`): an edition with `activation=True` needs a Keygen machine file per
  PC. A new Keygen server = its public key added to `PUBLIC_KEYS`, then a new build. Never remove a key: the files
  made with it would stop working.
* **Publish an update:** raise the version in `src/seiszone/__init__.py`, `installer/version_info.txt` and
  `installer/SeisZone.iss`, write its entry in `src/seiszone/whats_new.py`, build, then
  `python installer/publish.py` (`--dry-run` first: it prints the What's new it will publish). The
  release goes to the public, installers-only repo `rohitbhutta/seismoverse-releases`, signed; the daily update
  check and **Help > Check for updates** pick it up. One release carries every edition's installer and each
  copy takes its own; `publish.py` refuses unless every edition is built for this version. The newest
  installer of an edition is always at
  `https://github.com/rohitbhutta/seismoverse-releases/releases/latest/download/<installer name>`.

## Where things are

* Rules and commands for Claude: `CLAUDE.md`. Tools to use: `docs/toolkit.md`.
* Overview of the parts and the data flow: `docs/architecture.md`; module contracts: `plan.md`.
* Work history: `docs/history.md`.
* User manuals (one for each edition) and guide: `docs/manual/`, `docs/user_guide.md`; how the manuals are built:
  `tools/manual/README.md`.
