# SeismoVerse: architecture

Last updated: 2026-12-24 (version 2.7.8)

This is the overview. The exact contract of each module (methods, fields, file formats) is in `plan.md`,
section 5.

## Overview
SeismoVerse has two halves in one process. The **engine** (`src/seiszone/core/`) runs in a background
thread with its own asyncio loop: it connects to instruments, receives their data, records it and serves it
to other computers. The **user interface** (`src/seiszone/ui/`, Qt) runs in the main thread and only looks
at what the engine has. Between them stands the **DataHub**: every record from every source goes into it,
and everything else takes its data from there. The engine also runs without a window (`--engine`).

## How data flows

```mermaid
flowchart LR
  subgraph IN[Sources]
    A[SeedLink servers and instruments<br/>seedlink_client]
    B[Güralp digitisers, GCF<br/>gcf_link]
    C[Gecko recorders, called by this PC<br/>or calling in on TCP 58772<br/>gecko]
    D[Other SeismoVerse PCs sending here<br/>gcf_receiver, seedlink_push]
  end
  A & B & C & D -->|miniSEED records| HUB((DataHub<br/>hub))
  HUB --> REC[Recordings: miniSEED files<br/>recorder]
  HUB --> STO[Packets of the last days on disk<br/>packet_store]
  HUB --> SL[SeedLink server, TCP 18000<br/>seedlink_server, seedlink_push]
  HUB --> GS[GCF server, UDP 1567<br/>gcf_server]
  HUB --> UI[Channel table and viewer windows<br/>ui/]
  HUB --> EXP[Export of a time window<br/>export]
  REC --> UI
  REC --> EXP
  STO --> SL
  STO --> UI
  STO --> EXP
```

1. A source receives data in its own format and turns it into miniSEED records (`core/mseed.py`).
   Beside each connection a background task fetches what is missing of the last day, the newest first: from
   the SeedLink server (`seedlink_client`), a GCF server's numbered blocks (`gcf_link`) and the instrument's
   memory card over its web page (`card_fill`). The hub knows which time of every channel is held
   (`coverage`, saved with the one-day summaries), so only missing data are asked for, also after a restart
   or a power cut.
2. `DataHub.add_record()` drops duplicates, numbers the packet, updates the channel's statistics and live
   buffer, and calls its listeners (the recorder and the GCF server).
3. The recorder appends records byte for byte to files cut at fixed UTC times (15, 30 or 60 minutes), in
   the folders year / month / day / project (the site name) / hour. At a
   custom sample rate the data is filtered and resampled down first (`core/resample.py`).
4. The windows ask the hub for snapshots on timers (4 times a second for the main window). Older times come
   from the recordings, the packet store and a one-day summary per channel (`core/history.py`).

## Threads
| Thread | Does | Rule |
|---|---|---|
| `seiszone-engine` | All links and servers, in one asyncio loop; writes the recordings as records arrive | `add_record()` and the listeners run only here |
| Main (Qt) | All windows | Calls the engine's public methods, which save the setting and pass the work to the loop; reads the hub's snapshot methods |
| `seiszone-recorder` | Every 5 seconds: closes idle files, reports silent stations, checks the disk | Shares the recorder's lock with the engine thread |
| `seiszone-history` | Reads recorded files for the viewers | Starts when a viewer first needs it |
| `seiszone-utc-clock` | Asks the time servers | |
| Short-lived workers | Finding an instrument or another PC, export, update check and download | Report back to the Qt thread, which alone touches the windows |

## Main components
| Component | Where | What it does |
|---|---|---|
| Start | `run_seiszone.py`, `__main__.py`, `ui/app.py` | Log, single-instance check, settings, engine, main window, tray icon, update timer |
| Command line | `core/cli.py` | `--engine`, `--probe`, `--add`, `--list`, `--version` without a window |
| Engine | `core/engine.py` | Owns the thread; starts, stops and restarts every link and server; retries busy ports |
| Hub | `core/hub.py`, `core/coverage.py`, `core/history.py`, `core/packet_store.py` | Live data, statistics, which time is held, one-day summaries, packets on disk |
| Sources | `core/links.py` (base), `seedlink_client.py`, `gcf_link.py`, `gecko.py`, `gcf_receiver.py` | One reconnecting task per source |
| Earlier data | `core/card_fill.py`, and in `seedlink_client.py`, `gcf_link.py` | Fetches the time before the connection and what was lost |
| Formats | `core/mseed.py`, `core/gcf.py`, `core/stationxml.py` | miniSEED 2, GCF blocks, instrument responses |
| Instrument finder | `core/probe.py` | From an IP address and port to a working source |
| Serving | `core/seedlink_server.py`, `seedlink_push.py`, `gcf_server.py`, `peer_find.py` | Data to other programs and other SeismoVerse PCs; finding those PCs |
| Files | `core/recorder.py`, `resample.py`, `export.py` | Recordings and exports |
| Signal processing | `core/dsp.py`, `core/analysis.py` | Filters, spectra, strong-motion measures, calibration checks |
| Main window | `ui/main_window.py`, `sources_panel.py`, `channels_panel.py`, `log_panel.py` | Sources, channels, log |
| Viewer windows | `ui/viewer_window.py`, `waveform_view.py`, `trace_cache.py` | Live traces; the cache filters only what is new |
| Data server window | `ui/server_window.py` | What is sent to and received from other computers |
| Look and size | `ui/theme.py`, `ui/screen_fit.py` | Colours and icons; keeps every window on the screen |
| Updates | `core/updater.py`, `core/ed25519.py`, `ui/update_dialog.py`, `whats_new.py` | Finds, checks and installs a newer version |
| Editions | `edition.py` | The same program built once per edition, each with its own installer; owner, email addresses and copyright text of an edition |
| Activation | `licence.py`, `ui/licence_dialog.py` | PC code and signed activation file, for the editions that ask for it; checked at start, before the engine, offline |

## Network ports
| Port | Direction | Use | At first start |
|---|---|---|---|
| TCP 58772 | in | Gecko recorders | on |
| TCP 18000 | in | Own SeedLink server, and SeedLink sent by another SeismoVerse PC | on |
| UDP 1567 | in | Own GCF server and GCF receiver | off |
| UDP 15670 | in | "Find SeismoVerse PCs" | on |
| Instrument ports, usually 18000, 1567 and 58772 (Gecko) | out | Added sources | when added |
| Instrument web page, TCP 80 | out | Names and StationXML when an instrument is added; earlier data from the memory card of a Güralp unit | when added |
| HTTPS, GitHub only | out | Update check, at most once a day | can be switched off |
| Internet time servers | out | True UTC, to show the delay of the data | on |

**Who may send data here.** Another SeismoVerse PC can ask to send, and the user answers yes or no.
SeedLink is then taken only from the senders the user said yes to. GCF Receive has no such list: while it is
on, data from every computer that reaches the port is used, except from the addresses the user removed.

## Files on the user's PC
| Folder | Holds |
|---|---|
| `%APPDATA%\SeismoVerse` | `config.json` (sources and settings), `state.json` (resume positions), `stationxml\`, `activation.lic` (editions that ask for it) |
| `%LOCALAPPDATA%\SeismoVerse` | `logs\`, `ServerBuffer\` (packets of the last days; older ones are removed) |
| `Documents\SeismoVerse` | `Recordings\` and `Exports\`; the user can choose other folders |

A PC that used the program under its old name keeps its `SeisZone` folders (`paths.py`). `SEISZONE_HOME`
moves everything below one folder; the tests use it.

## Build and update
1. `installer/build.py` draws the icon, then for each edition runs PyInstaller, starts the new program to
   check its version, and compiles the installer with Inno Setup.
2. `installer/publish.py` signs every installer (Ed25519) and uploads them as one GitHub release to the
   installers-only repository.
3. An installed copy finds the release, downloads its own edition's installer from GitHub over HTTPS, and
   checks the SHA-256 and the signature against the public key inside the program before it runs it.

## External dependencies
- **In the program:** Python 3.14, PySide6 6.12, pyqtgraph, numpy, scipy.
- **Tests and build only:** pytest, ObsPy (cross-checks the miniSEED files), PyInstaller, Pillow, Inno Setup 6.
- **Manual only:** Node.js with the `docx` package, reportlab.
- **Services:** GitHub Releases for updates, internet time servers. There is no server of our own.
