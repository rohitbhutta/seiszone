# SeisZone — Plan and Architecture

SeisZone is **our own** Windows application for live seismic data: connect instruments by
**IP address + port only**, see every channel live, record continuously to miniSEED, export
time windows, and share all data again over SeedLink. It replaces the old three-part setup
(a third-party viewer + our earlier Gecko add-on service + its Record bar) with one program.

It is written from scratch on open standards only — SeedLink 3, Güralp GCF / Scream UDP
protocol, Kelunji Gecko telemetry framing, miniSEED 2, FDSN StationXML. No code, name, look or
file of any third-party viewer is used. The tested engine parts of our own earlier projects
(the earlier Gecko add-on project, which already contains `gecko-seedlink-bridge` and the old record add-on)
are carried over and cleaned up.

## 1. Goals (what the user asked for)

| # | Goal | Where |
|---|------|-------|
| G1 | One application named **SeisZone**, no third-party names in it | everything |
| G2 | Add an instrument with only **IP + port**; SeisZone finds station, site, channels, StationXML itself | `core/probe.py`, `ui/add_source_dialog.py` |
| G3 | Güralp Fortimus over SeedLink (18000) and GCF (1567 UDP/TCP) | `core/seedlink_client.py`, `core/gcf_link.py` |
| G4 | Kelunji Gecko SMR03 via USR-W610 connecting in on TCP 58772 (no SRC Streams); 2.7.7: also called by this PC, added with IP and port, any number on one port | `core/gecko.py` |
| G5 | Any other SeedLink server (e.g. IN.DDI, CI.TEDT) | `core/seedlink_client.py` |
| G6 | Live multi-channel viewer windows (any number, each its own window): time window, amplitude zoom, scaling, window and per-channel filters with a filter design, units, offsets, spectrograms, cursors, details (1.1.0) | `ui/viewer_window.py`, `ui/waveform_view.py`, `ui/filter_dialog.py`, `ui/viewer_dialogs.py`, `core/dsp.py` |
| G7 | Channel table: rate, latest sample, latency, gaps, packets, status colour | `ui/channels_panel.py` |
| G8 | Continuous recording to miniSEED, user start/stop only, **never deletes data**, survives restarts | `core/recorder.py` |
| G9 | Export any time window (per-channel or combined file + report) | `core/export.py`, `ui/export_dialog.py` |
| G10 | Own SeedLink server (default port 18000; 18010 until 1.0.1) so other programs can read all data | `core/seedlink_server.py` |
| G11 | StationXML per station; show counts or physical units | `core/stationxml.py` |
| G12 | Logs, tray icon, start with Windows, one installer | `ui/app.py`, `installer/` |
| G13 | Own GCF data server over UDP (port 1567, off by default) so another PC (the earlier viewer or SeisZone) pulls all data | `core/gcf_server.py`, `ui/server_window.py` |

Standing rules: never use the name of the user's separate business or of the third-party viewer; recording is user-controlled and data is never
deleted (low disk space only warns); the program runs as the normal user (no admin) — only the
installer needs admin (firewall rules); the user runs installers themselves.

## 2. Stages

| Stage | Content | Status |
|-------|---------|--------|
| 1 | Engine: hub, SeedLink client/server, Gecko receiver, GCF link, probe, config | in progress |
| 2 | Main window: sources, channels, live waveforms, log, tray | in progress |
| 3 | Recording, export, StationXML units, filters, spectrum | in progress |
| 4 | Icon, PyInstaller build, Inno Setup installer `SeisZoneSetup.exe` | in progress |
| 5 | Field test on the real units (10.8.0.180/181/182, SMR03) and polishing | after first build |

## 3. Technology

* Python 3.14, **PySide6** (Qt 6) user interface, **pyqtgraph** for fast plots, **numpy**,
  **scipy.signal** (filters). No ObsPy in the program (only in tests, to cross-check files).
* `asyncio` engine in one background thread; the Qt UI reads hub snapshots on timers.
* PyInstaller one-folder build, Inno Setup 6 installer.

## 4. Folder layout

```
seiszone/
  plan.md  memory.md  README.md  requirements.txt  run_seiszone.py  .gitignore
  src/seiszone/
    __init__.py        APP_NAME, VERSION
    __main__.py        python -m seiszone [--engine] [--minimized]
    paths.py           config / state / logs / documents folders
    config.py          Config (config.json), State (state.json), validate_source, source_label
    logsetup.py        rotating file log + in-memory queue for the log panel
    core/
      mseed.py         Record, parse_record, iter_records, read_file, encode_segment, encode_records
      gcf.py           GCF block decoder, BTP stream parser, default SEED names
      hub.py           DataHub, StreamBuffer
      coverage.py      Spans: which time of a channel this PC holds
      links.py         Link base class (state, feed(), pause())
      seedlink_client.py  SeedLinkClient(Link)
      card_fill.py     CardFill: earlier data from an instrument's memory card
      seedlink_server.py  SeedLinkServer
      gecko.py         GeckoReceiver (Kelunji Gecko telemetry, listens on 58772)
      gcf_link.py      GcfLink(Link) (Scream UDP pull, TCP/BTP)
      probe.py         probe("IP[:port]") -> Instrument; Instrument.to_source()
      stationxml.py    ResponseStore
      recorder.py      RecordingManager
      export.py        export_window()
      utc_clock.py     UtcClock / now(): UTC from internet time servers (SNTP), for latency
      dsp.py           filters, demean, envelope (min/max decimation), spectrum
      engine.py        Engine (owns loop thread, links, server, gecko, recorder)
      ports.py         who holds a listener port; stop the old Gecko SeedLink service (Windows)
      cli.py           headless engine (python -m seiszone --engine)
    ui/
      app.py           main(): QApplication, single instance, tray, start-with-Windows
      theme.py         palette, stylesheet, icons
      main_window.py   MainWindow
      sources_panel.py SourcesPanel
      channels_panel.py ChannelsPanel
      waveform_view.py WaveformView (the plots of a viewer window)
      trace_cache.py   TraceCache: incremental filtering / decimation of live traces
      viewer_window.py ViewerWindow (a viewer: menus, right-click menu, keys, status bar)
      viewer_dialogs.py ScaleDialog, DetailsWindow, CalibrationDialog, ChannelPickerDialog
      filter_dialog.py filter list, saved filters, FilterDesignDialog
      add_source_dialog.py  AddSourceDialog
      record_dialog.py      RecordDialog (start/stop recordings, list)
      export_dialog.py      ExportDialog
      settings_dialog.py    SettingsDialog
      log_panel.py     LogPanel
      spectrum_view.py SpectrumDialog
  tests/               pytest; data/ holds real captures (Fortimus GCF UDP, Gecko native link, web pages, StationXML)
  tools/make_icon.py   draws assets/seiszone.ico + .png
  installer/           SeisZone.iss, version_info.txt, build.py
  assets/              seiszone.ico, seiszone.png
  docs/                user_guide.md
```

## 5. Contracts (every module must follow these exactly)

### 5.1 Records — `core/mseed.py` (written)
`Record` fields: `raw` (bytes), `net sta loc cha`, `start` (epoch s of first sample), `rate`,
`rfac rmul`, `nsamp`, `encoding`, `reclen`, `quality`; properties `sid` ("NET.STA.LOC.CHA"),
`station` ("NET.STA"), `end` (time after last sample), `samples` (numpy, decoded once).
`parse_record(buf, off=0, check=True) -> (Record, reclen) | None | "short"`.
`iter_records(buf, check=False)`, `read_file(path)`, `encode_segment(net, sta, loc, cha, rfac,
rmul, start, samples, seq_start=1, reclen=512) -> (bytes, next_seq)`, `encode_records(net, sta,
loc, cha, rate, start, samples, reclen=512) -> [Record]`, `seed_rate(rate)` (an int16 pair, exact for
integer, 1/n and decimal rates), `fmt_time(t)`. Steim differences are summed with int32
wraparound (like the C decoders); an Xn that does not match the last sample is only counted
(`xn_mismatches`, `steim_decode(..., strict_xn=False)`), like libmseed.

### 5.2 DataHub — `core/hub.py` (written)
Engine thread only: `add_record(rec, source_id) -> bool` (False = duplicate),
`add_listener(fn(rec, source_id))`, `remove_listener(fn)`, `new_waiter() -> asyncio.Event`,
`drop_waiter(ev)`, `packets_from(next_seq, limit) -> ([(seq, Record)], next_seq_after)`,
`next_seq()`, `has_seq(seq)`, `first_seq()`.
Any thread: `stream_ids()`, `stats_snapshot() -> {sid: {sid, net, sta, loc, cha, rate, source,
packets, first, last_end, last_arrival, latency, gaps, gap_seconds, last_gap, backfilled,
last_value, future_rejected}}`, `window(sid, t0, t1) -> [(start, rate, ndarray)]`, `latest_time()`,
`descriptions` dict "NET.STA" -> text, `forget_stream(sid)`, `set_buffer_seconds(s)`.
Which time is held (2.7.6, any thread; `core/coverage.py` `Spans`, exact to the sample, the last day):
`holes(sid, t0, t1, shortest) -> [(from, to)]`, `first_held(sid)`, `held_channels()`, `coverage()`,
`late_arrival(sid, hour)` (when data of that UTC hour last came behind newer data). `save_history(path)` /
`load_history(path)` keep the per-second summaries and the times held in one file, so that after a crash
nothing counts as held that cannot be shown; the engine saves it at stop and every `HISTORY_EVERY` (30 min,
in an executor, one channel after the other). `first_time(sid)`: from where on the live buffer has all this PC holds (after a restart
not its oldest sample: what the last run held is only in the summary).
A record of another sample rate that is older than the channel's newest data (the backfill after a change
of the rate) is recorded and served, but does not reset the channel (`other_rate` in the statistics). The
summary of the rate before is kept aside, so a change back shows the day again.
Data times are compared with `utc_clock.now()` (latency, the future check); arrival times
(`last_arrival`) are PC clock.
A record starting more than 600 s ahead of UTC now and more than the buffer length past
the channel's newest data goes to the ring and the listeners only (not to the live buffer and
the statistics). The ring keeps raw bytes only (decoded samples are dropped after use).
`seq` (newest packet number) is set by the Engine at start, see 5.14.

### 5.3 Links — `core/links.py` (written)
`Link(src, hub, state)`; attributes `state detail packets duplicates bytes last_packet since
failures kick`; `feed(rec)`, `set_state(state, detail)`, `status() -> dict`,
`await pause(stop) -> stopped?`, `async run(stop)` (reconnects forever, returns when stop set,
drops the connection and reconnects at once when `kick` is set). `fetching(text)` shows what a fetch of
earlier data is doing in `detail` ("live - ..."; "" = ended: back to `usual_detail()`).

### 5.4 Config — `config.py` (written)
`Config(path)`: `get(section, key=None, default=None)`, `set(section, key, value)`,
`update_section(section, dict)`, `sources()`, `source(id)`, `add_source(src)`,
`update_source(src)`, `remove_source(id)`, `find_source(host, port)`, `save()`.
`State(path)`: `get/set`, `get_seq(source_id, "NET.STA")`, `get_seq_time(...)`,
`set_seq(source_id, station, seq, end=None)` (end = end time of that record), `drop_source(id)`,
`flush()`. Source dict schema: see the docstring of `config.py`.
A file locked for a moment is read again (about 1 s); a damaged one is kept as
`<name>.<stamp>.bad`. A config.json that stays unreadable is never overwritten (`read_only`,
`save()` writes nothing); a state.json is replaced only after it was copied to .bad.
`load_error` says what happened (the user interface warns at start).

### 5.5 SeedLink client — `core/seedlink_client.py`
`SeedLinkClient(Link)`, `kind = "seedlink"`. SeedLink 3 protocol: `HELLO` (2 lines), then for each
configured station `STATION sta net`, one `SELECT x` per selector, `DATA [seq [begin]]`
(multi-station; resume with **last received seq + 1** in hex from `State.get_seq` plus the end
time of that record from `State.get_seq_time`, as libslink does, so the server backfills what
was missed while SeisZone was closed or the VPN was down - also when its numbers no longer
match; a server that refuses it gets `DATA seq`, then plain `DATA`), `END`; then
read 520-byte packets `SL` + 6 hex digits + 512-byte record (also handle `SLINFO` packets and
servers that answer `ERROR`: retry that station without the sequence number). If `stations` is
empty use uni-station mode (`SELECT`s then `DATA`). Keep-alive: send `INFO ID` after 60 s
without data; reconnect after 180 s without any byte. Save the last seq per station with
`State.set_seq` (throttled by State). Every record goes through `Link.feed`. Never raises.
Missed-data fetch (rewritten in 2.7.6), task `_older_data` beside every connection:
* What: `State["seedlink_gaps"]["<source>|<station>"]` = `[[begin, end|None], ...]` (None = up to the
  live data; a single number, the form of 2.7.5 and older, = one open piece). Pieces lose what the hub
  holds already. Once per start, the holes of the last day common to all channels of a station are added
  (in at most 8 pieces). A channel that is new here while its station is not (looked for every `NEW_LOOK` s,
  as its first record may come late) gets its last day alone: key `<source>|NET.STA.LOC.CHA`, fetched
  after the stations with a `SELECT` of its own (`_new_channels`).
* How: waits up to `LIVE_WAIT` (20 s) for the first live record, then rounds of `NEWEST_FIRST` (15 min,
  1 h, 4 h, then the rest), newest first, each over one second connection with `TIME`. A round ends at
  the first packet the live connection has had too, or when all channels are past the piece's end.
  Records are parsed without decoding, those held already dropped, the rest decoded together.
* A lost or stuck connection is no end: the round goes on from where it was after `BACKFILL_RETRY`;
  after `TRIES` rounds without anything new it waits `TRY_LATER`.
* A server that filled its own gaps later (another SeismoVerse) holds older data behind newer ones: what is
  still missing after the last round is read once more in one go, up to the live data (`_read_through`). Not
  for Güralp units (they send in order and have the card), and not for a time before the oldest data an
  ordinary server sent. It ends when done, or after `TRIES` connections that sent nothing new; a connection
  that failed at once does not count. After an outage the newest piece comes before it.
* `TIME` refused: `INFO STATIONS`/`STREAMS` gives `begin_seq`, asked for with `DATA <begin_seq>`.
* Uni-station mode (no station list) is live first and fetched the same way.
* A fetch also ends as soon as the live connection has received a record the fetch took itself: a server may
  send every new packet to the fetch first, so that none is ever held already (2.7.7).
* Afterwards a Güralp unit's memory card (5.5a).

### 5.5a Memory card of an instrument — `core/card_fill.py` (2.7.6)
`CardFill(link, seconds)`, `await run()` (as long as the link is connected; ends when the unit has no
Storage page). `GET /tab9.html` once -> `recorded_channels(page)`; `candidates(sid, listed)`: the very
name, else same NET.STA + channel and the same first character of the location. Then, for the newest
hole of all channels of the link (`hub.holes`): `GET /data?channel=<tap>&from=<s>&to=<s>` (the maker's
published way to download recorded data). One request at a time per host, `MAX_PARALLEL` hosts, pieces
by age (`PIECES`), shorter after a failure. What the card did not have is asked for again after
`RETRY`; looks for new holes every `LOOK_AGAIN` s. Records are renamed to the live channel; partly
held ones are cut (`only_missing`); another sample rate is never used. Only GET requests, never a
page's button.

### 5.6 SeedLink server — `core/seedlink_server.py`
`SeedLinkServer(hub, organization="SeisZone")`, `async handle(reader, writer)`, `.clients`
(count), `.peers` (list of dict peer/since/stations/packets). Commands: HELLO, CAT, BATCH,
STATION, SELECT (with `!` negation, `?`/`*` wildcards, LLCCC / CCC / LL forms, `.D` type),
DATA, FETCH, TIME, END, INFO ID|CAPABILITIES|STATIONS|STREAMS|CONNECTIONS, BYE. Data packets
`b"SL%06X" % seq + rec.raw` (512-byte records only; records of another length are re-encoded
to 512 with `encode_records`; a record that cannot be is skipped). `DATA n` starts at packet n
(the standard meaning) when held (a begin time then does not count); n = the next packet or
later: live; any other n (older than the ring, or a number of an earlier run) from the oldest
held packet (ending after the begin time, if given) - resending is harmless, live would lose
data. `TIME` from the oldest held packet matching the time. Commands end in CR, LF or CR LF
(libslink / ObsPy send a bare CR). A client silent for 300 s while negotiating is closed; TCP
keep-alive is on.
INFO XML like a standard server (`<seedlink software="SeisZone v1.0.0" organization=...>`,
`<station name network description begin_seq end_seq>` with `<stream location seedname type
begin_time end_time>`), packed into `SLINFO *`/`SLINFO  ` 520-byte packets. Station
descriptions come from `hub.descriptions`.

### 5.7 Gecko receiver and Gecko link — `core/gecko.py`
`GeckoReceiver(hub, rename=None)`, `async handle(reader, writer)`, `.links` {peer: status dict
peer/serial/station/sitename/records/bytes/since}. Native Gecko telemetry framing exactly as
the old `gecko_seedlink_bridge.GeckoReceiver` (frame `0x55 type len src dst time seq payload
xor32`, hub hello 0xFB, hello reply 0xFD, ack 0xFF, text 0x8A `sampling 1` / `? "sitename"`,
miniSEED 0x88; ack at start then every 3 packets or 1 s; close after 120 s silence). Records go
to `hub.add_record(rec, "gecko:<serial>")`. Optional rename table {serial: {net, sta, loc}}.
`hub.descriptions["NET.STA"] = "<sitename> - Kelunji Gecko <serial>"`.
`talk(reader, writer, st, add, called, skip)` is the conversation itself, used for both directions.
A Gecko this PC calls (2.7.7; its USR-W610 is a TCP Server): `GeckoLink(Link)`, `kind = "gecko"`, one per
source, records under the source's own id. It says exactly what the receiver says; no answer within
`FIRST_ANSWER` = 30 s, a hub's words or a closed line end the connection with a reason in plain words, and
it calls again. `src["gecko"]` = {serial, net, sta, loc, desc} (the recorder's OWN names) + `skip` [[loc, cha]]
(channels the user did not tick; everything else is used, also what comes later). `status()` adds serial,
station, sitename and `note`.
Names: ONE table for both directions, `config["gecko"]["rename"]` by serial, held by the GeckoReceiver;
`Engine.name_gecko(serial, names)` changes one entry. `note(st)`: another connected recorder has the same
station name (their data would be one station; warned once in the log); GeckoLink also: another serial than
the one added answers. `name_holder(config, status, net, sta, serial, skip)`: who uses a name already
(Add source, `--add`). Not proven with a real Gecko yet: that it answers a call the same way.

### 5.8 GCF link — `core/gcf_link.py`
`GcfLink(Link)`, `kind = "gcf-udp" | "gcf-tcp"` from `src["kind"]`. UDP: GCFPING, GCFSEND:B,
refresh GCFSEND:B every 20 s, restart after 60 s without blocks, GCFSTOP (twice) when stopping.
TCP: BTP/raw stream with acknowledgements. Each data block -> 512-byte Steim2 records with
`src["gcf"]["net"/"sta"]` and `src["gcf"]["map"]` {gcf stream id: [loc, cha]} (fallback
`gcf.default_seed_name` only when the map is empty: a non-empty map is the user's selection and
other streams are not used), duplicates dropped (key: system id, stream id, start), then
`Link.feed`. One digitiser per source: `src["gcf"]["system_id"]` (older configs: the probe's,
else the first seen); blocks of other system ids are dropped. Status blocks logged; in a bare
TCP stream only plausible (printable) status blocks are believed, and a block cut by a read
boundary waits for its rest.
Earlier data (2.7.6), task `_older_data` beside every connection: servers whose datagrams have the
version-40 trailer are asked for older blocks by number (TCP, same port: `0xFE` -> oldest number, `0xFF` +
2-byte number -> the block or `FF FF FF FF`; the maker's DM24 MkIII manual 8.2.3), newest first, as far as
something of the last day is missing, and for the numbers lost on the way; a damaged block costs only itself.
The TCP form for version 45
(what the user's units send) is not published: not asked. Then the memory card (5.5a).

### 5.9 Probe — `core/probe.py`
Port of `instrument_probe.py` of the earlier Gecko add-on project (read-only detection: SeedLink HELLO/INFO,
GCF UDP/TCP sample, Güralp web page status/data-stream/StationXML), without any third-party
viewer names. Adds `Instrument.to_source(selected=None) -> dict` (a valid config source:
seedlink -> `stations` with selectors from `selectors_for`; gcf -> `gcf` net/sta/desc/map/system_id;
several digitisers on one port: the one the web page names, else the one with most blocks; gecko ->
`gecko`, see 5.7). `gecko_sample(host, port)`: port 58772 is Gecko only, 8899 (a W610 from the factory)
Gecko first, other ports after the first SeedLink try; it never acknowledges a record, so nothing is lost
by looking. Also
`Instrument.summary_lines()` for the dialog. `probe(text, log, prefer_direct=True, need_xml=None)`.

### 5.10 StationXML — `core/stationxml.py`
`ResponseStore(folder=paths.stationxml_dir())`: `save(net, sta, data: bytes) -> path`,
`path(net, sta)`, `has(net, sta)`, `load(net, sta) -> summary dict | None`,
`sensitivity(sid, t=None) -> (value, input_units) | None` (InstrumentSensitivity of the channel
epoch covering t), `channels(net, sta)`. ElementTree only (no ObsPy).

### 5.11 Recorder — `core/recorder.py`
`RecordingManager(hub, state, folder_default)`, registered as hub listener (`on_record`).
`start(name, folder, sids=None (all channels, also new ones) | [sid...], file_minutes=60,
layout="channel"|"station") -> id`, `stop(id)`, `sessions() -> [dict id name folder sids
file_minutes layout started stopped state files bytes last_write last_error]`,
`flush()`, `close()`, `disk_status(folder) -> (free_bytes, warning_text|None)`.
Files: `<folder>/<YYYY>/<MM>/<DD>/<project>/<HH>/<NET.STA.LOC.CHA>_<YYYYMMDD>_<HHMM>_<HHMM>.mseed` (layout
channel) or `<NET.STA>_<...>.mseed` (layout station), folders since 2.7.8: the UTC day and hour the period begins in,
`<project>` = `project_folder(site, station)`: the site name (`hub.descriptions`, without "Kelunji Gecko <serial>"),
made a valid Windows name of at most `PROJECT_MAX` = 50 characters, or NET.STA. A station's files of one hour stay in one
project folder (`_project`: the one that has files of it already, else the name of now). 2.7.7 and older:
`<folder>/<NET.STA>/<YYYY-MM-DD>/` (`file_path`, still the form of the SeedLink server's disk buffer), still read, and
a period begun there goes on there. Reading: `recording_files(folder, station, t0, t1)` lists both forms
(`hour_files`, `old_day_files`), used by the export and the viewers. The names: date, start and end of the period, UTC,
the last of a day ending at 2400 (1.8; 1.7 and older: `<code>__<YYYYMMDDTHHMMSSZ>.mseed`, still
read, and a period begun under that name goes on in that file); the period (15/30/60 min, aligned to the
clock, UTC) is chosen by each record's start time; the raw record bytes are appended unchanged
(lossless, backfilled records go into the right older file). Each recording writes
`<folder>/recording_log.txt` (start, stop, new files, gaps per channel, links lost/back).
Active recordings are kept in `State["recordings"]` and continue after a restart of SeisZone.
A file that existed before this run first appends to it is read once: records already in it
are not appended again (the SeedLink resume after a crash). Records that cannot be written wait
in memory (64 MB, O(1) per record); those still unwritten at close are reported (log and
recording_log.txt, with their time span) and the channel end is set back, so the hole is logged
as a GAP. Nothing is ever deleted. Disk-space warning below 5 GB or 5 %.

### 5.12 Export — `core/export.py`
`export_window(sids, t0, t1, outdir, mode="separate"|"combined", folders=[recording folders],
hub=None, log=print) -> (written_paths, report_text)`: collects records of each channel in
[t0, t1) from recording folders (files found by name/date) and, for what is missing, from the
hub's live buffer (re-encoded), merges, trims exactly, writes Steim2 512-byte miniSEED plus
`export_info__<stamp>.txt` (samples, expected, gaps per channel). Files are found by their
period stamp up to 2 h before t0, further back for low sample rates (period + one record).
`recorded_sids(folders, t0, t1)`: channel ids the recording folders hold for a window (the
export dialog offers them, so an offline station can be exported). The dialog's window is
whole seconds.

### 5.13 DSP — `core/dsp.py`
`FILTERS` ordered dict name -> label/spec (none, highpass 0.1/1 Hz, lowpass 5/20 Hz, bandpass
0.5-5 / 1-10 / 1-20 Hz); `apply(y, rate, name, demean=True) -> ndarray` (scipy sosfiltfilt,
stable for short arrays: pad / fall back to demean); `envelope(t0, rate, y, max_points) ->
(x, y)` min/max decimation for plotting; `spectrum(y, rate) -> (freq, amplitude)` (Welch);
`stats(y)` min/max/mean/rms.
Filter specs (1.1.0): `{"hp", "hp_order", "lp", "lp_order"}` (Hz or None, orders 1-8) or
`{"default": True}`; `normalize_spec`, `spec_of(name)`, `make_spec`, `default_band(rate)` (0.1-0.9
x Nyquist; 10-30 s period at 1-2 sps), `resolve(spec, rate)`, `describe(spec)`,
`design(hp, hpo, lp, lpo, rate)` (cascaded Butterworth sections, cached), `apply_spec(y, rate,
spec, demean)`, `pre_roll(spec, rate)`, `response(spec, rate, freqs)` (dB as applied: |H|² of
the forwards-backwards filter), `spectrogram(y, rate, bins, max_columns)` (Hann STFT power).
`settle_samples(spec, rate)` (after 1.4.0): samples until the slowest pole has decayed to
`SETTLE_LEVEL` (1e-10) - how far an edge of the data still changes the filtered output; 0 for
no filter / gain only, None if unknown.

### 5.13b Incremental live traces — `ui/trace_cache.py` (after 1.4.0)
`TraceCache` per plotted channel (`_Trace.cache`, cleared by `reset`): `begin(spec)` (another
spec clears it), `piece(start, rate, y, spec) -> (filtered, handle)` per hub segment (same
values as `apply_spec(y, rate, spec, demean=False)`; only `[end - settle, new end)` is
refiltered, from `end - 2 settle`; full computation on another grid / earlier start / earlier
end / changed samples / NaN / slow filter), `envelope(handle, i_clip, y, size) -> (x, y)` (min/
max bins of `size` samples on the run's fixed grid, unchanged bins reused), `end()`.
`aligned_envelope`, `bin_size(rate, span, width)` (one bin per pixel). History segments from the
recordings are not cached. A live view moves only by whole pixels (`LIVE_STEP_PX`).
Proven in tests/test_trace_cache.py (< 1e-7 against one filter over all the data).

### 5.13a Analysis — `core/analysis.py` (1.4.0)
Pure numpy/scipy, no Qt. Inputs are arrays in physical units unless said.
`integrate(y, rate)`; `measures(acc, rate) -> dict` (pga, pgv, pgd, rms, arias, cav, duration
5-95 %, predominant period); `default_periods()`; `response_spectrum(acc, rate, periods, damping)
-> (sd, psv, psa)` (frequency-domain single-degree-of-freedom oscillator);
`equivalent_acceleration(counts, volts_per_count, resistor, coil)` (calibration counts -> m/s² on
the mass); `sine_fit(y, rate)`, `sine_calibration(out, cal, rate)` (frequency, amplitude ratio,
phase); `transfer_function(out, cal, rate) -> (f, h, coherence)` (Welch / cross spectra);
`find_steps`, `step_response`, `step_gain` (accelerometer: settled gain), `fit_velocity_step`
(seismometer: natural period and damping, free start time).
Windows in `ui/analysis_dialogs.py`: `StrongMotionDialog(view, sids, t0, t1, sid, parent)` and
`CalibrationCheckDialog(view, sids, t0, t1, kind, ref_sid, parent)` with kind sine / step / noise;
opened by `ViewerWindow.open_analysis(kind, t0, t1, sid, sids)` from the selection menu. The calibration
values (µV per count, resistor, coil constant) are kept per station in config `caltool`.

### 5.14 Engine — `core/engine.py`
`Engine(config, state=None, hub=None)`; `start()` (thread "seiszone-engine" with its own asyncio
loop; opens SeedLink server and Gecko listeners — a port that is busy is reported, not fatal;
starts one task per enabled source), `stop(timeout=5)`; thread-safe:
`add_source(src) -> src` (validated, saved, started), `remove_source(id)`,
`update_source(src)`, `set_enabled(id, bool)`, `reconnect(id)`, `name_gecko(serial, names)`, `apply_settings()` (restart
listeners after a settings change), `call_soon(fn, *args)`, `status() -> {"sources": {id:
link.status()}, "gecko": {"ports", "listening", "error", "owner", "owner_pid", "links": [...]},
"server": {"port", "listening", "error", "owner", "owner_pid", "clients", "peers"}, "started"}`.
A listener whose port is in use gets `owner` "old-service" (the old Gecko SeedLink service,
error text `port N is used by the old Gecko SeedLink service`) or "other" (`port N is in use
by another program`; the log line adds the process id), else `owner` / `owner_pid` are None
(`ports.describe_owner`, see 5.16). Busy ports are tried again every `LISTEN_RETRY` = 3 s, so
a freed port is taken within a few seconds. Attributes `hub`, `config`, `state`,
`recorder` (RecordingManager), `responses` (ResponseStore). Logging to logger "seiszone".
The SeedLink server's packet numbers continue across runs: `State["server_seq"]` is saved every
second and at stop; at start `hub.seq = saved + 100000` (the packets numbered after the last
save). A busy-port retry uses the settings the listeners were opened with (only
`apply_settings` takes new ones). `cli --engine` / `--add` with the user's own config hold the
single-instance mutex (`seiszone/single_instance.py`) and stop with exit code 3 while SeisZone
runs; `--engine` with a missing `--config` file: exit code 2; a failed engine: exit code 1.

### 5.15 User interface — `ui/`
`ui.app.main(argv)`: QApplication (Fusion style + `theme.apply(app)`), single instance (named
mutex `Local\SeisZone.SingleInstance`; a second start brings the running window forward via a
local socket `SeisZone.Activate`), creates Config, State, Engine, MainWindow, tray icon
(Show / Start-stop recording / Quit); closing the window hides to tray if enabled; Quit stops
the engine cleanly (it waits for an export that is still writing, after asking, and up to 5 s
for a detection). `--minimized` starts in the tray. "Start with Windows" writes
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\SeisZone` (from source: pythonw with
run_seiszone.py); at start the value is only rewritten when missing or its program no longer
exists, so a source or build-folder run never takes over the installed SeisZone's entry.

`MainWindow(engine, config)` (1.1.0): toolbar (Add source +, Remove, Reconnect, Open viewer,
Record, Export, Settings, About), left dock `SourcesPanel`, centre `ChannelsPanel`, bottom dock
`LogPanel`, Window menu (new viewer, the open viewers, close all), status bar (sources
receiving, Gecko links, SeedLink server clients, recording state, free disk, PC clock vs UTC). Timers: viewers
250 ms, tables 1 s. Window geometry and dock state (`saveState(LAYOUT_VERSION = 2)`) saved in
`config["ui"]`. The waveforms are only in viewer windows: `open_viewer(sids=None, state=None)`
(default: the ticked channels in table order, else the selected rows) makes a parentless
`ViewerWindow` (own taskbar button); `viewers` list; `add_to_viewer(sids, n)`;
`save_viewers()` -> `config["viewers"]` (each `ViewerWindow.state()`), 0.5 s after a change and
at `prepare_quit()` (which closes them with `quitting=True`, so they stay saved); a viewer the
user closes is dropped; `restore_viewers()` once, at the first show (a start in the tray opens
them when the window is first shown). The Channels table's "View" ticks are kept in
`config["view"]["channels"]`; the panel has no Open viewer button (2026-11-21: the toolbar's
opens the ticked channels); its `open_viewer()` / double-click / "Open in a new viewer" emit
`viewRequested`, "Add to viewer" `addRequested(sids, n)`; rows drag as `CHANNEL_MIME`. The
Sources panel's "Open in a viewer" opens one. `open_record_dialog(sids, only=False)`: the
Recordings window is parentless with minimize / maximize buttons (shown non-modal) and a
vertical `QSplitter` between the recordings list and the scrolling "New recording" form; size
and divider in `config["ui"]["record_geometry" / "record_splitter"]`; `select_channels(sids)`.

`ViewerWindow(engine, config, state=None, host=None)`: menu bar (Channels, View, Filter,
Tools, Window, Help), the `WaveformView` with its bar, status bar with the mouse readout,
`state()` = view state + `title` + `geometry`, signals `closedByUser`, `stateChanged`. Right-click
menu in two parts (channel: Colour C, Scale S, Scale others to match Ctrl+S, Details D, Filter
submenu, Offset submenu, Locked offset, Spectrogram P, contrast, Calibration, Remove Del; window:
Background, Lane lines L, Overlay O, Spectrogram size, All spectrograms Ctrl+P, Sort by,
Channels, Label, Clear Ctrl+Del, No caption F11, Duplicate Ctrl+D, Spectrum / Export / Record /
Picture). Selection (1.6.0): Shift+drag = the rows from the start row to the row under the mouse,
Ctrl+drag = exactly two rows in the order picked (`WaveformView._on_drag`, `selected_channels()`,
`clear_selection()`; drawn behind the traces, hatched over a gap, kept while the menu is open).
Selection menu (`ViewerWindow.build_selection_menu(t0, t1, sid, sids)`): Save, Zoom In, Save on
selection (per viewer, state `save_on_selection`), Spectrum, PSD acc / vel, Peaks, Relative
Orientation, Strong motion, Sinewave / Step / Broadband Noise Calibration, External tools
(`ui/external_tools.py`, config "tools"), use as noise / signal in the filter design - all on the
selected channels (`_pick`; orientation / calibration add their stations' other channels,
`_with_station`; a Ctrl pair = calibration signal, then sensor output). Keys: Up/Down amplitude, Left/Right window, Ctrl+Left/Right scroll, Home, 1,
Ctrl+1, Pause/Space, F, Ctrl+F, N, Z, +/-, Ctrl +/-, F5, Ctrl+Shift+P print, Ctrl+W close.

The label column (2.7.8): `panel_width()` / `set_panel_width(px)`, state `panel`, `PANEL_MIN` 40 - `PANEL_MAX` 240 px,
shown at most a third of the window (`_panel_shown`). Its right edge (`PANEL_GRIP` px each side) is dragged with the
left button, double-click = `PANEL_WIDTH` 86; `_panel_mouse` takes those events before the plots do.

`WaveformView(engine, config, parent=None, state=None)` settings: window (`WINDOWS` 10 s - 60
min), `filter_on` / `filter` (a `filter_dialog.filter_catalogue` key: "default", the FILTERS
names, "saved:<name>", "custom" with `custom` spec), units counts / physical / physical_g
(acceleration in g), scale auto / common (per instrument: NET.STA.LOC + band/instrument code, `waveform_view.instrument`) /
common_all (one range for all) / fixed + `fixed` / pixel (1.7.0: `cpp` units per pixel of row
height, a power of two, None = fitted from the data; range = cpp x row height / the trace's
factor; Up/Down halve/double it, Home fits it; `scale_others_to_match` sets each other channel's
factor = ref factor x ref range / its range and fits cpp to the reference), `demean`, `gain` (x2
steps, 1/64 - 4096), `lanes`, `overlay`, `clean` (no row axes/captions/frames/gaps), `overlap`
(rows do not clip their traces), `background`, `spec_size` (32-256), per channel `traces[sid]` =
`TRACE_DEFAULTS` keys that differ: color, scale, filter (None = window's, "off", a key,
"custom") + custom, offset (None = follow demean, else counts subtracted), locked, spectrogram,
contrast. Grid rows per channel: 3i trace, 3i+1 spectrogram, 3i+2 time axis / gap. A trace is
filtered (`apply_spec`, no demean), its mean (`mean_pre`, what Null fixes) taken from the full
data; offset and units are applied to the decimated points only. Physical units: config
`calibration[sid]` first, then StationXML. Wheel: amplitude; Shift: window; Ctrl: scroll (pauses).

`WaveformView`, Live: the right edge is "now minus the smallest arrival lag seen in the last
`LAG_MEMORY` = 60 s" (follows the data, not the PC clock; lags over `LAG_LIMIT` = 300 s and
backfill faster than real time are ignored; a growing lag grows at most `LAG_GROWTH` = 0.5 s/s so
the edge never steps back; a changed channel set takes its first lag at once). The wheel zooms
the amplitude and Shift+wheel steps the window length (both stay Live); Ctrl+wheel and a drag
pause. Paused is an
amber "Paused – back to live" button and returns to Live after `AUTO_LIVE` = 120 s without mouse
use on the plots. The view always starts Live.

Panels read only `engine.status()`, `engine.hub.stats_snapshot()`, `engine.hub.window()`,
`engine.recorder.sessions()` and change things only through Engine/RecordingManager methods
(the one exception: `SourcesPanel.free_ports()` calls `ports.stop_old_service()`).

1.2.0: `ExternalCloseFilter` (ui/app.py) tells an outside close from the user's by how Qt sees the
WM_CLOSE: a POSTED one (taskkill, the installer) reaches native filters twice in a row (queue,
then window procedure) -> SeisZone ends; a SENT one (title-bar X, Alt+F4 - Windows sends it
straight to the window procedure, as it does the SC_CLOSE before it, which filters never see) is
seen once -> only that window closes. `config["ui"]["reopen_viewers"]` (default False). Viewers:
`_LanePanel` per row (grid column 0: station or channel label, LOC.CHA, units; colour by component
`theme.trace_color(i, sid)`), the time scale `pps` (pixels per second, `PPS_STEPS`, window = plot
width / pps, `MIN_WINDOW` 2 s to `MAX_WINDOW` one day; a mouse zoom sets the scale), the tool bar
is a QToolBar (overflow instead of a minimum width), per-channel `label`. Long windows (>=
`SUMMARY_PX` 2 s per pixel): the part older than the live buffer is drawn from per-second
summaries (`core/history.py`: hub `Summary` of the last day, saved to `view_history.npz` beside the
config every 30 minutes and at engine stop, loaded at start; `RecordedData` reads the recording folders in a
background thread - full-resolution segments for short windows, per-hour filtered summaries for
long ones; `generation` tells the viewer to recompute). `mseed.decode_many` decodes whole files
with numpy. SeedLink client: no resume number yet -> live first, and its last day beside it (5.5). Probe: IP only -> SeedLink (3 HELLO tries), GCF 1567 only when no SeedLink answers; IP:18000
-> SeedLink only; IP:1567 -> GCF only, never switched. Filter specs have an optional `gain` (dB);
the design dialog's graph takes left / right button clicks and drags (`_DesignBox`).

`SourcesPanel`: when `status()["gecko"|"server"]["owner"] == "old-service"` the rows show the
reason, a bar above the tree and the rows' context menu offer "Free the port – stop the old
Gecko SeedLink service" (`free_ports()`); the first time per run that the Gecko port is held
by it while the window is on screen (not in the tray), one non-blocking question ("Your Gecko recorder is connected to the old Gecko SeedLink
service, not SeisZone. ..." [Stop old service] [Not now]). After a successful launch the rows
show "Waiting for the port…" until the engine listens on them, also while the port is still busy
a moment after the old service let go (at most `FREE_WAIT` = 60 s, then the
error and the button come back).

### 5.17 UTC clock — `core/utc_clock.py` (after 1.4.0)
`request(t1)`, `parse_reply(data, sent, t4) -> (offset, delay)` (raises ValueError: wrong mode,
kiss-o'-death, unsynchronised, not our request), `query(host, port, samples, timeout)` (the
shortest round trip of `samples`, <= MAX_DELAY 2 s). `UtcClock(servers, port, every=900,
retry=120, timeout=2)`: `now()`, `status() -> {state: unchecked|ok|failed|off, offset, server,
delay, checked, error}`, `check()`, `start(servers)` (background thread, idempotent; a PC clock
step > 2 s re-checks at once), `turn_off()`, `stop()`. Module: `clock`, `now()`, `describe(offset)`.
Engine.start() starts it unless config "time".check is false or SEISZONE_TIME_CHECK=off;
Engine.status()["clock"] = clock.status(); the main window status bar shows it (`clock_status`).

### 5.18 Activation — `licence.py`, `ui/licence_dialog.py` (2.7.5)
Only for editions with `Edition.activation`. No Qt in `licence.py`. `pc_code(pc=None) -> "SV-XXXXXX-XXXXXX-XXXXXX"`
(motherboard, Windows, built-in network card; each a 30-bit hash; `000000` = not told; at least 2 of 3 needed).
`read(text, keys) -> Licence(pc_code, issued, expires|None)` checks a Keygen machine file (`base64+ed25519`, signed
text `machine/<enc>`); `check(text, keys, pc, now)` also wants 2 of 3 parts of this PC and no past end date (the
PC clock matters only with an end date). `install(path)` checks and keeps a copy as `activation.lic` beside
config.json; `installed()`, `problem() -> "" | why not`, `days_left`, `describe`. Every refusal is a `LicenceError`
with text for the user. `ui.app.main` calls `ensure_activated()` before the engine is made; `core/cli.py` answers 4
for --engine / --probe / --add. Never checked while the program runs. `PUBLIC_KEYS`: one key per Keygen server whose
files are accepted; adding one keeps the older files valid.

### 5.19 Editions, copyright, licences — `edition.py`, `ui/main_window.py`, `installer/build.py` (2.7.5)
`Edition(key, owner, emails, setup_suffix, activation)` (`emails`: a tuple, one About line each); `current()`, `setup_asset(e)`, `version_line(e)`.
`copyright_line(e)` ("Copyright © 2026 <owner>. All rights reserved.") and `copyright_terms(e)` are "" without an
owner, so the main edition shows no copyright and no names. Used by AboutDialog (`notice`), `build.write_version_file(e)`
(LegalCopyright of the exe), `build.installer(e)` (`/DCopyright` → AppCopyright, VersionInfoCopyright) and the manual.
**The copyright is not registered: no text says that it is** (tests check the word). Beside a copyright notice the
LGPL (4c) wants Qt's own, and the way to its licence: About has both. `build.write_licences()` makes
`docs/open_source_licences.txt` (Qt with LGPL + GPL, Python, OpenSSL, `LICENSED_PACKAGES`); Help > Open-source
licences opens it (`licences_path()`, None in a source run). A new package in the program = its name in
`LICENSED_PACKAGES`. `build.drop_gpl_only_parts()` takes out Qt Virtual Keyboard (GPL only, unused) and stops the build
when another GPL-only Qt module is packed.

### 5.16 Ports — `core/ports.py`
Windows only (ctypes, no extra package); elsewhere every call is a no-op (None / [] / False).
Read-only: `listeners() -> [(port, pid)]` (GetExtendedTcpTable, TCP_TABLE_OWNER_PID_LISTENER,
IPv4 + IPv6; `parse_tcp_table(buf, family)` decodes it), `port_owner(port) -> pid | None`,
`service_pid(name) -> pid | None` (OpenSCManager connect + OpenService query-status +
QueryServiceStatusEx), `OLD_SERVICE = "GeckoSeedLink"`, `describe_owner(port) ->
("old-service", pid) | ("other", pid) | (None, None)`. `stop_old_service() -> bool`: one
ShellExecuteW "runas" of `System32\cmd.exe /c sc stop GeckoSeedLink & sc config GeckoSeedLink
start= disabled` (hidden); True when launched, False when the user said No (ERROR_CANCELLED)
or it failed. A clean stop is not a failure, so the service's restart-on-failure actions do
not start it again; it is never deleted. Program or process names are never looked up or
shown. The installer has the same step as task `stopoldservice` (on by default, offered only
when `HKLM\SYSTEM\CurrentControlSet\Services\GeckoSeedLink` exists; `sc.exe stop`, then
`sc.exe config ... start= disabled` in ssPostInstall).

## 6. Testing

* `python -m pytest tests -q` — unit tests per module (real captured data, local fake servers).
* End-to-end: hub + SeisZone SeedLink server + SeisZone SeedLink client in one process.
* UI smoke test offscreen (`QT_QPA_PLATFORM=offscreen`): window with synthetic data, screenshot.
* Live, read-only: `python -m seiszone --engine --probe 10.8.0.182:18000` and a 60 s receive.

## 7. Build

```
python tools/make_icon.py
python installer/build.py          # PyInstaller -> build/dist/SeisZone, then ISCC -> SeisZoneSetup.exe
```
