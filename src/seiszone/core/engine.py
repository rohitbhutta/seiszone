"""Engine - owns everything that runs in the background (plan.md 5.14):

  * one thread "seiszone-engine" with its own asyncio loop,
  * one Link task per enabled source (SeedLinkClient, GcfLink, GeckoLink), each with its own stop Event,
  * the Gecko listeners (Kelunji Gecko recorders connect IN, config["gecko"]["ports"]; the ones this
    PC calls are sources: GeckoLink),
  * SeisZone's own SeedLink server (config["seedlink_server"]),
  * SeisZone's own GCF server over UDP (config["gcf_server"], off by default, port 1567),
  * the find port (config["find"], UDP 15670, on): answers "who is here?" of other SeismoVerse PCs
    and takes their requests to switch Receive / Send on, which wait in `invites` for the user's
    answer (answer_invite) - nothing is switched on without it (core/peer_find.py),
  * the GCF receiver (config["gcf_client"], off by default): data other computers - another
    SeismoVerse's GCF server - send to this PC, or that this PC asks them for; on the GCF
    server's socket when both use the same port (core/gcf_receiver.py),
  * SeedLink sent to other SeismoVerse PCs (config["seedlink_server"]["clients"], 2.7.0): one
    PushSender per computer opens a TCP connection to its SeedLink port and serves it there
    (core/seedlink_push.py); and SeedLink another PC sends here (config["seedlink_in"]): a
    connection that says "SVPUSH" on the SeedLink server's port becomes a PushedLink (source
    "slin:<ip>") - with the user's Yes, like the GCF Receive,
  * ending a link on either PC ends it on both (2.7.0): removing a computer from a Send list tells
    it (SVBYE) and it drops this PC and its channels; removing a sending computer here
    (remove_peer, Sources > Remove) drops its channels, keeps its data out and tells it, so it
    takes this PC out of its list,
  * the DataHub, the RecordingManager (a hub listener) and the ResponseStore.

Listen / Stop (set_listening, the Sources panel): the Gecko receiver, GCF Receive, SeedLink Receive
and the SeedLink server are switched on and off one by one (saved); stopping a Receive also keeps
the questions of the computers that sent here away for 30 minutes.

The user interface calls the public methods from its own thread. They change config.json at
once (the config is the truth) and then ask the loop to bring the running links in line with
it, so calls in quick succession (disable, enable, edit) always end in the configured state.
A listener port that is busy (another program, an old SeisZone still closing) is shown in
status() with the program that holds it ("owner": the old Gecko SeedLink service or another
program, see core/ports.py) and tried again every LISTEN_RETRY seconds (with the settings the
listeners were opened with: a settings change is applied by apply_settings only), so a port
that becomes free is taken within a few seconds; it never stops the engine.

The SeedLink server's packet numbers continue from the previous run (state "server_seq" or the
newest packet in the disk buffer, plus SEQ_SAFETY_GAP for the packets numbered after the last
save), so a number a downstream client saved is never given to another packet after SeisZone
restarts. The disk buffer (core/packet_store.py, config seedlink_server.buffer_days) keeps the
packets for days: SeedLink clients of this PC backfill from it, and the viewers read its
per-station files like a recording folder.
"""

import asyncio
import errno
import logging
import os
import socket
import threading
import time
import uuid

from .. import VERSION
from .. import config as cfg_mod
from .. import paths
from . import ports, utc_clock
from .history import RecordedData
from .gcf_link import GcfLink
from .gecko import GeckoLink, GeckoReceiver, serial_key
from .hub import DataHub
from .links import CONNECTED, RECEIVING
from .packet_store import PacketStore
from .recorder import RecordingManager
from .seedlink_client import SeedLinkClient
from .gcf import SCREAM_VERSIONS
from . import peer_find, seedlink_push
from .gcf_receiver import SOURCE_PREFIX as GCF_PREFIX
from .gcf_receiver import GcfReceiver
from .gcf_server import DEFAULT_PROTOCOL, GcfServer, client_list, parse_client
from .seedlink_server import SeedLinkServer
from .stationxml import ResponseStore

log = logging.getLogger("seiszone")

LINK_CLASSES = {"seedlink": SeedLinkClient, "gcf-udp": GcfLink, "gcf-tcp": GcfLink, "gecko": GeckoLink}
START_TIMEOUT = 10        # s start() waits for the listeners
LINK_STOP_WAIT = 3        # s a link gets to say goodbye (BYE, GCFSTOP) before it is cancelled
SERVER_CLOSE_WAIT = 2     # s for a listener and its connections to close
TICK = 1.0                # s between housekeeping steps
STATUS_LOG_EVERY = 60.0   # s between one-line status messages in the log
LISTEN_RETRY = 3.0        # s between new tries of a listener port that could not be opened (cheap)
ADDR_IN_USE = {errno.EADDRINUSE, 10048}   # 10048 = WSAEADDRINUSE
ADDR_DENIED = {errno.EACCES, 10013}       # 10013 = WSAEACCES (port excluded / reserved by Windows)
SEQ_SAFETY_GAP = 100000   # server packet numbers skipped at start (numbered after the last save)
SEEDLINK_PORT = 18000     # the usual SeedLink port (of a computer added to the SeedLink Send list)
MAX_SLIN_PER_ADDRESS = 4  # SeismoVerse PCs behind one address that may send SeedLink here at once
LISTEN_SECTIONS = {"gecko": "gecko", "gcf_in": "gcf_client", "seedlink_in": "seedlink_in",
                   "seedlink_server": "seedlink_server"}     # set_listening: what -> config section
STORE_FLUSH_EVERY = 5.0   # s between flushes of the disk buffer
STORE_PURGE_EVERY = 600.0  # s between removals of what is older than the buffer keeps
HISTORY_EVERY = 1800.0    # s between savings of the viewers' last day (for a crash or a power cut)
HISTORY_SHARE = 0.005     # at most this share of the time goes into it (many channels: less often)


def listen_error(port, exc, owner=None):
    """A busy or blocked port in words the user understands (owner: see ports.describe_owner)."""
    if exc.errno in ADDR_IN_USE:
        if owner == "old-service":
            return f"port {port} is used by the old Gecko SeedLink service"
        return f"port {port} is in use by another program"
    if exc.errno in ADDR_DENIED:
        return f"port {port} is blocked (reserved by Windows or another program)"
    return f"port {port} cannot be opened ({getattr(exc, 'strerror', None) or exc})"


def busy_port_owner(port, exc):
    """(owner, pid) of a port whose bind failed: only "address in use" has an owner to look for
    (a read-only query of this PC's listener table, a few milliseconds)."""
    if exc.errno not in ADDR_IN_USE:
        return None, None
    try:
        return ports.describe_owner(port)
    except Exception:  # never let the lookup break the listener retry
        log.debug("owner of port %s not found", port, exc_info=True)
        return None, None


def owner_note(owner, pid):
    """', process id N' for the log line of another program's port (never a program name)."""
    return f", process id {pid}" if owner == "other" and pid else ""


def station_descriptions(src):
    """{"NET.STA": description} configured for a source (shown by the SeedLink server)."""
    out = {}
    for st in src.get("stations") or []:
        if st.get("desc") and st.get("net") and st.get("sta"):
            out[f"{st['net']}.{st['sta']}"] = st["desc"]
    g = src.get("gcf") or {}
    if g.get("desc"):
        out[f"{g.get('net', 'XX')}.{g.get('sta', 'GCF')}"] = g["desc"]
    return out


class _Running:
    """One started link: the Link object, its stop Event and its task."""

    __slots__ = ("link", "stop", "task")

    def __init__(self, link, stop, task):
        self.link, self.stop, self.task = link, stop, task


class Engine:
    def __init__(self, config, state=None, hub=None):
        self.config = config
        self.state = state if state is not None else cfg_mod.State()
        self.hub = hub if hub is not None else DataHub()
        self.hub.set_buffer_seconds(self._buffer_seconds())
        self.store = None             # PacketStore (the SeedLink server's disk buffer) or None
        self._store_cfg = None        # (days, folder) it was opened with
        self._store_error = ""
        self._open_store()
        saved = self.state.get("server_seq")
        last = self.store.last_seq() if self.store is not None else None
        if not self.hub.packets and (isinstance(saved, int) or last is not None):
            base = saved if isinstance(saved, int) else last
            if last is not None and ((last - base) & 0xFFFFFF) < 0x800000:
                base = last               # the disk holds newer packets than the state says
            self.hub.seq = (base + SEQ_SAFETY_GAP) & 0xFFFFFF
        self._saved_seq = None        # hub.seq last written to the state
        self.responses = ResponseStore()
        self.recorder = RecordingManager(self.hub, self.state, self.config.get("recording", "folder"))
        self._recorder_open = True
        self.history = RecordedData(self.recording_folders, self.hub.late_arrival)   # the viewers' look into the recordings
        self.history_path = self._history_path()
        self._history_loaded = False
        self.gecko = GeckoReceiver(self.hub, rename=self.config.get("gecko", "rename") or {})
        self.server = None            # SeedLinkServer while the listener is open
        self.started = None           # wall time of start()
        self._lock = threading.RLock()
        self._thread = None
        self._loop = None
        self._quit = None             # asyncio.Event: set by stop()
        self._ready = threading.Event()
        self._links = {}              # source id -> _Running (engine thread only)
        self._changes = None          # asyncio.Lock: one change of links / listeners at a time
        self._gecko_servers = {}      # configured port -> asyncio.Server
        self._gecko_errors = {}       # configured port -> error text
        self._gecko_owners = {}       # configured port -> (owner, pid) of a busy port
        self._gecko_cfg = None        # (enabled, bind, ports) the listeners were opened with
        self._sl_server = None        # asyncio.Server of the SeedLink server
        self._sl_port = None          # port it really listens on (differs from config for port 0)
        self._sl_error = ""
        self._sl_owner = (None, None)  # (owner, pid) of its port while that is busy
        self._sl_cfg = None           # (enabled, bind, port) it was opened with
        self.gcf_server = None        # GcfServer while its UDP port is open
        self._gs_port = None
        self._gs_error = ""
        self._gs_cfg = None           # (enabled, bind, port, max_rate, protocol) it was opened with
        self.receiver = None          # GcfReceiver while it receives
        self._rx_port = None
        self._rx_error = ""
        self._rx_cfg = None           # (enabled, bind, port, servers) it was opened with
        self.finder = None            # PeerListener on the find port
        self._find_port = None
        self._find_error = ""
        self._find_cfg = None         # (enabled, bind, port) it was opened with
        self.invites = []             # requests of other PCs to switch Receive / Send on, waiting for the user
        self._pushers = {}            # (ip, port) -> PushSender: SeedLink sent to that computer
        self._pushed = {}             # "ip#id" -> PushedLink: SeedLink that computer sends here
        iid = self.state.get("install_id")
        if not (isinstance(iid, str) and peer_find.clean_id(iid)):
            iid = uuid.uuid4().hex[:12]
            self.state.set("install_id", iid)
        self.install_id = peer_find.clean_id(iid)   # tells this SeismoVerse apart behind a shared address
        self._push_srv = None         # SeedLinkServer that serves the connections this PC opens
        self._declined = {}           # (ip, want) -> time the user said No
        self._invite_seq = 0
        self._last_status_log = 0.0
        self._last_retry = 0.0
        self._last_flush = 0.0
        self._last_purge = 0.0
        self._next_history = time.time() + HISTORY_EVERY
        self._saving_history = False
        self._purging = False

    # ================================================================== life cycle
    def start(self):
        """Start the engine thread; returns once the listeners are open (or have failed)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if not self._recorder_open:   # started again after stop(): a fresh recorder
                self.recorder = RecordingManager(self.hub, self.state, self.config.get("recording", "folder"))
                self._recorder_open = True
            if self.store is None or self.store.closed:
                self._store_cfg = None
                self._open_store()
            if not self._history_loaded:
                self._history_loaded = True
                try:
                    n = self.hub.load_history(self.history_path)
                    if n:
                        log.info("viewer history of the last day: %d channel(s)", n)
                except Exception:
                    log.exception("viewer history not loaded")
            self._loop = asyncio.new_event_loop()
            self._quit = asyncio.Event()
            self._ready.clear()
            self.started = time.time()
            self._start_clock()
            self._thread = threading.Thread(target=self._run, name="seiszone-engine", daemon=True)
            self._thread.start()
        if not self._ready.wait(START_TIMEOUT):
            log.error("engine: listeners not ready after %d s", START_TIMEOUT)

    def _start_clock(self):
        """Check the PC clock against internet time servers (utc_clock), unless the settings
        say "time": {"check": false}. It is process-wide and keeps running after stop()."""
        t = self.config.get("time") or {}
        if t.get("check", True) is False:
            utc_clock.clock.turn_off()
        else:
            utc_clock.clock.start(t.get("servers") or None)

    def stop(self, timeout=5):
        """Stop links (GCFSTOP / BYE are sent), close listeners, close the recorder, save the
        state. Safe to call more than once and from any thread except the engine's own; never
        waits longer than about `timeout` seconds for the engine thread."""
        with self._lock:
            thread, loop, quit_ev = self._thread, self._loop, self._quit
            self._thread = None
        if thread is not None:
            try:
                loop.call_soon_threadsafe(quit_ev.set)
            except RuntimeError:  # the loop has already ended
                pass
            thread.join(timeout)
            if thread.is_alive():
                log.warning("engine thread did not end within %s s - continuing the shutdown", timeout)
            else:
                log.info("engine stopped")
        self._save_seq()
        if self._history_loaded and self.hub.summaries:
            try:
                self.hub.save_history(self.history_path)
            except Exception:
                log.exception("viewer history not saved")
        self.history.stop()
        with self._lock:
            if self._recorder_open:
                self._recorder_open = False
                try:
                    self.recorder.close()
                except Exception:
                    log.exception("recorder close failed")
        self.state.flush()

    def recording_folders(self):
        """Where the viewers look for recorded data: the recording folder setting and the
        folder of every recording there has been."""
        folders = [self.config.get("recording", "folder") or paths.recordings_dir()]
        try:
            # not the recordings resampled to a custom rate: the viewers show the instruments' own rates
            folders += [s.get("folder") for s in self.recorder.sessions()
                        if s.get("folder") and (s.get("rates") or {}).get("mode") != "custom"]
        except Exception:
            pass
        if self.store is not None:   # the SeedLink server's disk buffer: every channel, days back
            folders.append(self.store.folder)
        return list(dict.fromkeys(f for f in folders if f))

    # ================================================================== the disk buffer
    def _store_settings(self):
        s = self.config.get("seedlink_server") or {}
        try:
            days = max(0.0, float(s.get("buffer_days", 2)))
        except (TypeError, ValueError):
            days = 2.0
        folder = str(s.get("buffer_folder") or "").strip()
        if not folder:   # the user's own config: LOCALAPPDATA; another one (a trial, a test): beside it
            path = getattr(self.config, "path", None)
            own = paths.config_file()
            if path and os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(own)):
                folder = os.path.join(os.path.dirname(os.path.abspath(path)), "ServerBuffer")
            else:
                folder = paths.server_buffer_dir()
        return days, folder

    def _open_store(self):
        """Open, re-open or close the disk buffer as the settings say (any thread, before the
        engine runs, or the engine thread)."""
        days, folder = self._store_settings()
        if (days, folder) == self._store_cfg and (self.store is not None or days <= 0):
            return
        old = self.store
        if old is not None and old.folder == folder and days > 0 and not old.closed:
            old.days = days               # only the number of days changed
            self._store_cfg = (days, folder)
            log.info("SeedLink server buffer: keeps %g day(s) in %s", days, folder)
            return
        if old is not None:
            self.hub.store = None
            self.store = None
            old.close()
        self._store_cfg = (days, folder)
        self._store_error = ""
        if days <= 0:
            log.info("SeedLink server buffer: off (packets kept in memory only)")
            return
        try:
            self.store = PacketStore(folder, days)
        except OSError as e:
            self._store_error = f"cannot use {folder} ({e.strerror or e})"
            log.warning("SeedLink server buffer: %s - packets kept in memory only", self._store_error)
            return
        self.hub.store = self.store
        st = self.store.status()
        log.info("SeedLink server buffer: %g day(s) in %s (%s)", days, folder,
                 "empty" if st["oldest"] is None else
                 "from " + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(st["oldest"])))

    def _store_status(self):
        days, folder = self._store_cfg or self._store_settings()
        if self.store is None:
            return {"enabled": False, "days": days, "folder": folder, "error": self._store_error,
                    "bytes": None, "oldest": None}
        st = self.store.status()
        st.update({"enabled": True, "error": ""})
        return st

    def _purge_store(self):
        store = self.store
        try:
            if store is not None:
                n = store.purge()
                if n:
                    log.info("SeedLink server buffer: %d file(s) older than %g day(s) removed", n, store.days)
        except Exception:
            log.exception("SeedLink server buffer: clean-up failed")
        finally:
            self._purging = False

    def _save_history(self):
        t = time.monotonic()
        try:
            self.hub.save_history(self.history_path)
        except Exception:
            log.exception("viewer history not saved")
        finally:
            took = time.monotonic() - t
            self._next_history = time.time() + max(HISTORY_EVERY, took / HISTORY_SHARE)
            self._saving_history = False

    def _history_path(self):
        """The user's own config: LOCALAPPDATA\\SeisZone\\view_history.npz; another config file
        (a field trial, a test): beside it, so it never touches the user's."""
        path = getattr(self.config, "path", None)
        own = paths.config_file()
        if path and os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(own)):
            return os.path.join(os.path.dirname(os.path.abspath(path)), "view_history.npz")
        return os.path.join(paths.local_dir(), "view_history.npz")

    @property
    def running(self):
        t = self._thread
        return t is not None and t.is_alive()

    def _run(self):
        loop = self._loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        except Exception:
            log.exception("engine failed")
        finally:
            self._ready.set()
            try:
                self._cancel_leftovers(loop)
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    @staticmethod
    def _cancel_leftovers(loop):
        tasks = [t for t in asyncio.all_tasks(loop) if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            loop.run_until_complete(asyncio.wait(tasks, timeout=SERVER_CLOSE_WAIT))

    async def _main(self):
        self._changes = asyncio.Lock()
        try:
            async with self._changes:
                await self._open_gecko()
                await self._open_server()
                await self._open_gcf_server()
                await self._open_receiver()
                await self._open_finder()
                await self._sync_pushes()
                for src in self.config.sources():
                    self.hub.descriptions.update(station_descriptions(src))
                    if src.get("enabled", True):
                        self._start_link(src)
            n = sum(1 for s in self.config.sources() if s.get("enabled", True))
            log.info("engine started: %d source(s), Gecko %s, SeedLink server %s, GCF server %s, GCF receiver %s",
                     n, self._gecko_text(), self._server_text(), self._gcf_server_text(), self._receiver_text())
            self._last_status_log = self._last_retry = time.time()
        finally:
            self._ready.set()
        house = asyncio.ensure_future(self._housekeeping())
        try:
            await self._quit.wait()
        finally:
            house.cancel()
            async with self._changes:
                await self._shutdown()

    async def _shutdown(self):
        running = list(self._links.values())
        self._links.clear()
        for r in running:
            r.stop.set()
        await self._wait_links(running)
        pushers = list(self._pushers.values())
        self._pushers.clear()
        if pushers:
            await asyncio.gather(*(ps.stop(bye=False) for ps in pushers), return_exceptions=True)
        for link in list(self._pushed.values()):
            link.stop_event.set()
        await self._close_gecko(list(self._gecko_servers))
        await self._close_server()
        self._close_finder()
        await self._close_receiver()
        self._close_gcf_server()
        self._save_seq()
        if self.store is not None:
            self.store.close()
        self.state.flush()

    def _save_seq(self):
        """Keep the newest server packet number in the state (see SEQ_SAFETY_GAP)."""
        seq = self.hub.seq
        if seq != self._saved_seq:
            self._saved_seq = seq
            self.state.set("server_seq", seq)

    @staticmethod
    async def _wait_links(running):
        tasks = [r.task for r in running if not r.task.done()]
        if not tasks:
            return
        _done, pending = await asyncio.wait(tasks, timeout=LINK_STOP_WAIT)
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.wait(pending, timeout=1)

    # ================================================================== thread-safe API
    def call_soon(self, fn, *args):
        """Run fn(*args) in the engine thread (directly when the engine is not running)."""
        loop = self._loop
        if self.running and loop is not None:
            try:
                loop.call_soon_threadsafe(fn, *args)
                return
            except RuntimeError:
                pass
        fn(*args)

    def _submit(self, coro_fn, *args):
        """Run a coroutine in the engine loop; returns its concurrent Future (None when not running)."""
        loop = self._loop
        if self.running and loop is not None:
            try:
                return asyncio.run_coroutine_threadsafe(coro_fn(*args), loop)
            except RuntimeError:
                pass
        return None

    def add_source(self, src):
        """Validate, save and start a source. Returns the saved source dict (with its id)."""
        s = self.config.add_source(src)
        log.info("source added: %s", cfg_mod.source_label(s))
        self._submit(self._sync_source, s["id"])
        return s

    def update_source(self, src):
        """Save a changed source and restart its link."""
        s = self.config.update_source(src)
        self._submit(self._sync_source, s["id"])
        return s

    def remove_source(self, source_id):
        """Stop and forget a source (its recordings stay on disk). True if it existed."""
        removed = self.config.remove_source(source_id)
        if self._submit(self._sync_source, source_id) is None:
            self.state.drop_source(source_id)  # running: dropped once the link has stopped
        if removed:
            log.info("source %s removed", source_id)
        return removed

    def set_enabled(self, source_id, enabled):
        """Switch a source on or off (saved). Returns the source dict, None if unknown."""
        src = self.config.source(source_id)
        if src is None:
            return None
        src["enabled"] = bool(enabled)
        s = self.config.update_source(src)
        log.info("source %s %s", cfg_mod.source_label(s), "enabled" if enabled else "disabled")
        self._submit(self._sync_source, source_id)
        return s

    def reconnect(self, source_id):
        """Drop the connection of a source and connect again at once. False if it is not running."""
        r = self._links.get(source_id)
        if r is None:
            return False
        self.call_soon(r.link.kick.set)
        return True

    def set_listening(self, what, on):
        """Listen / Stop of the Sources panel: what = "gecko", "gcf_in", "seedlink_in" or
        "seedlink_server"; saved and applied. Stopping a Receive keeps the questions of the
        computers that send here away for peer_find.DECLINE_KEEP s (the user just said no)."""
        section = LISTEN_SECTIONS[what]
        on = bool(on)
        if not on and what in ("gcf_in", "seedlink_in"):
            now, want = time.time(), "receive" if what == "gcf_in" else "seedlink"
            rx = self.receiver
            keys = (list(rx.senders) if rx is not None else []) if what == "gcf_in" else list(self._pushed)
            for key in keys:
                self._declined[(key, want)] = now
            self.invites = [x for x in self.invites if x["want"] != want]
        self.config.update_section(section, {"enabled": on})
        log.info("%s %s by the user", {"gecko": "Gecko receiver", "gcf_in": "Receive GCF",
                                       "seedlink_in": "Receive SeedLink", "seedlink_server": "SeedLink server"}[what],
                 "switched on" if on else "stopped")
        return self.apply_settings()

    def name_gecko(self, serial, names):
        """Other names for the data of the Gecko `serial`, whichever side makes the connection:
        names {"net", "sta", "loc"}, only those that differ from its own ({} = its own again).
        Saved in the naming table and used from its next record on."""
        table = {k: v for k, v in (self.config.get("gecko", "rename") or {}).items()
                 if serial_key(k) != serial_key(serial)}
        if names:
            table[f"{int(str(serial), 16):08X}"] = dict(names)
        self.config.update_section("gecko", {"rename": table})
        self.gecko.rename = GeckoReceiver(self.hub, table).rename

    def remove_peer(self, kind, ip):
        """This PC's user removes a computer that sends data here (Sources > Remove): kind "gcf"
        or "seedlink". Its channels leave the lists, its data are no longer used (config
        "blocked"), it is told (SVBYE: it takes this PC out of its list) and its "Send to this PC"
        is not shown as a question for 30 minutes. Later, its user's Send to this PC asks this PC's
        user again; Yes takes it back."""
        ip = str(ip)
        now = time.time()
        if kind == "gcf":
            r = self.config.get("gcf_client") or {}
            servers = [x for x in r.get("servers") or [] if str(x).rsplit(":", 1)[0].strip() != ip]
            self.config.update_section("gcf_client", {"blocked": sorted(set(r.get("blocked") or []) | {ip}),
                                                      "servers": servers})
            self._declined[(ip, "receive")] = now
        elif kind == "seedlink":           # ip: "ip#id" (one SeismoVerse) or an address (all there)
            s = self.config.get("seedlink_in") or {}
            gone = {ip} | set(self._slin_keys(ip))
            self.config.update_section("seedlink_in", {
                "blocked": sorted(set(s.get("blocked") or []) | {ip}),
                "allowed": [x for x in s.get("allowed") or [] if x not in gone and not x.startswith(ip + "#")]})
            self._declined[(ip, "seedlink")] = now
            for key in self._slin_keys(ip):
                self._declined[(key, "seedlink")] = now
        else:
            raise ValueError(f"unknown kind {kind!r}")
        self.invites = [x for x in self.invites if x["ip"] != ip and x.get("key") != ip]
        log.info("%s data from %s removed by the user", "GCF" if kind == "gcf" else "SeedLink", ip)
        self.call_soon(self._removed_here, kind, ip)
        self.apply_settings()
        return True

    def apply_settings(self):
        """Re-read the settings and restart only what changed: Gecko listeners, SeedLink server,
        live buffer length, Gecko rename table, recording folder. Returns a concurrent Future
        that is done when the listeners are restarted (None when the engine is not running)."""
        self.hub.set_buffer_seconds(self._buffer_seconds())
        self.recorder.folder_default = self.config.get("recording", "folder")
        # GeckoReceiver checks and normalises a rename table; the live receiver takes the result,
        # so Geckos that are connected now use the new names from their next record on
        self.gecko.rename = GeckoReceiver(self.hub, self.config.get("gecko", "rename") or {}).rename
        return self._submit(self._apply_listeners)

    def status(self):
        """Snapshot for the user interface (plan.md 5.14); safe from any thread."""
        sources = {}
        for sid, r in list(self._links.items()):
            st = r.link.status()
            st["name"] = r.link.src.get("name", "")
            sources[sid] = st
        g = self.config.get("gecko") or {}
        s = self.config.get("seedlink_server") or {}
        srv = self.server
        g_owner, g_pid = self._gecko_owner()
        s_owner, s_pid = self._sl_owner if self._sl_error else (None, None)
        return {
            "sources": sources,
            "gecko": {"enabled": bool(g.get("enabled", True)), "ports": list(g.get("ports") or []),
                      "listening": self._gecko_ports(), "error": "; ".join(self._gecko_errors.values()),
                      "owner": g_owner, "owner_pid": g_pid,
                      "links": [dict(x, note=self.gecko.note(x)) for x in list(self.gecko.links.values())]},
            "server": {"enabled": bool(s.get("enabled", True)), "bind": s.get("bind", "0.0.0.0"),
                       "port": self._sl_port or s.get("port"), "listening": self._sl_server is not None,
                       "error": self._sl_error, "owner": s_owner, "owner_pid": s_pid,
                       "clients": srv.clients if srv else 0,
                       "peers": [dict(p) for p in list(srv.peers)] if srv else [],
                       "control": list(srv.control) if srv else [],
                       "buffer": self._store_status()},
            "gcf_server": self._gcf_server_status(),
            "gcf_client": self._receiver_status(),
            "seedlink_push": self._push_status(),
            "seedlink_in": self._slin_status(),
            "find": {"enabled": (self._find_cfg or self._find_settings())[0], "port": self._find_port,
                     "listening": self.finder is not None, "error": self._find_error},
            "invites": [dict(x) for x in list(self.invites)],
            "started": self.started if self.running else None,
            "clock": utc_clock.clock.status(),
        }

    # ================================================================== links (engine thread)
    def _start_link(self, src):
        cls = LINK_CLASSES.get(src.get("kind"))
        if cls is None:
            log.error("source %s has an unknown kind %r - not started", src.get("id"), src.get("kind"))
            return
        link = cls(src, self.hub, self.state, self.gecko) if cls is GeckoLink else cls(src, self.hub, self.state)
        stop = asyncio.Event()
        task = asyncio.ensure_future(self._run_link(link, stop))
        self._links[src["id"]] = _Running(link, stop, task)

    @staticmethod
    async def _run_link(link, stop):
        try:
            await link.run(stop)
        except asyncio.CancelledError:
            raise
        except Exception:  # links never raise for network trouble: this is a bug, keep the rest running
            log.exception("link %s ended with an error", link.address)

    async def _sync_source(self, source_id):
        """Bring the running link of one source in line with the config (stop / restart / start)."""
        async with self._changes:
            old = self._links.pop(source_id, None)
            if old is not None:
                old.stop.set()
                await self._wait_links([old])
            src = self.config.source(source_id)
            if src is None:
                # removed: forget its SeedLink resume positions only now, after the link has
                # stopped, so a record arriving meanwhile cannot store them again
                self.state.drop_source(source_id)
            else:
                self.hub.descriptions.update(station_descriptions(src))
                if src.get("enabled", True):
                    self._start_link(src)

    # ================================================================== listeners (engine thread)
    def _buffer_seconds(self):
        try:
            return max(1.0, float(self.config.get("buffer_minutes") or 60) * 60)
        except (TypeError, ValueError):
            return 3600.0

    def _gecko_settings(self):
        g = self.config.get("gecko") or {}
        ports = []
        for p in g.get("ports") or []:
            try:
                ports.append(int(p))
            except (TypeError, ValueError):
                log.error("Gecko port %r is not a number - ignored", p)
        return bool(g.get("enabled", True)), g.get("bind") or "0.0.0.0", tuple(dict.fromkeys(ports))

    def _server_settings(self):
        s = self.config.get("seedlink_server") or {}
        try:
            port = int(s.get("port", 18000))
        except (TypeError, ValueError):
            port = 18000
        return bool(s.get("enabled", True)), s.get("bind") or "0.0.0.0", port

    def _gcf_server_settings(self):
        s = self.config.get("gcf_server") or {}
        try:
            port = int(s.get("port", 1567))
        except (TypeError, ValueError):
            port = 1567
        try:
            max_rate = float(s.get("max_rate", 1000))
        except (TypeError, ValueError):
            max_rate = 1000.0
        try:
            protocol = int(s.get("protocol", DEFAULT_PROTOCOL))
        except (TypeError, ValueError):
            protocol = DEFAULT_PROTOCOL
        if protocol not in SCREAM_VERSIONS:
            protocol = DEFAULT_PROTOCOL
        return bool(s.get("enabled", False)), s.get("bind") or "0.0.0.0", port, max_rate, protocol

    def _gcf_names(self):
        """{sid: (system id, stream id)} of the channels read over GCF: the GCF server sends
        them under the digitiser's own names."""
        out = {}
        for src in self.config.sources():
            g = src.get("gcf") or {}
            system = g.get("system_id") or (src.get("details") or {}).get("system_id")
            if not system:
                continue
            for stream, names in (g.get("map") or {}).items():
                try:
                    loc, cha = names
                except (TypeError, ValueError):
                    continue
                out[f"{g.get('net', 'XX')}.{g.get('sta', 'GCF')}.{loc}.{cha}"] = (system, stream)
        return out

    async def _open_gcf_server(self, cfg=None):
        if cfg is None:
            cfg = self._gs_cfg = self._gcf_server_settings()
        enabled, bind, port, max_rate, protocol = cfg
        if not enabled:
            self._gs_error = ""
            return
        if self.gcf_server is not None:
            return
        server = GcfServer(self.hub, self.state, max_rate=max_rate,
                           seedlink_port=self._sl_port if self._sl_server is not None else None,
                           gcf_names=self._gcf_names(), protocol=protocol)
        server.about = self._about
        server.on_bye = self._on_bye
        self._set_find_port(server)
        try:
            self._gs_port = await server.open(bind, port)
        except OSError as e:
            server.close()
            text = listen_error(port, e)
            if e.errno in ADDR_IN_USE:
                text += " (only one program on this PC can use it - is the earlier viewer running?)"
            if self._gs_error != text:
                log.error("GCF server: %s (%s)", text, e)
            self._gs_error = text
            return
        self.gcf_server = server
        self._gs_error = ""
        log.info("GCF server listening on UDP %s:%d (channels up to %g sps, datagram version %d)",
                 bind, self._gs_port, max_rate, protocol)
        server.set_fixed(self._gcf_fixed())

    def _gcf_fixed(self):
        """[(ip, port)] of the computers added by hand (config["gcf_server"]["clients"])."""
        return client_list((self.config.get("gcf_server") or {}).get("clients"))

    def _close_gcf_server(self, farewell=True):
        srv, self.gcf_server = self.gcf_server, None
        self._gs_port, self._gs_error = None, ""
        if srv is not None:
            srv.close(farewell=farewell)

    async def _reopen_gcf_server(self):
        """New GCF server settings. When it stays on the same address and port (only the channel
        limit or the datagram version changed), the computers that pull from it go on getting
        data at once instead of after their next request, and are not told it stopped."""
        new, old, srv = self._gcf_server_settings(), self._gs_cfg, self.gcf_server
        keep = srv.pull_clients() if srv is not None and old and new[0] and new[1:3] == old[1:3] else None
        self._close_gcf_server(farewell=keep is None)
        await asyncio.sleep(0)          # the socket closes in the next loop turn: then the port is free
        await self._open_gcf_server()
        if keep and self.gcf_server is not None:
            self.gcf_server.adopt(keep)

    def _gcf_server_status(self):
        enabled, bind, port, max_rate, protocol = self._gs_cfg or self._gcf_server_settings()
        srv = self.gcf_server
        return {"enabled": enabled, "bind": bind, "port": self._gs_port or port, "max_rate": max_rate,
                "protocol": protocol, "listening": srv is not None, "error": self._gs_error,
                "fixed": [f"{ip}:{p}" for ip, p in self._gcf_fixed()],
                "clients": len(srv.clients) if srv else 0, "peers": srv.peers() if srv else [],
                "blocks": srv.blocks_sent if srv else 0, "control": list(srv.control) if srv else [],
                "tx": list(srv.tx) if srv else []}

    def _gcf_server_text(self):
        if not (self._gs_cfg or self._gcf_server_settings())[0]:
            return "off"
        return self._gs_error or f"on UDP {self._gs_port}"

    # ------------------------------------------------------------------ find port and requests
    def _find_settings(self):
        f = self.config.get("find") or {}
        try:
            port = int(f.get("port", peer_find.FIND_PORT))
        except (TypeError, ValueError):
            port = peer_find.FIND_PORT
        enabled = bool(f.get("enabled", True)) and os.environ.get("SEISZONE_FIND", "").lower() != "off"
        return enabled, f.get("bind") or "0.0.0.0", port

    def _set_find_port(self, obj):
        if obj is not None:
            obj.find_port = (self._find_cfg or self._find_settings())[2] or peer_find.FIND_PORT

    async def _open_finder(self, cfg=None):
        if cfg is None:
            cfg = self._find_cfg = self._find_settings()
        enabled, bind, port = cfg
        if not enabled or self.finder is not None:
            if not enabled:
                self._find_error = ""
            return
        finder = peer_find.PeerListener(self._about, self._invited, self._on_bye)
        try:
            self._find_port = await finder.open(bind, port)
        except OSError as e:
            finder.close()
            text = listen_error(port, e)
            if self._find_error != text:
                log.warning("find port: %s (%s) - other SeismoVerse PCs cannot find this one", text, e)
            self._find_error = text
            return
        self.finder = finder
        self._find_error = ""
        log.info("find port: other SeismoVerse PCs find this one on UDP %d", self._find_port)

    def _close_finder(self):
        finder, self.finder = self.finder, None
        self._find_port = None
        if finder is not None:
            finder.close()

    def _invited(self, addr, info):
        """Another SeismoVerse asks this PC to switch Receive (it sends here) or Send (it asks for
        this PC's data) on. Kept for the user's answer (answer_invite); a request already on, a
        repeat, or one the user declined lately is not shown again."""
        want, ip, now = info["want"], addr[0], time.time()
        key = info.get("key") or ip
        if want == "receive":
            on = self.receiver is not None and ip not in self._gcf_blocked()
        elif want == "send":
            on = self.gcf_server is not None
        else:                       # "seedlink": it sends its data here over TCP
            on = self._slin_accepts(ip, key)
        if on or now - self._declined.get((key, want), 0.0) < peer_find.DECLINE_KEEP:
            return
        if any(x.get("key", x["ip"]) == key and x["want"] == want for x in self.invites):
            return
        self._invite_seq += 1
        self.invites.append({"id": self._invite_seq, "ip": ip, "key": key, "want": want,
                             "name": peer_find.clean_name(info.get("name")),
                             "version": peer_find.clean_name(info.get("version"))[:16], "port": int(info["port"]),
                             "time": now})
        del self.invites[:-5]
        log.info("SeismoVerse on %s (%s) asks this PC to switch its %s on", info.get("name") or ip, ip,
                 {"receive": "Receive", "send": "Send", "seedlink": "SeedLink Receive"}[want])

    def answer_invite(self, invite_id, yes):
        """The user's answer to a request of another PC. Yes: Receive (or Send) is switched on and
        saved (on the requested port when it was off), like ticking it in the Data server window."""
        inv = next((x for x in list(self.invites) if x["id"] == invite_id), None)
        if inv is None:
            return False
        self.invites = [x for x in self.invites if x["id"] != invite_id]
        key = inv.get("key") or inv["ip"]
        if not yes:
            self._declined[(key, inv["want"])] = time.time()
            log.info("the request of %s to switch %s on was declined", inv["ip"], inv["want"])
            return False
        self._declined.pop((key, inv["want"]), None)
        self._declined.pop((inv["ip"], inv["want"]), None)
        if inv["want"] == "seedlink":
            s = self.config.get("seedlink_in") or {}
            self.config.update_section("seedlink_in", {
                "enabled": True,
                "allowed": sorted(set(s.get("allowed") or []) | {key}),       # this sender only
                "blocked": [x for x in s.get("blocked") or [] if x not in (inv["ip"], key)]})
            log.info("SeedLink Receive switched on at the request of %s (%s)", inv["name"] or inv["ip"], inv["ip"])
            self.apply_settings()
            return True
        section = "gcf_client" if inv["want"] == "receive" else "gcf_server"
        cur = self.config.get(section) or {}
        values = {"enabled": True}
        if not cur.get("enabled"):
            values["port"] = inv["port"]
        if section == "gcf_client":
            values["blocked"] = [x for x in cur.get("blocked") or [] if x != inv["ip"]]
        self.config.update_section(section, values)
        log.info("%s switched on at the request of %s (%s), port %s", "Receive" if section == "gcf_client" else "Send",
                 inv["name"] or inv["ip"], inv["ip"], values.get("port", cur.get("port")))
        self.apply_settings()
        return True

    # ------------------------------------------------------------------ GCF receiver
    def _receiver_settings(self):
        r = self.config.get("gcf_client") or {}
        try:
            port = int(r.get("port", 1567))
        except (TypeError, ValueError):
            port = 1567
        return (bool(r.get("enabled", False)), r.get("bind") or "0.0.0.0", port,
                tuple(client_list(r.get("servers"))))

    def _shares_server(self, bind, port):
        """True when the receiver uses the GCF server's socket (same address and port)."""
        gs = self._gs_cfg
        return self.gcf_server is not None and gs is not None and gs[1] == bind and gs[2] == port

    async def _open_receiver(self, cfg=None):
        if cfg is None:
            cfg = self._rx_cfg = self._receiver_settings()
        enabled, bind, port, servers = cfg
        if not enabled:
            self._rx_error = ""
            return
        if self.receiver is not None:
            return
        rx = GcfReceiver(self.hub)
        rx.about = self._about
        rx.on_bye = self._on_bye
        rx.set_blocked(self._gcf_blocked())
        self._set_find_port(rx)
        if self._shares_server(bind, port):
            rx.attach(self.gcf_server, self._gs_port)      # one port for Send and Receive
            self._rx_port = self._gs_port
        else:
            try:
                self._rx_port = await rx.open(bind, port)
            except OSError as e:
                await rx.close(farewell=False)
                text = listen_error(port, e)
                if e.errno in ADDR_IN_USE:
                    text += " (only one program on this PC can use it - is the earlier viewer running?)"
                if self._rx_error != text:
                    log.error("GCF receiver: %s (%s)", text, e)
                self._rx_error = text
                return
        self.receiver = rx
        self._rx_error = ""
        rx.set_servers(servers)

    async def _close_receiver(self, farewell=True):
        rx, self.receiver = self.receiver, None
        self._rx_port, self._rx_error = None, ""
        if rx is not None:
            await rx.close(farewell=farewell)

    def _about(self, ip=None):
        """What this PC answers to "SVFIND" (core/peer_find.py) of the PC at `ip`: its name,
        whether it sends and receives (not for a PC whose data were removed here), its stations."""
        stations = sorted({".".join(sid.split(".")[:2]) for sid in self.hub.stream_ids()})
        sl_on, sl_blocked = self._slin_settings()
        return {"version": VERSION, "name": socket.gethostname(), "send": self.gcf_server is not None,
                "receive": self.receiver is not None and (ip is None or ip not in self._gcf_blocked()),
                "send_port": self._gs_port or (self._gs_cfg or self._gcf_server_settings())[2],
                "receive_port": self._rx_port or (self._rx_cfg or self._receiver_settings())[2],
                "seedlink_in": bool(sl_on and self._sl_server is not None and (ip is None or ip not in sl_blocked)),
                "seedlink_port": self._sl_port or (self._sl_cfg or self._server_settings())[2],
                "id": self.install_id, "stations": stations, "channels": len(self.hub.stream_ids())}

    def _gcf_blocked(self):
        return {str(x) for x in (self.config.get("gcf_client") or {}).get("blocked") or []}

    def _slin_keys(self, who):
        """The SeedLink links of `who`: "ip#id" (that one) or an address (every one from there)."""
        if "#" in who:
            return [k for k in list(self._pushed) if k == who]
        return [k for k in list(self._pushed) if k == who or k.startswith(who + "#")]

    def _drop_slin(self, key):
        """Stop a SeedLink link that sends here and forget its channels and resume position."""
        link = self._pushed.pop(key, None)
        if link is not None:
            link.removed = True
            link.stop_event.set()
        sids = self.hub.forget_source(seedlink_push.SOURCE_PREFIX + key)
        self.state.drop_source(seedlink_push.SOURCE_PREFIX + key)
        return link, sids

    def _slin_settings(self):
        """(enabled, blocked addresses / "ip#id" keys) of SeedLink Receive."""
        s = self.config.get("seedlink_in") or {}
        return bool(s.get("enabled", False)), {str(x) for x in s.get("blocked") or []}

    def _slin_accepts(self, ip, key):
        """SeedLink sent by this sender is taken without asking: Receive SeedLink on, the user said
        Yes to exactly this sender ("ip#id"; a bare address in the settings: any SeismoVerse
        there), and it was not removed since."""
        s = self.config.get("seedlink_in") or {}
        blocked = {str(x) for x in s.get("blocked") or []}
        allowed = {str(x) for x in s.get("allowed") or []}
        return (bool(s.get("enabled", False)) and ip not in blocked and key not in blocked
                and (key in allowed or ip in allowed))

    # ------------------------------------------------------------------ ending links (SVBYE)
    def _send_udp(self, data, addr):
        """One datagram (from the find port when it is open)."""
        try:
            t = self.finder.transport if self.finder is not None else None
            if t is not None:
                t.sendto(data, addr)
                return
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.sendto(data, addr)
            finally:
                s.close()
        except OSError as e:
            log.debug("sending to %s failed: %s", addr, e)

    def _say_bye(self, role, what, ip, port=None):
        """Tell the PC at ip that this PC ends a link (to its find port, and to `port` - the GCF
        port of a GCF link - twice: UDP may lose one)."""
        pkt = peer_find.bye_packet(role, what, self._about(), port or 0)
        find_port = (self._find_cfg or self._find_settings())[2] or peer_find.FIND_PORT
        for _ in range(2):
            self._send_udp(pkt, (ip, find_port))
            if port:
                self._send_udp(pkt, (ip, int(port)))

    def _removed_here(self, kind, ip):
        """Engine thread: the user removed a computer that sends here (remove_peer)."""
        if kind == "gcf":
            rx = self.receiver
            port = None
            if rx is not None:
                s = rx.senders.get(ip)
                port = s["port"] if s else None
                rx.set_blocked(self._gcf_blocked())
                rx.drop_sender(ip, "removed on this PC")
            self.hub.forget_source(GCF_PREFIX + ip)
            self._say_bye("receiver", "gcf", ip, port)
            return
        for key in self._slin_keys(ip) or [ip]:
            self._drop_slin(key)      # its connection closes: the sender learns it on its next try

    def _on_bye(self, addr, info):
        """Another PC ends a link (core/peer_find.py SVBYE), engine thread. role "sender": it no
        longer sends here - its channels leave the lists; role "receiver": it no longer takes this
        PC's data - it is taken out of this PC's Send list."""
        ip, role, what = addr[0], info["role"], info["what"]
        who = info.get("name") or ip
        if role == "sender":
            if what == "gcf":
                if self.receiver is not None:
                    self.receiver.drop_sender(ip, f"SeismoVerse on {who} stopped sending to this PC (removed there)")
                self.hub.forget_source(GCF_PREFIX + ip)
            else:
                # a datagram can be forged: a connected link ends only by the goodbye on its own
                # TCP connection; the datagram only clears a link that is not connected
                pid = info.get("id") or ""
                keys = [k for k in self._slin_keys(f"{ip}#{pid}" if pid else ip) if self._pushed[k].ended]
                links, sids = [], []
                for key in keys:
                    link, gone = self._drop_slin(key)
                    links += [link] if link is not None else []
                    sids += gone
                if links or sids:
                    log.info("SeedLink from %s: SeismoVerse on %s stopped sending to this PC (removed there), "
                             "%d channels removed", ip, who, len(sids))
            return
        if what == "seedlink":
            # not from a datagram (it can be forged): the receiver answers "SVNO removed" on the
            # next connection, and only that takes it out of the list (_push_removed)
            log.debug("SeedLink: %s says it removed this PC; checked on the next connection", ip)
            return
        # GCF over UDP has no authentication at all (data and GCFSTOP neither): the goodbye of the
        # computer at that address takes it out of the list, noted in the log and the Control pane
        section = "gcf_server"
        cur = list((self.config.get(section) or {}).get("clients") or [])
        keep = [x for x in cur if str(x).rsplit(":", 1)[0].strip() != ip]
        if keep == cur:
            return
        self.config.update_section(section, {"clients": keep})
        log.info("SeismoVerse on %s (%s) removed this PC's %s data there: taken out of the Send list", who, ip,
                 "GCF" if what == "gcf" else "SeedLink")
        if what == "gcf":
            if self.gcf_server is not None:
                self.gcf_server._note(f"SeismoVerse on {who} ({ip}) removed this PC's data there: taken out of "
                                      "this list")
                self.gcf_server.set_fixed(self._gcf_fixed())
        else:
            asyncio.ensure_future(self._resync_pushes())

    # ------------------------------------------------------------------ SeedLink to / from other PCs
    def _push_targets(self):
        """[(ip, port)] of config["seedlink_server"]["clients"]."""
        out = []
        for item in (self.config.get("seedlink_server") or {}).get("clients") or []:
            try:
                addr = parse_client(item, default_port=SEEDLINK_PORT)
            except ValueError as e:
                log.warning("SeedLink: computer %r in the settings is skipped: %s", item, e)
                continue
            if addr not in out:
                out.append(addr)
        return out

    def _push_server(self):
        if self._push_srv is None:
            org = self.config.get("seedlink_server", "organization") or "SeismoVerse"
            self._push_srv = SeedLinkServer(self.hub, organization=org)
        return self._push_srv

    async def _sync_pushes(self):
        """Start a PushSender for every computer in the list; stop (with goodbye) the removed."""
        want = self._push_targets()
        gone = [self._pushers.pop(key) for key in list(self._pushers) if key not in want]
        if gone:            # together: one that hangs in a connection never holds up the others
            await asyncio.gather(*(ps.stop(bye=ps.state != seedlink_push.REMOVED) for ps in gone),
                                 return_exceptions=True)
        for ps in gone:
            if ps.state != seedlink_push.REMOVED:
                self._say_bye("sender", "seedlink", ps.ip)
            log.info("SeedLink: no longer sending to %s", ps.address)
        for key in want:
            if key not in self._pushers:
                ps = seedlink_push.PushSender(key[0], key[1], self._push_server(), self._about,
                                              on_removed=self._push_removed)
                self._pushers[key] = ps
                ps.start()
                log.info("SeedLink: sending to %s:%d (added by hand)", key[0], key[1])

    async def _resync_pushes(self):
        async with self._changes:
            await self._sync_pushes()

    def _push_removed(self, ip, port):
        """The other PC answered "SVNO removed": its user removed this PC there."""
        cur = list((self.config.get("seedlink_server") or {}).get("clients") or [])
        keep = [x for x in cur if str(x).rsplit(":", 1)[0].strip() != ip]
        if keep != cur:
            self.config.update_section("seedlink_server", {"clients": keep})
            log.info("SeedLink to %s:%d: the other PC removed this PC there - taken out of the Send list", ip, port)
        asyncio.ensure_future(self._resync_pushes())

    async def _on_push(self, reader, writer, line):
        """A connection on the SeedLink server's port said "SVPUSH": another SeismoVerse sends its
        data here (core/seedlink_push.py). With SeedLink Receive on it becomes a PushedLink;
        otherwise its user's question waits (SVWAIT), or the answer is No (SVNO)."""
        info = seedlink_push.parse_push(line) or {}
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip = str(peer[0])
        port = int(peer[1]) if len(peer) > 1 else 0
        name = info.get("name") or ip
        # one link per SeismoVerse: two PCs behind one address (an office router) are two links
        key = f"{ip}#{info['id']}" if info.get("id") else ip
        enabled, blocked = self._slin_settings()
        now = time.time()
        live_here = [k for k, x in self._pushed.items() if x.ip == ip and not x.ended and k != key]
        if len(live_here) >= MAX_SLIN_PER_ADDRESS:
            writer.write(seedlink_push.answer_line(seedlink_push.NO, {"why": "busy", "name": socket.gethostname()}))
            await asyncio.wait_for(writer.drain(), 5)
            return
        if not self._slin_accepts(ip, key):
            declined = max(self._declined.get((key, "seedlink"), 0.0), self._declined.get((ip, "seedlink"), 0.0))
            if now - declined < peer_find.DECLINE_KEEP:
                why = "removed" if ip in blocked or key in blocked else "declined"
                writer.write(seedlink_push.answer_line(seedlink_push.NO, {"why": why, "name": socket.gethostname()}))
            else:
                self._invited((ip, port), {"want": "seedlink", "name": name, "version": info.get("version") or "",
                                           "port": self._sl_port or SEEDLINK_PORT, "key": key})
                writer.write(seedlink_push.answer_line(seedlink_push.WAIT, {"name": socket.gethostname()}))
            await asyncio.wait_for(writer.drain(), 5)
            return
        old = self._pushed.get(key)
        if old is not None and not old.ended:
            old.stop_event.set()
        writer.write(seedlink_push.answer_line(seedlink_push.OK, self._about(ip)))
        await asyncio.wait_for(writer.drain(), 5)
        link = seedlink_push.PushedLink(ip, port, name, self.hub, self.state, reader, writer, key=key)
        link.removed = False
        self._pushed[key] = link
        log.info("SeedLink from %s: SeismoVerse on %s sends its data to this PC", ip, name)
        try:
            await link.run()
        finally:
            if link.removed or link.bye_from_sender:
                if self._pushed.get(key) is link:
                    del self._pushed[key]
                self.hub.forget_source(seedlink_push.SOURCE_PREFIX + key)   # records that came meanwhile
                if link.bye_from_sender:
                    self.state.drop_source(seedlink_push.SOURCE_PREFIX + key)
                    log.info("SeedLink from %s: SeismoVerse on %s stopped sending to this PC (removed there)",
                             ip, name)

    def _push_status(self):
        out = [ps.status() for ps in list(self._pushers.values())]
        have = {x["address"] for x in out}
        for ip, port in self._push_targets():
            if f"{ip}:{port}" not in have:
                out.append({"address": f"{ip}:{port}", "ip": ip, "port": port, "state": "not started",
                            "detail": "", "name": "", "sending": False, "since": 0.0, "packets": 0,
                            "stations": "", "connections": 0})
        return out

    def _slin_status(self):
        enabled, blocked = self._slin_settings()
        stats = self.hub.stats_snapshot()
        senders = []
        for ip, link in list(self._pushed.items()):
            st = link.status()
            mine = [s for s in stats.values() if s.get("source") == st["source"]]
            st["stations"] = sorted({f"{s['net']}.{s['sta']}" for s in mine})
            st["channels"] = len(mine)
            st["last"] = max((s.get("last_arrival") or 0.0 for s in mine), default=0.0)
            senders.append(st)
        return {"enabled": enabled, "blocked": sorted(blocked), "port": self._sl_port or self._server_settings()[2],
                "listening": bool(enabled and self._sl_server is not None),
                "server_on": self._sl_server is not None, "senders": senders}

    def _receiver_status(self):
        enabled, bind, port, servers = self._rx_cfg or self._receiver_settings()
        rx = self.receiver
        out = {"enabled": enabled, "bind": bind, "port": self._rx_port or port,
               "listening": rx is not None, "error": self._rx_error,
               "servers": [f"{ip}:{p}" for ip, p in servers],
               "shared": False, "blocks": 0, "duplicates": 0, "control": [], "asked": [], "senders": []}
        if rx is not None:
            out.update(rx.status())
            out["port"] = self._rx_port or out.get("port")
        return out

    def _receiver_text(self):
        if not (self._rx_cfg or self._receiver_settings())[0]:
            return "off"
        if self._rx_error:
            return self._rx_error
        rx = self.receiver
        k = sum(1 for s in (rx.status()["senders"] if rx else []) if s["sending"])
        return f"on UDP {self._rx_port}, {k} computer{'s' if k != 1 else ''} sending"

    def _gecko_owner(self):
        """(owner, pid) of the busy Gecko ports: the old service first (the one SeisZone can
        offer to stop), then another program; (None, None) when no port is busy."""
        owners = [self._gecko_owners.get(p, (None, None)) for p in list(self._gecko_errors)]
        for kind in ("old-service", "other"):
            for owner, pid in owners:
                if owner == kind:
                    return owner, pid
        return None, None

    def _gecko_ports(self):
        return [srv.sockets[0].getsockname()[1] for srv in list(self._gecko_servers.values()) if srv.sockets]

    async def _open_gecko(self, only=None, cfg=None):
        """Open the Gecko listeners (all configured ports, or the ports in `only`). With `cfg`
        (a retry) the settings the listeners were opened with are used and kept, so a retry
        never takes over a settings change that apply_settings has still to make."""
        if cfg is None:
            cfg = self._gecko_cfg = self._gecko_settings()
        enabled, bind, ports = cfg
        if not enabled:
            return
        for port in ports:
            if (only is not None and port not in only) or port in self._gecko_servers:
                continue
            try:
                self._gecko_servers[port] = await asyncio.start_server(self.gecko.handle, bind, port)
                self._gecko_errors.pop(port, None)
                self._gecko_owners.pop(port, None)
                log.info("Gecko receiver listening on %s:%d", bind, self._gecko_servers[port].sockets[0].getsockname()[1])
            except OSError as e:
                owner, pid = busy_port_owner(port, e)
                text = listen_error(port, e, owner)
                if self._gecko_errors.get(port) != text:
                    log.error("Gecko receiver: %s (%s%s)", text, e, owner_note(owner, pid))
                self._gecko_errors[port] = text
                self._gecko_owners[port] = (owner, pid)

    async def _close_gecko(self, ports):
        servers = [self._gecko_servers.pop(p) for p in ports if p in self._gecko_servers]
        for p in ports:
            self._gecko_errors.pop(p, None)
            self._gecko_owners.pop(p, None)
        await self._close_servers(servers)

    async def _open_server(self, cfg=None):
        if cfg is None:
            cfg = self._sl_cfg = self._server_settings()
        enabled, bind, port = cfg
        if not enabled:
            self._sl_error = ""      # an old "port in use" does not apply to a server that is off
            return
        if self._sl_server is not None:
            return
        org = self.config.get("seedlink_server", "organization") or "SeismoVerse"
        server = SeedLinkServer(self.hub, organization=org)
        server.on_push = self._on_push              # another SeismoVerse sends its data here
        try:
            self._sl_server = await asyncio.start_server(server.handle, bind, port)
        except OSError as e:
            owner, pid = busy_port_owner(port, e)
            text = listen_error(port, e, owner)
            if self._sl_error != text:
                log.error("SeedLink server: %s (%s%s)", text, e, owner_note(owner, pid))
            self._sl_error = text
            self._sl_owner = (owner, pid)
            return
        self.server = server
        self._sl_port = self._sl_server.sockets[0].getsockname()[1]
        self._sl_error = ""
        log.info("SeedLink server listening on %s:%d", bind, self._sl_port)

    async def _close_server(self):
        srv, self._sl_server = self._sl_server, None
        self.server, self._sl_port, self._sl_error = None, None, ""
        if srv is not None:
            await self._close_servers([srv])

    @staticmethod
    async def _close_servers(servers):
        """Stop listening and drop the connections (a Gecko simply calls again)."""
        for srv in servers:
            srv.close()
            srv.close_clients()
        for srv in servers:
            try:
                await asyncio.wait_for(srv.wait_closed(), SERVER_CLOSE_WAIT)
            except TimeoutError:
                log.warning("a listener did not close within %d s", SERVER_CLOSE_WAIT)

    async def _apply_listeners(self):
        async with self._changes:
            enabled, bind, ports = self._gecko_settings()
            old = self._gecko_cfg
            if old != (enabled, bind, ports):
                if not enabled or old is None or old[1] != bind:
                    await self._close_gecko(list(set(self._gecko_servers) | set(self._gecko_errors)))
                else:  # only ports added / removed: Geckos on the kept ports stay connected
                    await self._close_gecko([p for p in set(self._gecko_servers) | set(self._gecko_errors)
                                             if p not in ports])
                await self._open_gecko()
            if self._server_settings() != self._sl_cfg or (self._sl_cfg[0] and self._sl_server is None):
                await self._close_server()
                await self._open_server()
            elif self.server is not None:
                self.server.organization = self.config.get("seedlink_server", "organization") or "SeismoVerse"
            gs_changed = (self._gcf_server_settings() != self._gs_cfg
                          or (self._gs_cfg[0] and self.gcf_server is None))
            rx_new, rx_old = self._receiver_settings(), self._rx_cfg
            rx_reopen = (gs_changed or rx_old is None or rx_new[:3] != rx_old[:3]
                         or (rx_new[0] and self.receiver is None))
            if rx_reopen:
                # it may use the server's socket: closed first; the computers it asks are only told
                # to stop when receiving is switched off (a new receiver asks them again at once)
                await self._close_receiver(farewell=not rx_new[0])
            if gs_changed:
                await self._reopen_gcf_server()
            elif self.gcf_server is not None:   # the SeedLink port it names may have changed
                self.gcf_server.seedlink_port = self._sl_port if self._sl_server is not None else None
                self.gcf_server.set_fixed(self._gcf_fixed())     # clients added / removed by hand
            if rx_reopen:
                await self._open_receiver()
            elif self.receiver is not None:     # only the computers to ask changed
                self._rx_cfg = rx_new
                self.receiver.set_servers(rx_new[3])
            else:
                self._rx_cfg = rx_new
            if self.receiver is not None:
                self.receiver.set_blocked(self._gcf_blocked())
            for key, link in list(self._pushed.items()):
                if not link.ended and not self._slin_accepts(link.ip, key):
                    link.stop_event.set()      # SeedLink Receive stopped or this sender removed
            await self._sync_pushes()
            if self._find_settings() != self._find_cfg or (self._find_cfg[0] and self.finder is None):
                self._close_finder()
                await asyncio.sleep(0)
                await self._open_finder()
            # a request that is no longer needed (switched on meanwhile) goes away
            self.invites = [x for x in self.invites
                            if not (x["want"] == "receive" and self.receiver is not None
                                    and x["ip"] not in self._gcf_blocked()
                                    or x["want"] == "send" and self.gcf_server is not None
                                    or x["want"] == "seedlink"
                                    and self._slin_accepts(x["ip"], x.get("key") or x["ip"]))]
            self._open_store()

    # ================================================================== housekeeping
    async def _housekeeping(self):
        while True:
            await asyncio.sleep(TICK)
            try:
                self._save_seq()
                self.state.maybe_flush()
                now = time.time()
                if self.store is not None and now - self._last_flush >= STORE_FLUSH_EVERY:
                    self._last_flush = now
                    self.store.flush()
                if self._history_loaded and self.hub.summaries and not self._saving_history \
                        and now >= self._next_history:
                    self._saving_history = True
                    asyncio.get_running_loop().run_in_executor(None, self._save_history)
                if self.store is not None and not self._purging and now - self._last_purge >= STORE_PURGE_EVERY:
                    self._last_purge = now
                    self._purging = True
                    asyncio.get_running_loop().run_in_executor(None, self._purge_store)
                if now - self._last_retry >= LISTEN_RETRY:
                    self._last_retry = now
                    await self._retry_listeners()
                if now - self._last_status_log >= STATUS_LOG_EVERY:
                    self._last_status_log = now
                    log.info("status: %s", self.status_line())
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("engine housekeeping failed")

    async def _retry_listeners(self):
        """Ports that were busy may be free now (e.g. another program has ended)."""
        if not (self._gecko_errors or self._sl_error or self._gs_error or self._rx_error or self._find_error):
            return
        async with self._changes:
            if self._find_error and self._find_cfg is not None:
                await self._open_finder(cfg=self._find_cfg)
            if self._gs_error and self._gs_cfg is not None:
                await self._open_gcf_server(cfg=self._gs_cfg)
            if self._rx_error and self._rx_cfg is not None:
                await self._open_receiver(cfg=self._rx_cfg)
            if self._gecko_errors and self._gecko_cfg is not None:
                await self._open_gecko(only=set(self._gecko_errors), cfg=self._gecko_cfg)
            if self._sl_error and self._sl_cfg is not None:
                await self._open_server(cfg=self._sl_cfg)

    def _gecko_text(self):
        enabled, _bind, ports = self._gecko_cfg or self._gecko_settings()
        if not enabled:
            return "off"
        if self._gecko_errors:
            return "; ".join(self._gecko_errors.values())
        return "on " + ",".join(str(p) for p in self._gecko_ports())

    def _server_text(self):
        if not (self._sl_cfg or self._server_settings())[0]:
            return "off"
        return self._sl_error or f"on {self._sl_port}"

    def status_line(self):
        """One line for the log: sources receiving, channels, Gecko links, SeedLink clients."""
        st = self.status()
        srcs = list(st["sources"].values())
        rec = sum(1 for s in srcs if s["state"] == RECEIVING)
        geckos = len(st["gecko"]["links"]) + sum(
            1 for s in srcs if s["kind"] == GeckoLink.kind and s["state"] in (CONNECTED, RECEIVING))
        sessions = [s for s in self.recorder.sessions() if s.get("state") == "recording"]
        return (f"sources {rec}/{len(srcs)} receiving, {len(self.hub.stream_ids())} channels, "
                f"Gecko links {geckos} ({self._gecko_text()}), "
                f"SeedLink server {self._server_text()} with {st['server']['clients']} client(s), "
                f"GCF server {self._gcf_server_text()} with {st['gcf_server']['clients']} client(s), "
                f"GCF receiver {self._receiver_text()}, "
                f"SeedLink to {sum(1 for p in st['seedlink_push'] if p.get('sending'))}/{len(st['seedlink_push'])} "
                f"computer(s), SeedLink from {sum(1 for p in st['seedlink_in']['senders'] if p.get('connected'))}, "
                f"recordings {len(sessions)}")
