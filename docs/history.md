# SeisZone - work history

One dated entry per piece of work, newest first, so nothing is lost if a session or the
assistant breaks. memory.md holds the current state and the rules; this file holds what was done,
what was found and what is waiting. Reports with the details are in docs/reports/.

## 2026-12-24 - 2.7.5 to 2.7.8 merged into main

* At the user's request ("merge feature/arnab-edition into main"): merge commit, no conflicts (main had nothing of its
  own since 2.7.4). Before it every test: 679 passed, 1 skipped (needs a real screen). The installers in `build/dist`
  were built from the same source. Not published: the latest release is still 2.7.3.

## 2026-12-24 - 2.7.8: recording folders by date, project and hour; channel column moved with the mouse (committed 2026-12-24)

* The user: recordings must lie in Year - Month - Day - Project - Hour folders, for one file per channel and one file
  per station; and the channel column of a viewer must move left and right with the mouse, "not too much big". Asked:
  the project is the site name of the instrument (not the recording's name, not the station code); the mouse drags the
  column's right edge.
* `core/recorder.py`: `record_path`, `project_folder`, `recording_files`; days and hours in UTC like the file names.
  The files of a station and hour stay together when its site name comes late or changes. A custom sample rate has
  the same folders below `<rate> sps`. Old recordings are not moved: a period begun in the old folders goes on
  there, and `core/export.py` and `core/history.py` read both. The SeedLink server's disk buffer keeps its folders.
  Measured with 34,560 files of 40 stations: the files of a day found in 0.2 s (viewer) and 0.3 s (export).
* `ui/record_dialog.py`: the folders with the path of now of a real channel as the example.
* `ui/waveform_view.py`: the edge of the label column is dragged (40 to 240 pixels, at most a third of the window),
  double-click = standard width, saved for each viewer. About 10 ms for each step of the mouse.
* Tests: tests/test_recording_folders.py, three in tests/test_ui_viewer.py. Tests of the old folder names changed.
  679 tests pass. Manuals and installers of both editions built, release dry run passes. The built programs recorded
  6 hours of a pretend instrument in both file layouts: every sample there, right and once, also in an hour that an
  older version had begun.
* Limits: not tried with a real instrument.

## 2026-12-23 - 2.7.7: Geckos in Add source, any number on one port (committed 2026-12-23)

* The user: only one of several Geckos on port 58772 seemed to connect; then: connect all of them with Add source,
  by IP address and port, without a limit. Found with pretend Geckos: the shared port is no problem (100 at once),
  but recorders with one station name silently became ONE station. Not seen on the user's PC itself: its log of
  10 to 23 December has no Gecko connection at all.
* New: `core/gecko.py` GeckoLink (this PC calls; the W610 is a TCP Server), the same conversation as for Geckos
  that call in; `core/probe.py` recognises a Gecko (58772: only that) without acknowledging anything, so the
  recorder sends those records again to the source. Add source shows its station name, warns when it is used, puts
  a new one into the naming table; the same recorder at a new address keeps its source; "Add anyway as Gecko".
  Sources list and log report two connected Geckos with one name, whichever way they are connected.
* The intro of Add source names the Gecko's port again (2.0.0 had removed the note that a Gecko is NOT added there).
* Tests: tests/fake_gecko.py (a recorder that waits to be called), test_gecko_out.py, test_gecko_ui.py. Measured: 100
  pretend Geckos on one port, 300 of 300 channels complete, 24 % of one processor core; 30 whose lines were all cut
  once: 90 of 90 complete.
* Found by the full test run (one of 648 failed, about once in six runs on a busy PC) and fixed: a fault of the
  backfill of 2.7.6. A fetch that began late ends where it meets the live data; a server that sends every new packet
  to the fetch first and to the live connection a moment later never let it meet them, so it ran on beside the live
  data and the older hours were not asked for. Now it also ends when the live connection has a record the fetch
  took. Test: `test_a_fetch_that_begins_long_after_the_live_data_ends_too[0.1]` (failed every time before).
* 2.7.6 may be installed already, so the number went up to 2.7.7.
* 649 tests pass. Installers of both editions built, release dry run passes. The built program (main edition) called
  five pretend Geckos on one port, two of them cut in between: all 15 channels without a gap; Detect found a sixth.
* Limits: tested only with pretend Geckos. Whether a real one answers a call like it answers after its own is open.

## 2026-12-23 - 2.7.6: data from before the connection (backfill) (committed 2026-12-23)

* The user: after connecting any instrument, the viewer shows only what comes from that moment on;
  the earlier data must come too. Reproduced with pretend instruments (tests/fake_unit.py). Causes:
  1. SeedLink: the last day was asked for in one piece, oldest first. Over a slow line (5 records/s)
     5 % of the last five minutes were there after 25 s; now 100 %.
  2. Guralp units hold only minutes to hours in their SeedLink buffer (a setting of the unit); nothing
     else was asked. Now the unit's memory card is read over its web page (core/card_fill.py).
  3. GCF sources were never asked for anything older. Now the memory card too, and a server of
     protocol 4.0 for its older blocks by number.
  4. A server that refuses TIME, a source without a station list, a lost connection in the middle
     and a first record of a slow channel each ended or skipped the fetch.
  5. A viewer with a filter kept an hour it had read while that hour was still filling.
* The program log of this PC shows it on a real unit (2.7.5, SeedLink over a VPN whose line goes dead every
  2 to 3 minutes, also without a fetch): each new connection began again with yesterday, a dead line was
  taken for "the missed data is fetched" after two hours of data, and the 21 hours up to the connection were
  never asked for. tests/fake_unit.py BadLine is that line. Measured with it: 2.7.5 stays at 5 % of the day and
  1 % of the last hour; now the last 15 minutes come first and the last hour is complete a little later.
  With a copy of that PC's viewer history, 2.7.6 asks for exactly the missing 21 hours at its first start.
* A second review found more, each with a test in tests/test_backfill_corners.py: servers that hold older data
  behind newer ones, a sample rate changed within the last day, a filled hole that hid the hour after it, a
  crash that lost the data shown but not the note that they are held (both are now saved every 30 minutes, in
  view_history.npz), a record with a time in the future, one channel that stopped, many small holes, a channel
  added later, blocks by number after a broken connection.
* A check of those fixes found six weak spots in them, also fixed with tests: a new channel whose first record
  comes late, a line that fails while a server is read through, a sample rate changed and changed back, the
  newest data first after an outage in that moment, one damaged GCF block that ended the fetch, and old data
  of another sample rate that cost live samples in the GCF server (that one is older than 2.7.6). An ordinary
  server is no longer read twice, and view_history.npz is written with less memory and disk use.
* New: core/coverage.py (which time of a channel is held; saved, so a restart knows its holes),
  core/card_fill.py. Contract: plan.md 5.2, 5.3, 5.5, 5.5a, 5.8. A Gecko needs nothing: it sends what
  it could not send by itself.
* The Sources list says "Listening - fetching ... to go" meanwhile.
* 2.7.5 was already installed on other PCs, so the number went up to 2.7.6.
* Limits: nothing can come that the instrument does not hold. Tested only with pretend
  instruments on this PC, not yet with a real one.

## 2026-12-23 - 2.7.5: owner's email corrected, second email (committed 2026-12-23)

* The user: the owner's address was wrong and is now the right one, and a second address goes with it.
  `Edition.email` became `Edition.emails`: About shows one line for each, the activation window and
  the manual name both. Manuals and installers rebuilt.
* tests/test_probe.py: the pretend instrument gave up after 20 busy port numbers (Windows keeps
  blocks of them); it now tries 500.

## 2026-12-23 - 2.7.5: copyright in About; manuals for both editions (committed 2026-12-23)

* The user: the manual, every document up to date, and the copyright in About so that every user
  sees it; it is not registered yet. An edition with an owner now shows "Copyright (c) 2026
  <owner>. All rights reserved." (with the sign), the Indian Copyright Act, 1957, and what is not
  allowed. The same line is in the properties of SeismoVerse.exe and of the installer. No text
  says "registered". The main edition keeps its About without names.
* Found: with a copyright notice of our own, Qt's licence (LGPL version 3, 4c) asks for Qt's notice
  beside it and for its licence texts in every copy; no version had them so far. New:
  `build.write_licences()` and Help > Open-source licences, in both editions. Contract: plan.md 5.19.
* Found: PyInstaller packed Qt Virtual Keyboard, which is only under the GPL and never used here. The build now
  leaves it out, and stops when another GPL-only part of Qt is packed.
* The manual was still for 2.7.3. Now one manual per edition, from the same text and new pictures:
  32 pages (Arnab: installer name, activation, owner, copyright) and 30 pages (main).
* Corrected: README said this source repository is private; it is public.
* Waiting: registering the copyright (the owner), and whether this repository should be private.

## 2026-12-23 - 2.7.5: activation file per PC in the Arnab edition (committed 2026-12-23)

* The user: each PC shows a code, gets a file back, and the file opens the whole program. Made with
  the licensing server Keygen (its own machine files), not with a format of our own. New
  `seiszone/licence.py`, `ui/licence_dialog.py`, Help > Activation..., `Edition.activation` (arnab
  only). Contract: plan.md 5.18. 42 new tests, one with a genuine Keygen file; also tried by hand
  with a file a practice Keygen made for the build PC's own code.
* Found by comparing with Get-NetAdapter: a table row of the wrong size gave no network part and no
  error. Now a test.
* Waiting: the test on a second PC; the public key of the second Keygen server; publishing.

## 2026-12-23 - 2.7.5: About shows the owner's email in the Arnab edition (committed 2026-12-23)

* The user: the owner's email address below the Owner line. `edition.Edition` has a new field
  `email` ("" = no line); AboutDialog shows "Email: <address>" below "Owner: <name>", and the
  text can be selected and copied. The main About still has no names and no email. 2.7.5 is not
  published yet, so its number stays and its What's new mentions it. Both installers rebuilt.

## 2026-12-22 - project set up with project-bootstrap (committed 2026-12-23)

* The user asked for the missing project files. New: `CLAUDE.md` (rules and commands),
  `docs/architecture.md` (overview, data flow, threads, ports), `docs/toolkit.md` (which Claude
  tools to use when), `.claude/settings.json` (only the test commands and `--version` run without
  asking), `archive/` (for removed files). `.gitignore` got lines for keys, `.env` files and the
  setup record; `memory.md` points to the new files. No program code was changed.
* Left out: `data/` (test data are in tests/data) and project skills (build and publish are two
  scripts).
* Found: the `.venv` of the build PC uses a Python 3.14 in a temporary Windows folder. If Windows
  cleans that folder, tests and builds stop until `.venv` is made again (CLAUDE.md, Set up).

## 2026-12-17 - 2.7.5: editions - the Arnab edition (branch feature/arnab-edition, committed 2026-12-23)

* The user: a second edition of SeismoVerse whose About names its owner, "Owner: Arnab Kole"
  (the name only), and that gets every update of the main program. The main About keeps no
  names.
* New `seiszone/edition.py` (main; arnab: owner "Arnab Kole", installer
  `SeismoVerseSetup-Arnab.exe`). `installer/build.py` builds every edition: it writes the edition
  into `seiszone/_build_edition.py` (git-ignored, removed after the build) and checks each built
  program's `--version` line (`SeismoVerse 2.7.5 (edition arnab)`). `core/updater.py` takes the
  edition's installer from the release; a non-main signature names the edition (the main
  signature text is unchanged, so 2.7.3 copies keep updating). `installer/publish.py` signs and
  uploads every edition into one release and refuses if one is missing. 2.7.4 was never
  published, so 2.7.5's What's new carries its changes.
* Waiting: the user's test of `SeismoVerseSetup-Arnab.exe`, their OK to commit/merge/push, and
  publishing (needs the signing key, which is not on this PC).

## 2026-12-16 - 2.7.4: Start instead of Listen; Help > What's new (NOT pushed)

* The user (screenshot of the Sources panel): "change the word from listen to start". The Sources
  panel's Listen button and right-click item are now **Start** (Start / Stop / Remove), with the
  tooltips, the hints in the main and Data server windows, README, user guide and manual source.
  "Listening" (the state) and "Listen on" (the bind address) are unchanged.
* The user: a Help item with the changelog of the last version, and What's new shown when an
  update is offered. New `seiszone/whats_new.py` (one entry per version, newest first; 2.2.0,
  2.3.0 and 2.7.3 from their published release notes). **Help > What's new** (WhatsNewDialog)
  shows this version, then the earlier ones. Check for updates with nothing newer says so with a
  **What's new** button. `installer/publish.py` now takes the release notes from whats_new.py
  (the update window of every older copy shows them under What's new) and refuses a version
  without an entry; `--notes` / `--notes-file` still work. Tests: tests/test_whats_new.py, the
  update and Help menu tests, the screen-fit test.

## 2026-12-07 - 2.7.3: names per station, not per channel (security review)

* The review of 2.7.2: one channel over a link was enough to name a whole station, so a sender
  could name a station of this PC's own instrument by sending one made-up channel of it. Now
  hub.may_name: a link names a station only when a channel of it comes over that link and none
  from this PC's own sources (GCF and SeedLink). Test extended.

## 2026-12-07 - 2.7.2: a sending PC names only its own stations (security review)

* Automated security review of 2.7.1: a sender's station list could name stations whose data come
  from elsewhere (only those without a name). Now the names are used only for stations whose
  data come over that same link (SeedLink: PushedLink keeps the offered names and applies them
  when the station's data arrive; GCF: the same rule for status-block names, which 2.5.0 took
  for any station listed). Test test_a_sender_names_only_the_stations_it_sends.

## 2026-12-07 morning - 2.7.1: on two real PCs, the count and the descriptions (NOT pushed)

* The user installed 2.7.0 on both PCs: SeedLink "Send to a computer" works (PC 2 receives, green
  Listening), but (1) PC 2 said "0 of 0 sources receiving" while data arrived; (2) PC 2's channel
  table had no descriptions after the SeedLink connection (Add source shows them) - "check that
  every kind of connection brings them: GCF and SeedLink, Data server or Add source".
* Checked each path with real engines: GCF push / ask (status blocks) - names arrive; Add source
  SeedLink / GCF - names from the probe; SeedLink push - no names (the link never asked).
* Fixed: PushedLink asks "INFO STATIONS" on its own connection at the start, for a station its
  last answer did not list (at most every 3 s, a burst asks once more shortly after) and every 10
  min; the names fill only stations without one (seedlink_push.station_names reads the XML
  attributes without an XML parser, cleaned, at most 80 characters). The counts above the
  Sources list and in the status bar include the Gecko links and the computers that send here
  (GCF senders, SeedLink senders), tooltip per group. Channels table "Source": "192.168.1.102
  (SeedLink over TCP)" / "(GCF over UDP)" instead of the raw ids.
* Tests: test_station_names_come_over_gcf_and_seedlink (real engines), station_names safety, the
  counts in the panel and the status bar.

## 2026-12-07 - 2.7.0: the user's seven points on 2.6.0 (NOT pushed)

* The user sent 6 screenshots of 2.6.0 on two PCs (same network and VPN) with 7 points: recording
  sample rate only "Original" / "Custom" with a red flag above the instrument's rate; remove the
  Receive tab; SeedLink tab has no way to add a computer; removing a computer on PC 1 left its
  channels and row on PC 2 (same network; over VPN it went); Add source did not fit the screen so
  Add was not reachable (33 stations found) - plus a hard rule: every window must fit every
  screen resolution; Sources: only green "Listening" while data arrive, else red, with Listen /
  Stop per port (Gecko too); no way to remove a computer that sends here (toolbar Remove did
  nothing); GCF to one PC and SeedLink to another at the same time.
* Built 2.7.0 (details in docs/reports/2026-12-07-2.7.0-links-both-ways.md): core/resample.py +
  recorder custom rate; core/seedlink_push.py (PushSender / PushedLink, SVPUSH / SVOK / SVWAIT /
  SVNO, in-band SVBYE); peer_find SVBYE + about(ip); GCF server says bye on removal, takes itself
  out on a receiver's bye; GCF receiver drop_sender / blocked; engine remove_peer, set_listening,
  _on_bye, _on_push, _sync_pushes; hub.forget_source + stats "span"; Data server window 2 tabs
  (SeedLink: Send to a computer, Find, list of computers sent to; GCF refuses port 18000 and says
  so for an old entry like the user's 10.8.0.22:18000); Sources panel rewritten states + buttons;
  main window SeedLink question + status "Receive SeedLink"; screen_fit.scroll_body / install
  (every shown window kept on the screen), Add source body scrolls, External tools text wraps,
  status bar labels shrink.
* Found while testing: the receiver read the SVPUSH line up to its CR and took the LF left as the
  answer to HELLO ("not a SeedLink server (answer '')") - SVPUSH lines end in LF only, and a CR LF
  one has its LF read. A test that left the screen filter installed shrank later test windows -
  screen_fit.uninstall for tests.
* An independent code review (subagent) found, and 2.7.0 fixes: custom-rate recordings lost one
  sample at each restart (off-by-one) and where two runs of a channel met (Resampler.finish now
  ends at the next input sample's time); two custom-rate recordings into one folder wrote every
  sample twice (written sample intervals per folder / channel / rate, also covering the previous
  run's last 5 minutes); two SeismoVerse PCs behind one address took turns on one SeedLink link
  (each PC now has an install id - State "install_id" - in SVPUSH / SVBYE; links, sources
  "slin:ip#id", resume positions and Remove are per PC); PushSender.stop waited out a hanging
  connect/answer (cancelled at once when not sending; stops run together); decoded samples of
  resampled records stayed on the hub ring (hub clears them after the listeners); SeedLink pushed
  back what came from the same PC (skipped now); small: set_listening read the receiver twice,
  screen_fit's second pass resized a maximized window.
* Checks: full suite 450 passed, 1 skipped; new tests: test_links_both_ways (14, real
  engines), test_resample, test_screen_fit, recorder custom rate + restart + runs meeting + two
  recordings, dialog / panel / Data server tests. Not tested here: two real PCs (the user's
  test), a VPN.
* Automated security review of the commit (4 findings): SeedLink Receive took every sender once
  on -> now approval per sender (config seedlink_in.allowed, the question's Yes adds exactly that
  "ip#id"; at most 4 senders per address; pushed data never replace a channel of this PC's own
  sources); a removed address reached again with another id -> asked, not taken; SVBYE datagrams
  (forgeable) no longer change the SeedLink list or end a connected SeedLink link (only the TCP
  connection: in-band SVBYE / "SVNO removed"); GCF keeps its goodbye (GCF over UDP has no
  authentication at all; limited, logged, reversible); the resampler refuses input above 5000 sps
  or a filter above 400 001 taps (written as it came) and bounds its weight cache to 64 MB.
* Installer build/dist/SeismoVerseSetup.exe 2.7.0 (69.0 MB, 2026-12-07 03:46, SHA-256 df2cbd2a...d53e;
  451 passed, 1 skipped).
  Manual (docx + pdf, 32 pages) rebuilt with new screenshots 05b_record_custom, 08_data_server_seedlink_send,
  11_sources (08_data_server_receive.png kept, no longer used). Committed locally, not pushed.

## 2026-12-06 evening - 2.6.0: two-PC link fixed + recording sample rates (NOT pushed)

* The user tried 2.5.0 on two PCs: blocks sent, nothing received on the second PC, "not showing
  the IP addresses" (screenshot of PC 2). Also asked: sample-rate selection when recording, as the
  earlier viewer has it ("check with REA") - declined to decompile (rule, licence); its installed
  user guide was read instead (scratchpad scream_doc/manual.txt, chapter 11).
* Found (read-only: this PC's log, config, ipconfig): this PC is now 192.168.1.102 (Wi-Fi) + VPN
  10.8.0.137; its only Send entry was 192.168.1.1:1567 = its router (default gateway). PC 2's log:
  GCF server off, GCF receiver off (port closed). This PC's log: "GCF server housekeeping failed"
  every second since the morning (struct.error in gcf.encode_block - a channel beyond 32 bits;
  the piece was never dropped, no status blocks, 5 MB logs every ~2 h). And, while testing: on
  Windows a datagram to a closed port makes the proactor loop stop reading that UDP socket for
  good (WSAECONNRESET; reproduced 0 of 3 received) - server / receiver / GCF link went deaf.
* 2.6.0: core/netinfo.py (adapters + masks + routers via iphlpapi, LAN address first,
  address_problem, udp_socket with SIO_UDP_CONNRESET/NETRESET off - used by the GCF server,
  receiver, find port and GcfLink); core/peer_find.py (UDP 15670 always on, config "find":
  SVFIND -> SVHERE {name, version, send, receive, ports, stations}; SVINVITE -> engine.invites ->
  main window question "... wants to send all its data to this PC. Receive it?", Yes switches it
  on, No kept 30 min); GcfServer checks each hand-added computer every 15 s on its find port
  (Clients: receives / its Receive is OFF / no SeismoVerse answers / this is the ROUTER) and asks
  it to switch Receive on; GcfReceiver says "its Send is OFF" and asks it on; blocks that do not
  fit GCF skipped (noted once), tick per channel, exceptions logged once a minute; Data server
  window: Find SeismoVerse PCs + Send to this PC / Ask this PC (both tabs), router / own /
  network addresses refused. Tests: SEISZONE_FIND=off in conftest.
* Recording sample rates (recorder.normal_rates / rate_wanted / rates_text, session "rates"):
  All / High from N sps (default 20) / Low below N / Only these rates; kept for all-channel
  recordings (also new channels, across restarts); ticks the channels for chosen-channel
  recordings; the channel list shows each rate; nothing resampled. Not done: per-group file
  length (export and history assume <= 1 h files).
* Docs: user guide (recording step 4, two PCs, troubleshooting), manual (31 pages), report
  docs/reports/2026-12-06-two-pcs-fix-and-record-rates.md. Version 2.6.0.
* Tests: tests/test_two_pcs.py (8), recorder + record dialog + Data server / question UI tests.
  Full run: 420 passed, 1 skipped. Frozen exe checked headless (Send + Receive shared + find
  port). Committed on release/data-server-2.4.0 (4e00864); not pushed.
* Security review of 4e00864 (automated): the "Receive it?" question showed the other PC's name
  as Qt rich text (AutoText) and defaulted to Yes - a computer on the network could change what
  it says. Fixed: peer_find.clean_name on every name / version / station from the network
  (letters, digits, space . - _, 64 chars), QMessageBox PlainText, default button No; tests
  added (150 affected tests pass). Rebuilt 19:40: SeismoVerseSetup.exe 69.0 MB, SHA-256
  a15d22f066956b7c633ec2782e13598473a1b2f9360952266e06b806e760229b.
* Not tried between the two real PCs yet (the user installs 2.6.0 on both).

## 2026-12-01 late night - 2.5.0: two SeismoVerse PCs through the Data server (NOT pushed)

* The user corrected the aim: not SeismoVerse <-> the earlier viewer, but **two SeismoVerse PCs**
  connected the way the earlier viewer's Network Control does (My Server on one PC, My Client on
  the other), through SeismoVerse's own Data server. "Apply this ... fix everything."
* Found: 2.4.0 could only send. Nothing in SeismoVerse received data pushed to it ("Send to a
  computer" sent to a port nobody listened on), and pulling by Add source IP:1567 only worked by
  switching to the other PC's SeedLink server (one station per source over GCF).
* New core/gcf_receiver.py GcfReceiver: config gcf_client {enabled, bind, port 1567, servers};
  receives pushed data and asks the computers in "servers" (GCFPING + GCFSEND:B, again every 20 s,
  GCFSTOP x2 on removal / off); shares the GCF server's socket on the same port (attach: the
  server forwards every non-request datagram), else its own (a request then gets GCFNOSV); exact
  SEED names from the datagram name (gcf_server.source_name now
  "<system>-<stream>/<NET.STA.LOC.CHA>/SeismoVerse"), site names from the status blocks; each
  block used once (push + pull); channels this PC gets from its own sources are not taken
  (no doubles, no ping-pong between two PCs); states asking / answered / receiving / refused /
  no answer / no data. Hub source id "net:<ip>".
* GcfServer: requests only from datagrams <= 64 bytes; other datagrams go to the receiver, or a
  Control note "... sends data to this PC, but this PC does not receive".
* Engine: _open_receiver / _close_receiver (closed before the server changes; a closed socket is
  freed with one loop turn before the port is opened again), status "gcf_client", retries, log
  line. UI: Data server tabs Send / Receive / SeedLink; Receive tab (switch, port, Ask a computer
  for its data with Add / Edit / Remove, Computers table, Control, "switch it on?" question);
  Sources row "Receive :1567" with a child per computer; status bar "Receive :1567 - N computers".
* Docs: user guide "Two SeismoVerse PCs", manual section + Receive screenshot (30 pages; headings
  no longer left alone at a page bottom: make_pdf keep_headings), report
  docs/reports/2026-12-01-two-seismoverse-pcs.md. Version 2.5.0.
* Tests: tests/test_gcf_receiver.py (9, two engines on loopback included); UI test for the Receive
  tab. Full run: 409 passed, 1 skipped (408 in the full run + the port test added after it). Built 23:30: build/dist/SeismoVerseSetup.exe 68.9 MB,
  SHA-256 e7cf19de24068f25aead4800663bd104047bd52a8b7f498f544be2472c69142e. Committed on local branch release/data-server-2.4.0; not pushed.
* Not yet tried between two real PCs (the user's test). Phase 2 (TCP gap recovery) not started.

## 2026-12-01 night - 2.4.0: Data server phase 1, like the earlier viewer's My Server (NOT pushed)

* The user's OK: "Yes, start phase 1". Still: don't push.
* core/gcf.py: scream_packet / scream_trailer, ACKN / NOSV. Version 45 (default): the block as it
  is + 0x2D, 3-byte number, name length, name, 0x00, zeros to 65 bytes (not padded: the earlier
  viewer's own logs show instrument blocks of 824 bytes, `$0338`); version 40 (DM24 manual
  8.2.2.2): block in 1024 bytes + 40, byte order 1, 2-byte number, name length, 48-byte name.
* core/gcf_server.py: one datagram counter for all streams (State "gcf_server_number", goes on
  after a restart); name "<system>-<stream>/<NET.STA>/SeismoVerse"; GCFACKN\0 to PING, SEND
  (also refreshes) and STOP; GCFSEND:L refused with GCFNOSV\0; GCFNOSV\0 to every client when
  the server stops (close(farewell)); socket opened with allow_broadcast (255.255.255.255 and
  x.x.x.255 work; before: WinError 10013); max_rate 0 = status blocks only (stations tracked even
  when their channels are not sent); Block Tx lines (tx, last 200); peers() "timeout";
  pull_clients() / adopt(): the engine keeps pulling computers when only the limit or version
  changes (_reopen_gcf_server). config gcf_server.protocol (45 / 40).
* Data server window: Packet format, Channels up to 0 = "status blocks only", Time-out column
  (seconds left / None), Edit..., Block Tx beside Control, a warning when computers are listed but
  the server is off, and Add while off asks to switch it on (the cause of "nothing arrives").
* Tests: test_gcf_server.py +5 (datagrams like the instruments, replies, numbers after a restart +
  status only, broadcast socket, engine keeps pulling computers); test_ui_shell.py data server
  tests extended. User guide, manual (29 pages, December 2026), version 2.4.0.
* Full run: 399 passed, 1 skipped (a first run found the GCFACKN sent a moment before the client
  was listed - now listed first - and an old engine test expecting the reply without the zero
  byte). Built 21:51: build/dist/SeismoVerseSetup.exe 68.9 MB, SHA-256
  3aba733401c8275953a38f6f1c400df12800be9d4ba5758d7ee395c71e3b76d3. Committed on local branch
  release/data-server-2.4.0 (from release/same-look-2.3.1, so it holds 2.3.1 too); not pushed.
* Not tested yet with the earlier viewer as receiver (needs the second PC or the earlier viewer
  started here). Phases 2-4 not started.

## 2026-12-01 - Data server vs the earlier viewer's "My Server": check and plan (nothing changed)

* Asked: some Data server features do not work; find where, explain how it works, compare every
  network feature of the earlier viewer, plan; use REA on it if needed. Don't push 2.3.1.
* Not decompiled (standing rule, licence; the maker publishes the protocol). Read: its Users
  Guide and help pages on this PC, the maker's DM24 / DCM manuals online, the code and logs, a
  loopback run of our GCF server, tests/data/fortimus_udp.bin.
* Found: the GCF server was never switched on (two computers added by hand got nothing); our
  datagrams are bare GCF blocks without the Scream trailer (instruments: 1024-byte block + 65-byte
  v45 trailer, 3-byte block number); GCFSEND not acknowledged, replies without the zero byte; no
  TCP gap recovery (0xFE oldest, 0xFF + number, 0xFC, 0xF9 - documented for v40); broadcast
  fails on Windows (WinError 10013); no multicast; SeismoVerse cannot receive pushed data.
* Plan (4 phases, waiting for the user's OK): docs/reports/2026-12-01-data-server-like-my-server-plan.md.

## 2026-11-26 23:55 - 2.3.1: the same look on every Windows 10 / 11 PC (built, NOT pushed)

* The user's OK: "Yes, make 2.3.1" (fixes A-E of the same-look report); don't push.
* A: theme.palette() sets every colour role (links and Accent = theme accent; Light, Midlight,
  Mid, Dark, Shadow, BrightText from the button colour). B: theme.pin_color_scheme() pins Qt's
  colour scheme to Light (TITLE_BAR_SCHEME), so the Windows-drawn title bar stays white also on
  a PC in dark mode, and Fusion's menu tick box no longer follows Windows. C: View > Reset window
  layout (MainWindow.reset_layout, SOURCES_WIDTH / LOG_HEIGHT). D: PySide6>=6.12,<6.13 and
  build.py check_qt(). E: MinVersion=10.0.17763 + WinVersionTooLowError message.
* Checked: real Windows light vs dark palettes (Qt colour scheme) -> 2.3.0 1262 px differ,
  2.3.1 0 px; vs 2.3.0 only the two links changed (dark blue -> teal). Real title bars on this
  Windows 10 (light mode): white unpinned and pinned, black when pinned to Dark. Reset on a copy
  of this PC's saved layout: Sources hidden/floating -> docked left, shown.
* Version 2.3.1 (__init__, version_info.txt, SeisZone.iss, README, make_manual.js); manual
  rebuilt (29 pages; Reset window layout, Windows versions, troubleshooting row; update screenshot
  shows the next version as example); user guide; report section 7. Release notes in the session
  scratchpad (release_notes_2.3.1.md).
* Tests: 394 passed, 1 skipped (5 new). Built 00:00: build/dist/SeismoVerseSetup.exe 68.9 MB,
  SHA-256 75e1a8da27e6b4bc7cc37cda062a0776713a22097140eea839657d7a0c3a3864, exe FileVersion
  2.3.1. Committed on local branch release/same-look-2.3.1 (not pushed).
* Waiting: the user installs 2.3.1 here and on the Windows 11 PC (title bar, View > Reset window
  layout once on this PC); then their OK to push and publish.

## 2026-11-26 (night) - same look on every Windows PC: check only (nothing changed, not pushed)

* The second computer (Windows 11 Pro) updated itself to 2.3.0 through Help > Check for
  updates - the update path works end to end.
* Asked: why it looks different from this PC (Windows 10 Pro), and make the UI the same on every
  Windows 7-11 PC; check and report first, change nothing, push nothing.
* Found: the difference is this PC's saved layout (Sources panel hidden and floating), not the
  Windows version. Fusion + own palette + stylesheet + Segoe UI/Consolas: the same on Windows
  10/11; two-fake-system-colours test: only link colours change (10 colour roles are left to
  Windows); main window fits from 1280x672 up. Title bar colour follows Windows dark mode.
  Qt 6.12 is the last Qt for Windows 10 and requirements allow newer -> pin 6.12.x. Windows 7/8
  not possible (Qt 6 needs Windows 10 1809+).
* Report: docs/reports/2026-11-26-same-look-on-every-windows.md (fixes A-E). Waiting for the
  user's OK.

## 2026-11-26 20:38 - 2.3.0 merged, pushed and published

* At the user's OK ("Merge, push, publish"): main fast-forwarded to the branch (156edda) and
  pushed. The installer built from b97ee72 (same tree) was published with installer/publish.py:
  release v2.3.0 of rohitbhutta/seismoverse-releases, "latest", three files, SHA-256
  a73a080b02362fac97cd8b230e98ef62b48fc5952160314c591dfe6925edb445.
* Checked from the real GitHub with core/updater.py (unchanged since 2.2.0): latest_release ->
  2.3.0 with a valid signature, offered to 2.2.0 (not to 2.3.0), download's SHA-256 equals the
  signed one and the local build.
* Other computers on 2.2.0 check only at start: Help > Check for updates (or a restart) shows
  2.3.0 there. From 2.3.0 on the daily check also runs while SeismoVerse keeps running.

## 2026-11-26 - 2.3.0: About without names, update check while running (built)

* Asked: remove Author and Supported from About, make the version 1.1.0, and say how the other
  computer (SeismoVerse 2.2.0 installed) gets the update.
* Found: updater.is_newer only offers a higher version, so 2.2.0 would never offer 1.1.0. Asked;
  the user chose **2.3.0**, the daily check also while running, and the names removed from the
  manual too.
* Changes (branch release/about-and-version, b97ee72): About = name, version, one line;
  AUTHOR/SUPPORTED_BY removed; ui/app.py UPDATE_RECHECK_MS (1 h) timer calls
  check_updates_at_start (GitHub at most once a day, not beside a running check or an open
  update window); user guide and manual text; manual (Word + PDF, 29 pages) rebuilt with new
  screenshots, no names on the cover, creator "SeismoVerse".
* Tests: 389 passed, 1 skipped (7 min 20 s). New test: the check while running.
* Waiting: the user's OK to merge into main, push and publish v2.3.0.

## 2026-11-23 (late) - plan for Linux, Mac and iPhone/iPad (plan only, nothing changed)

* Asked: run SeismoVerse on a Linux machine and an "iOS machine"; plan first.
* Read the code for Windows-only parts: paths.py (APPDATA folders), single_instance.py (Windows
  mutex; elsewhere no protection), ui/app.py (registry autostart, native close filter, taskbar
  id), core/updater.py (runs the setup .exe), core/ports.py (old Gecko service, already a no-op
  elsewhere), external tools filter (*.exe), theme font. Everything else is portable.
* Checked: PySide6 6.12 wheels need glibc 2.34+ (Linux) and macOS 14+; Qt for Python 6.12 runs on
  iOS but cannot use numpy/scipy yet -> SeismoVerse cannot be built for iPhone/iPad today.
* This PC has no WSL and no Docker. The source repo rohitbhutta/seiszone is **public** (the notes
  said private).
* Plan: docs/reports/2026-11-23-linux-macos-ios-plan.md - steps 2.3.0 common base, Linux AppImage,
  Linux updates, Mac .app/.dmg, optional Linux service and an iPhone/iPad live web page. Waiting
  for the user's answers (part 8 of the plan).

## 2026-11-23 14:41 - 2.2.0 installed and running

* The user ran the installer (setup log #004 at 14:40:24). SeismoVerse.exe 2.2.0 runs as the
  normal user from C:\Program Files\SeisZone (started 14:40:23; "starting" logged at 14:40:55 -
  a slow start on a busy PC; two more starts at 14:40:36 and 14:40:57 found it still starting,
  "did not answer", and closed - normal single-instance behaviour).
* Uses the existing SeisZone folders (config, server buffer from 07:00 UTC, logs); the new log
  file is seismoverse.log, the old seiszone.log is kept. Ready 14:41:01, 39 sources connecting;
  status 14:42 and 14:43: 37/39 receiving, 147 channels (channels still coming back). One
  warning: GODHVANI (10.8.0.97) no answer within 15 s - it had already lost its link at
  14:30:33 under 2.1.0 ("semaphore timeout"; 37/39 at 14:37-14:38 before the update), so not
  caused by the update; SeismoVerse keeps retrying.
* The automatic update check ran 23 s after start (14:41:24): "SeismoVerse 2.2.0 is the newest
  version", last_check saved - the installed program talks to the real releases repository.

## 2026-11-23 14:40 - 2.2.0 merged, built and published (the first signed release)

* At the user's OK ("Merge, build, publish"): pull request #6 merged (a6903b5); main identical to
  the tested branch.
* Build: build/dist/SeismoVerseSetup.exe 68.9 MB, SeismoVerse.exe answers "SeismoVerse 2.2.0";
  the frozen program contains core.ed25519, core.updater, ui.update_dialog, ui.screen_fit. Same
  three PyInstaller warnings as before.
* Published with installer/publish.py (dry run first): release v2.2.0 of
  rohitbhutta/seismoverse-releases, "latest", three files (installer, .sha256, .sig), SHA-256
  1fd113dd...4e56, author shown as rohitbhutta, tag on the noreply commit 3c17cd0.
  https://github.com/rohitbhutta/seismoverse-releases/releases/tag/v2.2.0
* End-to-end check with the program's own updater code against the real GitHub: release found,
  signature valid, offered to 2.1.1 and not to 2.2.0, the installer downloaded through
  github.com -> release-assets.githubusercontent.com (both allowed) in 96 s, identical to the
  build.
* This PC still runs 2.1.0 (no updater): it needs one manual install of 2.2.0; from then on
  updates come through Help > Check for updates / the daily check.

## 2026-11-23 14:30 - 2.2.0 (branch fix/signed-updates): updates must be signed by the publisher

* After the user's "Merge, build, publish": pull request #5 merged (16b08c8). Before building, the
  automatic security review flagged the updater: the SHA-256 came from the same GitHub release as
  the installer, so whoever got into the GitHub account could publish a harmful installer that
  every SeismoVerse installs. Agreed - fixed before the first release (the first published version
  checks every later one). Publishing waits for the user's OK on this change.
* core/ed25519.py: Ed25519 (RFC 8032 reference code, no extra library). Checked: RFC 8032 test
  vectors 1-3; byte-identical signatures and keys with OpenSSL 3.5 (vectors 2-3 and a fresh key).
* Publisher key: %USERPROFILE%\.seismoverse-release\signing.key on this PC (not in the repo, not
  in OneDrive, not on GitHub); public key d812e2fb...f19d in core/updater.py TRUSTED_KEYS. The
  user must keep an offline copy.
* updater: a release needs SeismoVerseSetup.exe.sig = signature of "SeismoVerse release /
  version / sha256" by a trusted key (also stops an old installer being offered as newer);
  only https GitHub addresses (ALLOWED_HOSTS), each redirect checked before it is followed
  (a test showed urllib follows the whole chain first - now refused before asking).
* publish.py: --new-key (never overwrites), refuses a key not in TRUSTED_KEYS, writes and
  self-checks the .sig, uploads three files.
* Tests: 16 in test_updater.py (vectors, foreign / replayed / missing / invalid signature, http
  and foreign hosts, redirect away refused and within GitHub followed, key handling).
* Docs: README (key, backup, rotation), manual step "publisher's signature", user guide 15.
* Second security finding (key file permissions): the existing key and its folder now allow only
  the user's account (icacls, inheritance removed); publish.py --new-key does the same (tested).
* Tests: one full run was stopped after 9.5 min (little CPU; looked stuck); the rerun with
  per-test progress and a 3-min hang dump finished in 11:50 on a busy PC: 387 passed, 1 skipped,
  1 failed - test_many_waiting_records_cost_little_per_record (0.513 s against a 0.5 s limit;
  recorder code unchanged; alone it failed 1 of 3 times, its file passes): a load-sensitive
  timing test, to watch. No test hung.

## 2026-11-23 14:00 - 2.2.0: updates from GitHub Releases (public releases-only repository)

* The user chose "Separate public repo" for the update plan (docs/reports/2026-11-23-update-plan.md).
* Created the public repository rohitbhutta/seismoverse-releases (README only; no installer
  yet). Mistake: its first README commit (dbe469c, made with the GitHub API) showed the user's
  personal Gmail as author. main was force-updated to the same README committed as Rohit Santra
  <282983013+rohitbhutta@users.noreply.github.com> (3c17cd0); the old commit stays reachable by
  its id until GitHub's cleanup - full removal needs deleting and recreating the repository
  (the gh token has no delete_repo scope): asked the user. Auto-memory note written.
* core/updater.py: latest_release (GitHub API, User-Agent "SeismoVerse/<v> update check", no
  other data), parse_version / is_newer, download (temp folder, max 300 MB, SHA-256 must match
  SeismoVerseSetup.exe.sha256 or the file is removed), automatic_check_allowed (installed
  program only, Settings switch, once per 20 h, SEISZONE_UPDATE_CHECK=off in the tests),
  start_installer (ShellExecute "/SILENT /SUPPRESSMSGBOXES /SHOWAPP=1").
* ui/update_dialog.py: Help > Check for updates..., daily check 20 s after start, update window
  (What's new, Download and install with progress / cancel, Later, Skip this version);
  Settings > Program "Check for updates once a day" (config "updates": check, last_check, skip).
* Installer: /SHOWAPP=1 opens SeismoVerse in its window after a silent update.
* installer/publish.py: checks the build is this version, writes the .sha256, creates release
  v<version> with gh (--dry-run shows the command). Each version once.
* Tests: tests/test_updater.py (local fake GitHub on 127.0.0.1, never the real one) and window
  tests in test_ui_shell.py.
* Manual: chapter 13 "Getting updates" (+ picture), download address in chapter 2, a
  troubleshooting row; chapters 14/15 renumbered. 29 pages, 2.2.0, no SeisZone name. User guide
  section 15, README "Publishing an update". Version 2.2.0.
* Not done: nothing published yet (first release needs the user's OK).

## 2026-11-23 13:35 - 2.1.1 (same branch): no SeisZone name in the manual; new PCs get SeismoVerse folders

* The user: there are still SeisZone names in the user manual - remove them all and give the final
  document; and asked for a plan to publish updates that computers anywhere can install
  (no server, only the GitHub account).
* Folders: DATA_FOLDER is now "SeismoVerse"; paths.data_folder() uses the old "SeisZone" folder
  of a place (AppData Roaming / Local / Documents) as long as it exists and no SeismoVerse
  folder is there. A new PC gets SeismoVerse folders; this PC keeps its SeisZone folders
  (checked: config, logs, buffer and Documents still resolve to them; nothing moved). The log
  file is now seismoverse.log (older seiszone.log files stay). The uninstall message names the
  SeismoVerse folders.
* Manual and user guide: no "SeisZone" left (the PDF's text and metadata and the Word file's XML
  were searched); folders shown as SeismoVerse with a note that a PC of an earlier version keeps
  the folders it used. Screenshots retaken (paths show SeismoVerse). Manual 27 pages, 2.1.1.
* Update plan: docs/reports/2026-11-23-update-plan.md (GitHub Releases in a public
  releases-only repository, an in-app "Check for updates"); not built, waiting for the user.

## 2026-11-23 13:25 - 2.1.1: windows always fit the screen (Data server title bar was hidden)

* 2.1.0 installed by the user and running (13:15:40, C:\Program Files\SeisZone\SeismoVerse.exe
  2.1.0; the first "installed" check at 13:1x found 2.0.0 still there and no setup log - the
  user ran the installer again).
* The user (screenshot): the Data server window "is not opening on the full screen ... the upper
  side is hidden"; only dragging an edge brought it back. This PC: 1920 x 1080 at 125 % = 1536 x
  824 points of free area. With the user's data the window was placed with its title bar above
  the top edge (with test data it opens at y 102 - not reproduced with them).
* Fix: ui/screen_fit.py fit_to_screen / keep_on_screen: a window is shrunk to the free area
  (taskbar excluded, room for the title bar) and moved so its whole frame is inside. Applied to
  every window MainWindow._open opens (Add source, Record, Export, Data server, Settings, About)
  right after it is shown and once more when Windows has drawn its frame. The Data server tabs
  are in scroll areas (minimum 480 x 360; natural height 472 instead of 861 points), so long
  texts make a tab scroll instead of the window grow past the screen.
* Checked on the real screen with an invisible window (WA_DontShowOnScreen): forced to y -150,
  1000 points tall -> (385, 8, 760, 776), inside the free area.
* tools/manual/shots.py turns keep_on_screen off (the offscreen screen is only 800 x 600).
  Manual rebuilt (version 2.1.1). Version 2.1.1.

## 2026-11-23 13:13 - 2.1.0 merged into main and built

* At the user's OK ("Merge and build"): pull request #4 merged (merge commit 4b0324d), local main
  pulled; identical to the tested branch (367 passed, 1 skipped).
* `python installer/build.py`: build/dist/SeismoVerseSetup.exe 68.9 MB; SeismoVerse.exe answers
  "SeismoVerse 2.1.0", file details 2.1.0. Same three PyInstaller warnings as before.
* Not installed (the user runs the installer).

## 2026-11-23 afternoon - 2.1.0: Data server, send to a computer added by hand

Branch feature/gcf-manual-clients. The user (screenshots of both Data server tabs): "Here is no
option to add or type anything in this both sections" (Clients, Control). Asked what to enter;
the user chose "Add a client by hand"; plan approved ("Yes, build it").
* GCF over UDP tab: "Send to a computer" row (IP address, Port - empty = 1567, Add, Remove).
  Saved at once in config["gcf_server"]["clients"] (["ip:port"]) and applied (apply_settings).
  core/gcf_server.py: parse_client / client_list, GcfServer.set_fixed(): a hand-added client
  gets every block and the status blocks without asking, is never removed for being idle, its
  GCFSTOP is answered and noted but it keeps its data; only Remove (set_fixed without it) ends it.
  A computer that asked by itself and is then added becomes hand-added. engine: set_fixed when
  the server opens and at every apply; status["gcf_server"]["fixed"].
* Clients list: rows selectable; hand-added ones show "B (added by hand)" / "sent without asking",
  or "waiting: the GCF server is off". Remove works only on hand-added ones (others: says why).
  Add / Remove are not default buttons (Enter in another field does nothing to the list).
* SeedLink tab: no Add (SeedLink cannot send to a computer that did not ask); a line under its
  Clients list says so.
* Not known yet: whether the earlier viewer accepts GCF it did not ask for - test with it on
  another computer only with the user's OK.
* Docs: user guide section 10, manual chapter 10 "Sending to a computer by hand" with a picture
  of the GCF tab (27 pages, version 2.1.0). Version 2.1.0.
* Tests: full suite 367 passed, 1 skipped. The first full run had one failure plus its teardown
  error in tests/test_probe.py::test_probe_gcf_offline (UDP probe against a local fake unit,
  code not touched here); it passed alone, 3 x the whole probe file, and the second full run -
  a timing flake under load, to watch.
* My line-ending helper rewrote the new PDF as if it were text (it would have been damaged); it
  was restored from the build before any commit and the helper now skips binary files.

## 2026-11-23 12:42 - 2.0.0 installed and running

* The user ran SeismoVerseSetup.exe. SeismoVerse.exe 2.0.0 runs as the normal user from
  C:\Program Files\SeisZone (updated in place; SeisZone.exe removed). Start menu and Public
  desktop show SeismoVerse (no SeisZone shortcut left); firewall rule "SeismoVerse" enabled, the
  old "SeisZone" rule deleted. Start with Windows was off before and stays off (no Run value).
* Log: "SeedLink server organization changed from SeisZone to SeismoVerse", "SeismoVerse 2.0.0
  starting", Gecko receiver on 58772 and SeedLink server on 18000 listening, ready at 12:42:21;
  sources 38/39 receiving (the same 38/39 as before the update), missed data fetched. One
  warning: SeedLink THA (10.8.0.7) sent a packet that is no valid miniSEED record (skipped).
* The user then asked about the Data server window: "no option to add or type anything" in the
  Clients and Control lists (they are read-only lists filled by connections) - asked what they
  want to enter there.

## 2026-11-23 12:39 - 2.0.0 merged into main and built

* At the user's OK ("Merge and build"): pull request #3 merged (merge commit 65df26a), local main
  pulled; its files are identical to the tested branch (363 passed, 1 skipped).
* `python installer/build.py`: build/dist/SeismoVerseSetup.exe 68.8 MB; SeismoVerse.exe answers
  "SeismoVerse 2.0.0" and its file details say SeismoVerse 2.0.0. The three PyInstaller warnings
  (pyqtgraph.opengl, pycparser tables, scipy _cdflib) were in the 1.9.0 build too.
* Not installed (the user runs the installer). After installing: check the version in About, that
  the 38 sources are back, and that the Start menu shows SeismoVerse and no SeisZone.

## 2026-11-23 midday - 2.0.0: renamed SeismoVerse; About, Add source, label box; user manual

Branch feature/seismoverse-name, pull request #3 (opened at the user's OK, commit c39ad8a;
full suite 363 passed, 1 skipped; not merged, built or installed). The user asked (with four screenshots):
* "Change the application name as SeismoVerse": APP_NAME, window titles, tray, messages, the
  SeedLink server's software string ("SeismoVerse v2.0.0"), GCF status text, probe user agent,
  export report, installer (SeismoVerseSetup.exe, SeismoVerse.exe, Start menu, firewall rule),
  version_info, README and user guide. Version 2.0.0.
  * Kept on purpose: the per-user folders (DATA_FOLDER = "SeisZone": %APPDATA%\SeisZone,
    %LOCALAPPDATA%\SeisZone, Documents\SeisZone), so the 38 sources, settings, recordings, logs
    and the server buffer stay; the Python package "seiszone"; the single-instance mutex and
    activate names; the Run value name "SeisZone" (an entry that starts the old SeisZone.exe is
    taken over by SeismoVerse.exe); the installer's AppId (an update stays in
    C:\Program Files\SeisZone and removes SeisZone.exe and its shortcuts; both exes are closed
    before installing; the old "SeisZone" firewall rule is deleted).
  * The saved SeedLink organization "SeisZone" (the old default) becomes "SeismoVerse"; a typed
    one stays. Another computer's status blocks are recognised under both names.
* About: the "Open standards" list and the Folders list removed; it shows the name, version,
  "Author: Arnab Kole" and "Supported: Rohit Santra" (AUTHOR / SUPPORTED_BY in __init__.py).
* Add source: the example addresses line and the Gecko note under it removed.
* Viewer label box: the site name first (bold), then station, location.channel, units.
* Bug found by the rename: probe.seedlink_info dropped trailing spaces of every 456-byte INFO
  piece; when a piece ended on a space between two XML attributes the station list came back
  empty (the 3 characters longer software name moved a boundary onto a space). Only NUL padding
  is dropped now; regression test splits right after a space (fails on the old code).
* User manual (the user: "Make a user manual of the application", format "Word and PDF file"):
  docs/manual/SeismoVerse_User_Manual.docx and .pdf, 25 pages, 14 chapters + keyboard appendix,
  8 screenshots made offscreen from the test data (tools/manual/shots.py). Built by
  tools/manual (docx-js for Word, reportlab for the PDF from the same content). Word on this PC
  is an unlicensed product (opens read-only, cannot save or export), so the PDF is not made by
  Word and the Word file's contents is a clickable chapter list instead of a TOC field. The Word
  file was checked for unique bookmark ids; it could not be opened in Word here.

## 2026-11-23 - 1.9.0 merged into main and built

* At the user's OK ("Merge and build"): pull request #2 merged (merge commit 15e1f18), local
  main pulled. Full suite on main: 357 passed, 1 skipped.
* `python installer/build.py`: build/dist/SeisZoneSetup.exe 68.9 MB, SeisZone.exe reports 1.9.0.
  Not installed (the user runs the installer).

## 2026-11-23 03:00 - 1.9.0: Port box in Add source; any SeedLink server (same pull request)

* Asked: SeedLink sources by IP and a port typed by hand; no port = 18000 (default); a typed port
  is used as given; detect any type of SeedLink server.
* Add source: a **Port** box beside the address (placeholder 18000). Empty = the probe's default
  (SeedLink 18000, then GCF 1567); a typed port is used exactly (SeedLink first, then GCF).
  "IP:port" in the address box still works; two different ports are refused; "Add anyway as
  SeedLink" uses the Port box (empty = 18000). Picture docs/reports/2026-11-23-add-source-port-box.png.
* probe: one banner reader (_read_banner) for HELLO and INFO: lines ending CR LF, LF or CR, and
  servers that send only one banner line (after BANNER_SECOND_LINE_WAIT 1.5 s) are accepted; the
  first line must name SeedLink or SLPROTO (another service on the port is not taken for it).
* Tests: test_any_seedlink_server_banner (5 server answers), test_add_dialog_port_box.

## 2026-11-23 02:00-03:00 - 1.9.0: SeedLink server disk buffer (same pull request)

* Asked: "fix the SeedLink backfill in any kind of option", plan first. Measured before planning
  (SeisZone's own SeedLink server read on this PC with ObsPy and raw sessions):
  * 36 SeedLink stations: no gaps in the last hour, also across the disconnects 00:37-00:50
    (resume + TIME fetch work). (ObsPy's helper fails on 1-character location codes with "*":
    an ObsPy limit, "??"/"???" works - not a SeisZone fault.)
  * XX.PRAT / XX.SIRA (the GCF-UDP IIT instruments): real gaps (10 s, 60-83 s): no backfill.
  * SeisZone's SeedLink server reached back only ~1 h 40 min (200,000 packets in memory) and
    nothing across a SeisZone restart: clients of this PC could not backfill longer outages.
* Plan approved ("Yes, do all of it"):
  1. Read-only probe of 10.8.0.121:18000 and 10.8.0.163:18000: nothing answered - they stay on GCF
     (SeedLink may be switchable in their web pages; then add them with port 18000).
  2. core/packet_store.py PacketStore: every packet also on disk (packets/<YYYYMMDD>_<HH>.slp:
     seq + length + raw, per arrival hour; and <NET.STA>/<day>/<NET.STA>_<date>_<HHMM>_<HHMM>.mseed
     per station and data hour). Default 2 days (config seedlink_server.buffer_days, 0 = off),
     folder %LOCALAPPDATA%\SeisZone\ServerBuffer (not synced; another config: beside it). Kept
     below MAX_SPAN 0x700000 sequence numbers (24-bit half range). Purge every 10 min in a worker
     thread (old files only; recordings never touched); pauses below 2 GB free.
     hub.first_seq / has_seq / packets_from / seq_for_time reach into it; the server starts TIME
     requests at the hour of the begin time and warns "fell behind" only for packets really gone.
     Engine: numbers continue after the newest packet on disk (+ SEQ_SAFETY_GAP); status
     server.buffer; the buffer folder is one of recording_folders() (viewers) and Export's folders.
  3. Viewers show data older than the live buffer from it (RecordedData reads it like a recording).
  4. Data server window, SeedLink tab: "Keep on disk" days (0 = off) and a line with size, folder,
     oldest time. Picture docs/reports/2026-11-23-data-server-seedlink-buffer.png.
* GCF gap recovery findings (v45 trailer: version 0x2d, 3-byte block number, source name;
  "Request oldest v45" / "Request block N" over TCP on the same port; bytes unknown):
  docs/reports/2026-11-23-gcf-gap-recovery-findings.md. The user then chose the SeedLink work.
* New tests: tests/test_packet_store.py (8: round trip + restart, skipped numbers, purge, hub,
  a client away for hours across a SeisZone restart in both resume styles, TIME start, viewers);
  engine (buffer default, status, folders, numbers after a crash, off); Data server window.
* Version 1.9.0.

## 2026-11-23 night - 1.8.1 on branch feature/backfill-seedlink-server (pull request)

* Asked (2 screenshots): "live data viewing backfill" like the recording backfill, with the
  earlier viewer's manual and its protocol document as reference; and the SeedLink server
  (port 18000) in the Data server window next to the GCF server.
* Reference read: the user's manual (Downloads, MAN-SWA-0001 (1).pdf; sections 4.3.2 and 7.4) and
  BdsImportStreamGcf.pdf (a third party's notes). GCF gap recovery: each block carries the
  server's block number; a client that sees a jump opens TCP on the same port and asks for the
  missing blocks one by one, newest first. The command format is only in SWA-RFC-SCRM.pdf, which is
  NOT on this PC (searched Downloads, Desktop, Documents, the user folder, D Drive and the earlier
  viewer's own help files; not found on the web either). Not guessed: waiting for the document.
* Found: SeisZone's live viewers already backfill. The hub inserts late records into the live
  buffer (StreamBuffer._insert) and an open viewer re-reads the hub every PAUSED_RELOAD (2 s).
  Shown with a 20 s gap that closed within one refresh. New test
  test_open_viewer_fills_a_gap_when_the_missed_data_arrive. User guide: "Live backfill".
  Limits: data older than the live buffer come from the recordings; GCF UDP sources (2) cannot
  backfill until the gap recovery above is built.
* Data server window (ui/server_window.py) now has two tabs: "GCF over UDP (earlier viewer)" and
  "SeedLink over TCP" (enable, TCP port, state, this PC's addresses, Clients: Client / Stations /
  Connected since / Packets sent, Control). Apply saves both sections. The SeedLink port is
  checked like Settings (number, not a Gecko port). Bind and organization are kept, still edited in
  Settings. SeedLinkServer.control (connect / streaming / disconnect lines) goes into
  status()["server"]["control"]. Picture: docs/reports/2026-11-23-data-server-seedlink-tab.png.
* Version 1.8.1. Full suite 343 passed, 1 skipped. Pull request rohitbhutta/seiszone#2.
* The user then put SWA-RFC-GCFR.pdf (GCF block format, Issue F 2021) in Downloads and pointed
  at the manual again. Neither has the network wire format: the manual's chapters 4.3 and 7 only
  describe GCFPING / GCFSEND:B / GCFSTOP and that backfill goes over TCP on the same port, and
  GCFR says the network protocol is in "SWA-RFC-SCRM". GCF gap recovery is still waiting for that
  document.

## 2026-11-23 00:26 - 1.8.0 installed and running

* First run of the installer (00:15): SeisZone was closed ("SeisZone stopping" 00:15:38), then
  the installer ended without installing (1.7.0 still in Program Files and in Windows' list, no
  error event). The user ran it again; 1.8.0 installed and started 00:26:21 (pid 6104).
* Log: "engine started: 38 source(s), Gecko on 58772, SeedLink server on 18000, GCF server off";
  36 SeedLink sources connected and fetched the data missed since 18:45 UTC (33 of 36 done
  within 30 s); both GCF sources answered GCFPING; Gecko SS.SMR03 sending. No errors or warnings.
* No recording is active (the last one stopped 2026-11-15), so no file with the new names yet.
* Next: a test with a second computer pulling from this PC's data server.

## 2026-11-23 - 1.8.0 merged into main

* At the user's OK ("Yes, merge it"): branch pushed with the build note, pull request #1 merged
  (merge commit e7cdd87); local main pulled. The branch is kept. Installer unchanged (same code).

## 2026-11-23 00:10 - 1.8.0 built

* The user wrote "Merged, build the installer". GitHub still showed pull request #1 open and
  main at 338dffa, so the installer was built from the branch head c28970e (the same code).
* `python installer/build.py`: build/dist/SeisZoneSetup.exe 69.0 MB (00:09), SeisZone.exe
  reports 1.8.0; the frozen archive holds seiszone.core.gcf_server and seiszone.ui.server_window.
* Next: the user merges the pull request and runs the installer (UAC); then a test with the earlier
  viewer or SeisZone on a second computer pulling from this PC's data server.

## 2026-11-22 night - 1.8.0 on branch feature/viewer-recording-server (pull request)

* Asked (with 5 screenshots): site name into the label box, an eye button to hide the details
  above the traces (between Remove mean and Time cursors), the selection menu of the earlier
  viewer, recording file names with start and end time like the earlier viewer's, backfill of
  recordings after a PC restart, and the earlier viewer's "My Server" (UDP 1567) in SeisZone; a
  pull request the user reviews and merges.
* Viewer: label box = station / location.channel / **site** / units (site no longer repeated
  in the caption); **eye** button + key I (state "captions"); a **plain drag selects** a time
  range and opens its menu, as in the earlier viewer (Shift+drag pans; View > "Drag selects a
  time range" switches back, state "drag_selects"). The selection menu already had Save, Zoom
  In, Save on selection, PSD acc/vel, the three calibrations, Relative Orientation and external
  tools (where the earlier viewer has its add-on); before this a Shift+drag was needed.
* Recording names: `<code>_<YYYYMMDD>_<HHMM>_<HHMM>.mseed` (UTC, last of a day ends 2400), e.g.
  KA.KAND.9J.MNE_20261110_1600_1700.mseed. Old `__<stamp>Z` names are still read (viewers,
  export) and never renamed; a period begun under the old name goes on in that file.
* Backfill after a restart: already there for SeedLink sources (resume + TIME fetch from the
  last record); now covered by test_computer_off_while_recording_is_backfilled_into_the_same_files
  (power cut 12:02-12:40: every record once, in its hour file). GCF-UDP sources (2: IIT Roorkee)
  cannot backfill - written in the user guide.
* **Data server** (core/gcf_server.py, ui/server_window.py): GCF over UDP, port 1567, **off by
  default** (the earlier viewer on this PC uses 1567: a busy port is reported, retried every 3 s,
  never fatal). GCFPING/GCFSEND:B/GCFSTOP, clients removed after 180 s without a request, max
  32, "Channels up to" 1000 sps. Records re-cut into GCF blocks on whole seconds (<= 2 s, 8/16/32
  bit, checked with ObsPy's GCF reader); live and backfilled pieces kept apart. Names kept in
  State "gcf_server_ids" (KA.KAND.0J.HNZ -> KAND HN0JZ0; GCF sources keep their own). Status
  block per station names SeisZone + its SeedLink port + the channel table: Add source
  "<IP>:1567" on another SeisZone then uses that SeedLink server (exact names, backfill), else
  GCF with the exact names. Status bar "Data server :1567 - n clients".
* Version 1.8.0. Full suite 342 passed, 1 skipped. Pull request rohitbhutta/seiszone#1 (branch
  feature/viewer-recording-server), waiting for the user's review and merge. Not built, not installed.

## 2026-11-22 19:55 - 1.7.0 pushed to GitHub

* At the user's OK: main pushed to origin (90f0834..f02bd41): the checks against the earlier
  viewer (reports sections 8-11, pictures, GCF comparison list), the viewer plan and 1.7.0.

## 2026-11-22 19:50 - 1.7.0 installed

* The user quit SeisZone from the tray and chose "start the installer"; Claude started
  build/dist/SeisZoneSetup.exe, the user clicked through. SeisZone did not start by itself after
  the install; Claude started it from the desktop shortcut at 19:48. Log: "SeisZone 1.7.0
  starting", "sources 38/38 receiving, 153 channels" (it grows to ~170 as slow channels arrive,
  as before). One "THA packet is no valid miniSEED record; skipped" at connect - seen at every
  THA connect since 16:15, not new. Off 19:46:15-19:48:41. Not pushed.

## 2026-11-22 20:20 - 1.7.0 built

* Full suite 328 passed, 1 skipped. Commit ee9c838. build/dist/SeisZoneSetup.exe (68.8 MB, exe
  reports 1.7.0). Not installed yet (the user quits SeisZone from the tray, then runs it). Not pushed.

## 2026-11-22 20:10 - 1.7.0: a viewer mode like the earlier viewer's WaveView

* At the user's OK ("Yes, build it"): Scale "Per pixel (1:N)" (cpp, power of two, Up/Down/wheel
  x2, Home fits), factor shown in the label box, Scale others to match like that viewer (factors
  + fitted zoom), Scale dialog "auto" / a channel's name, Clean display (K), Traces may overlap
  (Shift+O). Tests: test_per_pixel_zoom_like_the_earlier_viewer, test_clean_display_and_overlap,
  scale-to-match test rewritten. Version 1.7.0.
* Side by side with its 12-stream window in the same settings: median trace height ratio 1.00
  (0.84-1.06 per row). Report section 11; picture 2026-11-22-side-by-side-per-pixel-mode.png.
* Not built: its tick rhythm (minute ticks, longer every 10 min).

## 2026-11-22 19:25 - multi-instrument side by side; viewer plan written

* Its ~130-channel window: one zoom 1:536 870 912, all flat but IS.PAZ.0J.BHZ raw (glitching
  sensor) - the same flat effect the user reported, in that viewer.
* Its 12-stream window vs SeisZone (Fixed +- with per-trace gain = its factors): same events,
  same relative sizes; each of its traces = zoom / factor (within 4-17 %).
* Filter: IIR and FIR designs all give 0.90-0.92 of its drawn amplitude - no filter change needed.
* Plan for a viewer mode like that WaveView: docs/reports/2026-11-22-viewer-like-plan.md
  (counts-per-pixel zoom, factor in the label + match others, pixels per second, clean rows,
  overlap, minute ticks). Waiting for the user's OK.

## 2026-11-22 19:10 - all instruments added to the third-party viewer; data identical

* At the user's request (user closed it first): 32 UDP pull servers added to C:\scream\scream.ini
  (36 in all; backup scream.ini.backup-2026-11-22-before-adding), restarted from the desktop
  shortcut, 57 streams after 20 s. Not added: THA .7, Centaur .119, Gecko.
* GCF (what it receives) vs SeisZone SeedLink, every instrument: 135 channels, 415 059 of 415 059
  samples identical. Report section 9; list 2026-11-22-gcf-vs-seedlink-all.txt.
* Waiting: its WaveViews refill only from its start (~20 min); then compare the pictures of the
  multi-instrument window and plan the viewer changes the user asked for ("like that viewer").

## 2026-11-22 18:55 - same instrument, same minutes: SeisZone vs the third-party viewer

* Tuljapur (7465) over 12:57-13:21 UTC: same band (0.1-0.9 x Nyquist), same events at the same
  time (within 1 s), peaks within 5-11 %, envelope correlation 0.79-0.91. Only intended
  difference: its scale is one fixed counts-per-pixel zoom (1:16, DefAmpScale 2048); SeisZone's
  default fits each sensor. Scale "Fixed +-" 2048 + Units "Counts" looks the same. Details:
  docs/reports/2026-11-22-multi-instrument-check.md section 8; picture
  docs/reports/2026-11-22-side-by-side-tuljapur.png. Its settings were only read
  (C:\scream\scream.ini, calvals.txt); no code read.

## 2026-11-22 18:40 - check: band-pass with every instrument in one viewer (1.6.0)

* The user asked whether the viewer now filters correctly with many instruments, like the
  third-party viewer. Checked offscreen with the 1.6.0 code and the last 10 minutes of every
  station read from SeisZone's own server (127.0.0.1:18000; no instrument contacted): 118
  waveform channels from 42 sensors, Default band-pass, Scale "Common per instrument".
* All 118 rows filtered. With the app's 250 ms refresh: 89 rows at once, all 118 within 1.3 s
  (the refresh budget works round-robin, about 2.5 ms per row). Picture of 6 sensors:
  docs/reports/2026-11-22-many-instruments-bandpass.png.
* Rows that look flat are real, not the filter: KS.ALM.0J.HHE is dead (raw value constant, range
  0); IS.PAZ.0J.BHZ has huge glitches (raw range 16.6 million counts against ~5000 on E/N), so
  its E and N look flat on the shared per-instrument scale (use Scale "Auto" or a per-trace
  gain to see them). Quieter Z components (PATSI, BHD, SRG, HID, KAND) are simply smaller.
* Not seen on the user's screen: no SeisZone viewer was open, and the third-party viewer showed
  one instrument (7465), so there was no many-instrument side-by-side.

## 2026-11-22 16:50 - pushed to GitHub

* At the user's OK: main pushed to origin (f4d3c0c..6799cdb), all 1.6.0 work.

## 2026-11-22 16:46 - 1.6.0 installed

* The user quit SeisZone from the tray and chose "start the installer"; Claude started
  build/dist/SeisZoneSetup.exe, the user clicked through. Log: "SeisZone 1.6.0 starting",
  "sources 38/38 receiving, 153 channels", no refused selector, no error. No viewer was open, so
  the new scale / selection menu were not seen on screen yet (they are covered by the tests).

## 2026-11-22 (evening, 2) - selection menu implemented; version 1.6.0

* Shift+drag over several rows / Ctrl+drag for two channels; tools on the selected channels;
  Save on selection; External tools (Set up external tools...). Tests added (viewer, analysis).
* Version bumped to 1.6.0 (with the Common-per-instrument and selector fixes). Full suite
  326 passed, 1 skipped. Built 16:31: build/dist/SeisZoneSetup.exe (68.8 MB, exe reports 1.6.0);
  not installed yet (the user installs it). See memory.md
  "Version 1.6.0".

## 2026-11-22 16:11 - 33 instruments added

* The user quit SeisZone from the tray; tools/add_from_survey.py write added 33 sources (38 in
  all) and fixed Tuljapur's selector ("1HH?" -> "1?HH?"). SeisZone 1.5.0 started again: "sources
  38/38 receiving, 149 channels", no refused selector. PC clock now 18.4 s fast.
* Next: the selection menu (user OK'd the plan), then build 1.6.0 (Common per instrument needs it).

## 2026-11-22 (evening) - fixes for many instruments; sources prepared; selection plan

* Fixed (not built yet): Common scale per instrument (`waveform_view.instrument`; old behaviour
  as "Common, all channels"); one-character location selectors ("1HH?" -> "1?HH?",
  `seedlink_client.wire_selector`, `probe.selectors_for`; "1?HH?" checked read-only on
  Tuljapur). Tests added; suite 321+ passed (2 failures from negated selectors fixed after).
* tools/add_from_survey.py: probed the answering units read-only; 33 sources ready (skipped
  10.8.0.137 = this PC, and 10.8.0.21 / .48 = GCF relays of Ralej and Kavdej, which are added
  directly). Writing them needs SeisZone quit (config would be overwritten) - quitting it from
  here was not allowed, the user is asked to quit it from the tray. Config backup:
  %APPDATA%\SeisZone\config.backup-2026-11-22-before-adding.json.
* Selection menu plan (Shift+drag over several channels): docs/reports/2026-11-22-selection-menu-plan.md
  - waiting for the user's OK.

## 2026-11-22 (afternoon, 2) - side-by-side behaviour check (report only)

* Behaviour only (no code of the third-party viewer read): its windows, its User's Guide and its
  settings. It pulls GCF/UDP 1567 from Tuljapur, Nagdhaniba, Panchavada, PATSIO.
* Data: 30 s of Tuljapur GCF vs SeisZone's SeedLink data: 9 400 / 9 400 samples identical.
* Filter: both apply it to every channel, same default band. Amplitude: the viewer uses a
  user zoom + per-stream / per-instrument factors; SeisZone's Common scale (largest of all
  channels) is the cause of the "only one instrument filtered" look.
* Report section 7. Still waiting for the user's OK to fix.

## 2026-11-22 (afternoon) - multi-instrument check (report only, nothing changed)

* Asked: add all IPs of `Downloads\IP Distrubation.xlsx`, check SeedLink 18000 vs GCF 1567,
  fix "band-pass only on the last instrument's channels", make a plan, then (second message)
  "check everything first, then tell me".
* Found: the filter does reach every channel; the "Common" amplitude scale makes all but the
  largest instrument flat lines. Proven with 60 min of the 27 real live channels.
* Survey of 97 IPs (read-only): 34 Guralp SeedLink units, 1 Nanometrics Centaur (INFO timed
  out), 4 GCF-only sites, 10.8.0.137 = this PC, 57 without a service / no answer.
* Bugs found: selector `1HH?` refused for one-character location "1" (17 units); local
  server TIME with end time sent nothing.
* Report: docs/reports/2026-11-22-multi-instrument-check.md (+ survey table/json, image).
* Waiting for the user's OK on the fix plan (report section 1 and 4) and on which instruments to
  add.

## 2026-11-22 (night) - version 1.5.0

* True UTC for latency (time servers), Open viewer button removed from Channels, speed fixes
  1-5; pushed to main, installer built, installed by the user (see memory.md "Version 1.5.0").
