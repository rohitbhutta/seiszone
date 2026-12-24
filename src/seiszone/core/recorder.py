"""Continuous recordings: every record a recording wants is appended, byte for byte, to a
miniSEED file of a fixed, clock-aligned period (15, 30 or 60 minutes, UTC):

    <folder>/<YYYY>/<MM>/<DD>/<project>/<HH>/<NET.STA.LOC.CHA>_<YYYYMMDD>_<HHMM>_<HHMM>.mseed   layout "channel"
    <folder>/<YYYY>/<MM>/<DD>/<project>/<HH>/<NET.STA>_<YYYYMMDD>_<HHMM>_<HHMM>.mseed          layout "station"

e.g. 2026/11/10/Kangsabati/16/KA.KAND.9J.MNE_20261110_1600_1700.mseed: the date, the start and the
end time (UTC) of the file's period (the last period of a day ends at 2400), in the folder of the
hour the period begins in. <project> is the station's site name (project_folder), or NET.STA
without one; all files of a station and hour are in one project folder, also when the name comes
or changes in between.

Up to 2.7.7 the folders were <NET.STA>/<YYYY-MM-DD>/ (file_path), and SeisZone 1.7 and older named
the files <code>__<YYYYMMDDTHHMMSSZ>.mseed. Both are still read, and a period that already has such
a file goes on in it (an upgrade in the middle of an hour does not split the hour).

The period is chosen by each record's start time, so records that arrive late (SeedLink
backfill after a VPN outage) go into the older file they belong to. Nothing is decoded or
re-encoded (lossless) and nothing is ever deleted: a recording only starts and stops when the
user says so, survives restarts of SeisZone (State["recordings"]) and only warns on low disk.

A file that already existed when this run first appends to it (SeisZone restarted after a
crash or power cut) is read once: records it already holds are not appended again, so the
SeedLink resume (whose position is saved every few seconds) never duplicates data. Records that
cannot be written (disk full, drive gone) wait in memory up to PENDING_MAX_BYTES and are
retried; any still unwritten when SeisZone closes are reported in the log with their time span,
and the channel's end is set back so the next start logs the hole as a GAP.

Sample rate (2.7.0, Recordings > New recording > Sample rate): "Original sample rate" (rates
None: every record byte for byte, as above) or "Custom sample rate" - rates={"mode": "custom",
"rate": 50}: each channel faster than that is low-pass filtered and resampled DOWN to it
(core/resample.py, samples on the clock grid k / rate) and written as new Steim2 records into
"<folder>/<rate> sps" (so they never mix with original files of the same channel). A channel
sending exactly that rate is written as it came; one sending LESS is never resampled up: it is
written at its own rate (the dialog refuses such a choice in red; the log notes a channel that
appears later). Resampled records are written once ~1000 samples or a minute are ready, at the
end of a file period and when a run ends (a gap, idle, stop, closing). What is written is noted
per folder, channel and rate (sample indices on the grid, merged intervals): a sample is never
written twice - not by two recordings into the same folder, and not after a restart (the last
REPEAT_WINDOW s the previous run wrote count as written; after a crash the saved end may be a
few seconds old). 2.6.0 recordings with
{"mode": "high" | "low", "limit": 20} or {"mode": "only", "rates": [...]} (the channels of some
rates only) go on as they were started.

Each recording folder has recording_log.txt (UTF-8, local time and UTC): start, every new file,
gaps per channel, streams going silent and coming back, write errors, stop.

Threading: on_record() runs in the engine thread (hub listener); start/stop/sessions/flush are
called from the user interface. One lock protects everything; a small background thread closes
idle files, watches for silent streams and saves the state.
"""

import collections
import datetime as dt
import logging
import os
import re
import shutil
import threading
import time
import uuid

import numpy as np

from . import mseed
from .resample import MAX_RATE_IN, Resampler, to_counts

log = logging.getLogger("seiszone")

FILE_MINUTES = (15, 30, 60)
LAYOUTS = ("channel", "station")
RATE_MODES = ("high", "low", "only", "custom")
RATE_LIMIT = 20.0                  # sps: the usual limit between high and low sample rates
LOG_NAME = "recording_log.txt"
FILE_RE = re.compile(r"^(?P<code>.+?)(?:_(?P<day>\d{8})_(?P<hm>\d{4})_\d{4}|__(?P<stamp>\d{8}T\d{6})Z)\.mseed$")
GAP_SAMPLES = 1.5                  # a jump of more than this many samples is logged as a gap
IDLE_CLOSE = 60.0                  # s: an append handle unused this long is closed
MAX_OPEN = 64                      # open append handles at most (least recently used closed first)
SILENT_AFTER = 300.0               # s without data from a station -> "stream silent" in the log
ERROR_LOG_EVERY = 600.0            # s: a failing recording logs its write error at most this often
PENDING_MAX_BYTES = 64 * 1024 ** 2  # records kept in memory per recording while writing fails
PERSIST_EVERY = 10.0               # s: byte counters / channel ends saved at most this often
DISK_CHECK_EVERY = 60.0
DISK_WARN_LOG_EVERY = 3600.0
DISK_WARN_BYTES = 5 * 1024 ** 3
DISK_WARN_FRACTION = 0.05
TICK = 5.0
UTC = dt.timezone.utc
HOURS_KNOWN = 500                  # hours whose project folders are kept in memory
PROJECT_MAX = 50                   # characters of a project folder's name at most
GECKO_TAIL = re.compile(r"(?:^|\s+-\s+)Kelunji Gecko(?: [0-9A-F]{8})?$")    # what gecko.py adds to a site name
NOT_IN_NAMES = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')                  # not allowed in a Windows file name
DEVICE_NAMES = re.compile(r"(?:CON|PRN|AUX|NUL|COM\d|LPT\d)(?:\..*)?$", re.I)     # reserved by Windows
RESAMPLE_PIECES = 4                # runs of one channel resampled at once (live + backfill)
RESAMPLE_IDLE = 60.0               # s: a run not continued this long (or 3 records' time) is finished
OUT_BATCH = 1000                   # resampled samples encoded together (full 512-byte records)
OUT_FLUSH = 60.0                   # s: resampled samples are written at least this often
REPEAT_WINDOW = 300.0              # s before the previous run's last written sample: not written again
COVER_MAX = 64                     # written intervals kept per folder, channel and rate
RATE_EPS = 1e-6


def period_start(t, minutes):
    """Start (epoch s) of the clock-aligned file period containing t."""
    step = minutes * 60
    return int(t // step) * step


def normal_rates(rates):
    """The sample-rate choice of a recording, checked: None (original rates), {"mode": "custom",
    "rate": sps} (resampled down to that rate), or the 2.6.0 choices {"mode": "high" | "low",
    "limit": sps} / {"mode": "only", "rates": [sps, ...]}. ValueError for the user otherwise."""
    if not rates:
        return None
    if not isinstance(rates, dict) or rates.get("mode") not in RATE_MODES:
        raise ValueError(f"unknown sample-rate choice {rates!r}")
    if rates["mode"] == "custom":
        try:
            rate = float(rates.get("rate"))
        except (TypeError, ValueError):
            raise ValueError("the custom sample rate must be a number") from None
        if not 0 < rate <= 5000:
            raise ValueError("the custom sample rate must be above 0 and at most 5000 sps")
        return {"mode": "custom", "rate": rate}
    if rates["mode"] == "only":
        try:
            got = sorted({round(float(r), 6) for r in rates.get("rates") or []}, reverse=True)
        except (TypeError, ValueError):
            raise ValueError("the sample rates must be numbers") from None
        if not got or any(r <= 0 for r in got):
            raise ValueError("choose at least one sample rate")
        return {"mode": "only", "rates": got}
    try:
        limit = float(rates.get("limit", RATE_LIMIT))
    except (TypeError, ValueError):
        raise ValueError("the sample-rate limit must be a number") from None
    if limit <= 0:
        raise ValueError("the sample-rate limit must be above 0")
    return {"mode": rates["mode"], "limit": limit}


def rate_wanted(rates, rate):
    """True when a channel of this sample rate is recorded under the choice `rates`."""
    if not rates or rates["mode"] == "custom":
        return True
    if rates["mode"] == "high":
        return rate >= rates["limit"] - 1e-9
    if rates["mode"] == "low":
        return rate < rates["limit"] - 1e-9
    return any(abs(rate - r) < 1e-6 * max(1.0, r) for r in rates["rates"])


def rates_text(rates):
    """The sample-rate choice in words: "all sample rates", "20 sps and more", ..."""
    if not rates:
        return "original sample rate"
    if rates["mode"] == "custom":
        return f"resampled to {rates['rate']:g} sps"
    if rates["mode"] == "high":
        return f"{rates['limit']:g} sps and more"
    if rates["mode"] == "low":
        return f"below {rates['limit']:g} sps"
    return "only " + ", ".join(f"{r:g}" for r in rates["rates"]) + " sps"


def custom_rate(rates):
    """The custom sample rate of a choice (sps), or None (original rates)."""
    return float(rates["rate"]) if rates and rates.get("mode") == "custom" else None


def custom_folder(folder, rate):
    """Where a recording resampled to `rate` writes: a folder of its own in the chosen one."""
    return os.path.join(folder, f"{rate:g} sps")


def file_name(code, p0, minutes):
    """'<code>_<YYYYMMDD>_<HHMM>_<HHMM>.mseed' for the period starting at p0 (UTC)."""
    d = dt.datetime.fromtimestamp(p0, UTC)
    e = dt.datetime.fromtimestamp(p0 + minutes * 60, UTC)
    end = "2400" if e.date() != d.date() else f"{e:%H%M}"
    return f"{code}_{d:%Y%m%d}_{d:%H%M}_{end}.mseed"


def legacy_name(code, p0):
    """The name SeisZone 1.7 and older gave the file of the period starting at p0."""
    return f"{code}__{dt.datetime.fromtimestamp(p0, UTC):%Y%m%dT%H%M%S}Z.mseed"


def station_of(sid):
    return ".".join(sid.split(".")[:2])


def project_folder(site, station):
    """The project folder of a station: its site name as a folder name Windows accepts, or
    `station` (NET.STA) when it has none."""
    name = " ".join(NOT_IN_NAMES.sub(" ", GECKO_TAIL.sub("", str(site or "").strip())).split())
    name = name[:PROJECT_MAX].strip(" .")
    return name + "_" if DEVICE_NAMES.match(name) else name or station


def day_folder(folder, t):
    """<folder>/<YYYY>/<MM>/<DD> of the UTC day of t."""
    d = dt.datetime.fromtimestamp(t, UTC)
    return os.path.join(folder, f"{d:%Y}", f"{d:%m}", f"{d:%d}")


def record_path(folder, sid, t, minutes, layout, site=""):
    """Path of the recording file that holds a record of channel `sid` starting at t; site: the
    station's site name, which gives the project folder."""
    p0 = period_start(t, minutes)
    station = station_of(sid)
    return os.path.join(day_folder(folder, p0), project_folder(site, station),
                        f"{dt.datetime.fromtimestamp(p0, UTC):%H}",
                        file_name(sid if layout == "channel" else station, p0, minutes))


def file_path(folder, sid, t, minutes, layout, legacy=False):
    """The path of record_path() in the folders of 2.7.7 and older, <NET.STA>/<YYYY-MM-DD>/, which
    the SeedLink server's disk buffer (packet_store) keeps (legacy: with the name SeisZone 1.7
    and older used)."""
    p0 = period_start(t, minutes)
    station = station_of(sid)
    code = sid if layout == "channel" else station
    name = legacy_name(code, p0) if legacy else file_name(code, p0, minutes)
    return os.path.join(folder, station, dt.datetime.fromtimestamp(p0, UTC).strftime("%Y-%m-%d"), name)


def stamp_time(stamp):
    """Epoch of a file name stamp 'YYYYMMDDTHHMMSS' (the Z is not part of the group)."""
    return dt.datetime.strptime(stamp, "%Y%m%dT%H%M%S").replace(tzinfo=UTC).timestamp()


def name_time(m):
    """Start (epoch) of the period of a file whose name matched FILE_RE (new or old name)."""
    if m.group("stamp"):
        return stamp_time(m.group("stamp"))
    return dt.datetime.strptime(m.group("day") + m.group("hm"), "%Y%m%d%H%M").replace(tzinfo=UTC).timestamp()


def _listed(path):
    """[(start, code, path)] of the recording files directly in a folder ([] when there is none)."""
    try:
        with os.scandir(path) as entries:
            return [(name_time(m), m.group("code"), e.path) for e in entries for m in [FILE_RE.match(e.name)] if m]
    except OSError:
        return []


def hour_files(folder, t):
    """[(start, code, path)] of every recording file of the UTC hour of t, all projects and stations."""
    day = day_folder(folder, t)
    try:
        with os.scandir(day) as entries:
            projects = [e.path for e in entries if e.is_dir()]
    except OSError:
        return []
    hour = f"{dt.datetime.fromtimestamp(t, UTC):%H}"
    return [f for p in projects for f in _listed(os.path.join(p, hour))]


def old_day_files(folder, station, day):
    """[(start, code, path)] of a station's files of a UTC day (datetime.date) in the folders of
    2.7.7 and older."""
    return _listed(os.path.join(folder, station, day.isoformat()))


def recording_files(folder, station, t0, t1, by_hour=hour_files, by_day=old_day_files):
    """[(start, code, path)] of the files of a station whose period begins in [t0, t1), in the
    folders of every version. Only the days and hours of that span are looked at, so years of
    recordings do not slow this down. by_hour / by_day: the listings, e.g. from a cache."""
    out = []
    day = dt.datetime.fromtimestamp(t0, UTC).date()
    while day <= dt.datetime.fromtimestamp(t1, UTC).date():
        out += by_day(folder, station, day)
        day += dt.timedelta(days=1)
    for hour in range(period_start(t0, 60), int(np.ceil(t1)), 3600):
        out += by_hour(folder, hour)
    return [f for f in out if t0 <= f[0] < t1 and (f[1] == station or f[1].startswith(station + "."))]


def _both_times(t):
    return f"{mseed.fmt_time(t, local=True)} local / {mseed.fmt_time(t)}"


def _size(n):
    if n < 1024 ** 2:
        return f"{n / 1024:.1f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.2f} GB"


class _Session:
    """One recording. Persistent fields are saved in State["recordings"]; the rest is runtime."""

    SAVED = ("id", "name", "folder", "sids", "rates", "file_minutes", "layout", "started", "stopped", "state",
             "files", "bytes", "last_write", "last_file", "last_end", "out_end")

    def __init__(self, **kw):
        self.id = kw["id"]
        self.name = kw.get("name") or kw["id"]
        self.folder = kw["folder"]
        self.sids = list(kw["sids"]) if kw.get("sids") is not None else None
        try:
            self.rates = normal_rates(kw.get("rates"))
        except ValueError:
            self.rates = None                             # an unreadable saved choice: every rate
        self.file_minutes = int(kw.get("file_minutes", 60))
        self.layout = kw.get("layout", "channel")
        self.started = float(kw.get("started") or time.time())
        self.stopped = kw.get("stopped")
        self.state = kw.get("state", "recording")
        self.files = int(kw.get("files", 0))
        self.bytes = int(kw.get("bytes", 0))
        self.last_write = float(kw.get("last_write", 0.0))
        self.last_file = kw.get("last_file", "")
        self.last_end = dict(kw.get("last_end") or {})    # sid -> end of the newest record written
        self.sid_set = set(self.sids) if self.sids is not None else None
        self.last_error = ""
        self.error_logged = 0.0
        self.pending = collections.deque()                # (path, raw) not written yet (write error)
        self.pending_bytes = 0
        self.dropped = 0                                  # records lost because pending was full
        self.arrival = {}                                 # station -> wall time of the newest record
        self.silent = set()                               # stations reported silent
        self.paths = {}                                   # (sid, period) -> file path
        self.custom = custom_rate(self.rates)             # resampled to this rate (None: original)
        self.out_end = dict(kw.get("out_end") or {})      # sid -> end of the newest resampled record
        self.pieces = {}                                  # sid -> [_Piece] being resampled
        self.out_seq = {}                                 # sid -> next record number of resampled records
        self.noted = set()                                # channels noted once (own rate kept)

    @property
    def active(self):
        return self.state == "recording"

    def wants(self, sid, rate=None):
        if self.sid_set is not None:
            return sid in self.sid_set
        return rate is None or rate_wanted(self.rates, rate)

    def out_rate(self, rate):
        """The rate a channel of this rate is resampled to, or None: written as it came."""
        if self.custom is None or rate <= self.custom * (1 + RATE_EPS) or rate > MAX_RATE_IN:
            return None                  # written as it came (never raised; nothing absurd resampled)
        return self.custom

    def saved(self):
        return {k: getattr(self, k) for k in self.SAVED}

    def public(self):
        d = self.saved()
        del d["last_end"]
        d["sids"] = list(self.sids) if self.sids is not None else None
        d["last_error"] = self.last_error
        d["pending"] = len(self.pending)
        return d


def _cover_add(lst, a, b):
    """Note the sample indices [a, b) as written: lst stays sorted and merged, at most COVER_MAX
    intervals (the oldest go first)."""
    if b <= a:
        return
    lst.append([a, b])
    lst.sort()
    merged = []
    for x, y in lst:
        if merged and x <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], y)
        else:
            merged.append([x, y])
    lst[:] = merged[-COVER_MAX:]


class _Piece:
    """One run of a channel being resampled (custom sample rate): its Resampler and the resampled
    samples waiting to be written (the first at index k on the output grid)."""

    __slots__ = ("rs", "used", "since", "span", "k", "y")

    def __init__(self, rs, now):
        self.rs, self.used, self.since, self.span = rs, now, now, 0.0
        self.k, self.y = None, []


class RecordingManager:
    """Recordings of hub data into miniSEED period files (plan.md 5.11)."""

    def __init__(self, hub, state, folder_default, background=True):
        self.hub = hub
        self.state = state
        self.folder_default = folder_default
        self.lock = threading.RLock()
        self._sessions = []
        self._handles = {}            # path -> [file object, last use (wall time)]
        self._persisted = 0.0
        self._dirty = False
        self._disk_checked = 0.0
        self._disk_warned = {}        # folder -> wall time of the last warning in its log
        self._unreadable = []         # state entries that are not understood: saved back unchanged
        self._seen_paths = set()      # files this run has appended to (or created)
        self._existing = {}           # path -> record keys already in a file that existed before
        self._projects = collections.OrderedDict()   # (folder, hour) -> {station: its project folder}
        self._covered = {}            # (folder, sid, rate) -> [[a, b)] resampled sample indices written
        for d in state.get("recordings", []) or []:
            try:
                s = _Session(**d)
            except (KeyError, TypeError, ValueError):
                log.error("recording entry in the state file is unreadable, kept as it is: %r", d)
                self._unreadable.append(d)
                continue
            self._sessions.append(s)
            if s.active and s.custom is not None:
                for sid, end in s.out_end.items():       # what the previous run wrote last
                    hi = int(round(float(end) * s.custom))
                    lo = int(np.ceil((float(end) - REPEAT_WINDOW) * s.custom - RATE_EPS))
                    _cover_add(self._covered.setdefault((s.folder, sid, round(s.custom, 6)), []), lo, hi)
            if s.active:
                now = time.time()
                for station in self._stations_of(s):
                    s.arrival[station] = now
                self._rec_log(s, "SeismoVerse restarted - recording continues")
                log.info("recording %r continues -> %s", s.name, s.folder)
        hub.add_listener(self.on_record)
        self._stop = threading.Event()
        self._thread = None
        if background:
            self._thread = threading.Thread(target=self._loop, name="seiszone-recorder", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------------ user interface side
    def start(self, name, folder=None, sids=None, file_minutes=60, layout="channel", rates=None):
        """Start a recording; returns its id. sids=None records every channel, including channels
        that appear later - only those of the sample rates chosen by `rates` (see normal_rates),
        when given. ValueError for bad arguments or a folder that cannot be created."""
        rates = normal_rates(rates)
        if sids is not None and custom_rate(rates) is None:
            rates = None                       # a list of channels: the 2.6.0 rate choices do not apply
        file_minutes = int(file_minutes)
        if file_minutes not in FILE_MINUTES:
            raise ValueError("the file length must be 15, 30 or 60 minutes")
        if layout not in LAYOUTS:
            raise ValueError(f"unknown file layout {layout!r}")
        if sids is not None:
            sids = sorted({str(s) for s in sids})
            if not sids:
                raise ValueError("no channels selected")
            bad = [s for s in sids if s.count(".") != 3]
            if bad:
                raise ValueError(f"not a channel id (NET.STA.LOC.CHA): {', '.join(bad)}")
        folder = os.path.abspath(folder or self.folder_default)
        if custom_rate(rates) is not None:
            folder = custom_folder(folder, custom_rate(rates))
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            raise ValueError(f"the recording folder cannot be created: {folder} ({e})") from None
        now = time.time()
        rid = dt.datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:4]
        s = _Session(id=rid, name=(name or "").strip() or rid, folder=folder, sids=sids, rates=rates,
                     file_minutes=file_minutes, layout=layout, started=now)
        with self.lock:
            for station in self._stations_of(s):
                s.arrival[station] = now
            self._sessions.append(s)
            chans = ("all channels (also channels that appear later)" + ("" if rates is None or custom_rate(rates)
                                                                           else f" of {rates_text(rates)}")
                     if sids is None else ", ".join(sids))
            self._rec_log(s, f"RECORDING STARTED  id={rid}")
            self._rec_log(s, f"  channels   : {chans}")
            self._rec_log(s, f"  file length: {file_minutes} min (aligned to the clock, UTC)")
            self._rec_log(s, "  layout     : " + ("one file per channel" if layout == "channel"
                                                   else "one file per station (all its channels)"))
            self._rec_log(s, f"  folder     : {folder}")
            self._rec_log(s, "  folders    : year / month / day / project (site name) / hour, UTC")
            if s.custom is not None:
                self._rec_log(s, f"  sample rate: {s.custom:g} sps - faster channels low-pass filtered and "
                                 "resampled to it; a channel at this rate or slower is written as it comes")
            else:
                self._rec_log(s, "  sample rate: original (every record as the instrument sent it)")
            self._persist(force=True)
        log.info("recording %r started: %s, %s, %d min files -> %s", s.name, chans, rates_text(rates),
                 file_minutes, folder)
        return rid

    def stop(self, rid):
        """Stop a recording (its files stay). Returns False if it was not recording."""
        with self.lock:
            s = self._find(rid)
            if s is None or not s.active:
                return False
            self._finish_runs(s, time.time())
            self._retry_pending(s)
            s.state, s.stopped = "stopped", time.time()
            self._close_handles()
            lost = f", {s.dropped} records could not be written" if s.dropped else ""
            if s.pending:
                lost += f", {len(s.pending)} records still unwritten ({s.last_error})"
            self._rec_log(s, f"RECORDING STOPPED  files={s.files}  data={_size(s.bytes)}  "
                             f"({_both_times(s.started)} -> {_both_times(s.stopped)}){lost}")
            self._persist(force=True)
        log.info("recording %r stopped (%d files, %s)", s.name, s.files, _size(s.bytes))
        return True

    def sessions(self):
        with self.lock:
            return [s.public() for s in self._sessions]

    def flush(self):
        """Save the recordings state now (the data itself is written on arrival)."""
        with self.lock:
            for s in self._sessions:
                if s.active and s.pending:
                    self._retry_pending(s)
            self._persist(force=True)

    def close(self):
        """Close all files and save the state. Active recordings stay active: they continue the
        next time SeisZone starts. Records that still cannot be written are reported (program
        log and recording_log.txt) and the channel ends set back, so the next start logs the hole."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.hub.remove_listener(self.on_record)
        with self.lock:
            for s in self._sessions:
                if s.active and s.pieces:
                    self._finish_runs(s, time.time())
                if s.active and s.pending:
                    self._retry_pending(s)
                if s.active and s.pending:
                    self._report_lost(s, list(s.pending), "SeismoVerse closing")
                    s.pending.clear()
                    s.pending_bytes = 0
            self._close_handles()
            self._persist(force=True)

    def disk_status(self, folder=None):
        """(free bytes, warning text or None) for the drive of `folder`."""
        folder = os.path.abspath(folder or self.folder_default)
        probe = folder
        while not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        try:
            u = shutil.disk_usage(probe)
        except OSError as e:
            return 0, f"The free space of {folder} cannot be read ({e})."
        if u.free < DISK_WARN_BYTES or u.free < u.total * DISK_WARN_FRACTION:
            pct = 100.0 * u.free / u.total if u.total else 0.0
            return u.free, (f"Low disk space for {folder}: {u.free / 1024 ** 3:.1f} GB free of "
                            f"{u.total / 1024 ** 3:.0f} GB ({pct:.1f} %). SeismoVerse never deletes "
                            f"recordings - free up space or choose another folder.")
        return u.free, None

    # ------------------------------------------------------------------ engine side
    def on_record(self, rec, source_id=""):
        """Hub listener: append the record to every active recording that wants its channel."""
        if rec.rate <= 0 or rec.nsamp <= 0:
            return
        now = time.time()
        with self.lock:
            written = set()  # two recordings into the same folder never append a record twice
            for s in self._sessions:
                if s.active and s.wants(rec.sid, rec.rate):
                    self._take(s, rec, now, written)
            if self._dirty and now - self._persisted >= PERSIST_EVERY:
                self._persist()

    def _take(self, s, rec, now, written):
        sid, station = rec.sid, rec.station
        if station in s.silent:
            s.silent.discard(station)
            gone = now - s.arrival.get(station, now)
            self._rec_log(s, f"{station}: data back after {gone / 60:.1f} min without data")
        s.arrival[station] = now
        out_rate = s.out_rate(rec.rate)
        path = None
        if out_rate is None:
            path = self._path(s, sid, rec.start)
            if self._already_in(path, rec):   # resent after a crash: in the file already
                if rec.end > s.last_end.get(sid, rec.end - 1):
                    s.last_end[sid] = rec.end
                return
        prev = s.last_end.get(sid)
        if prev is None:
            how = f", resampled to {out_rate:g} sps" if out_rate is not None else ""
            self._rec_log(s, f"{sid}: first data, {rec.rate:g} sps{how}, from {mseed.fmt_time(rec.start, ms=True)}")
            if s.custom is not None and out_rate is None and rec.rate < s.custom * (1 - RATE_EPS) \
                    and sid not in s.noted:
                s.noted.add(sid)
                self._rec_log(s, f"{sid} sends {rec.rate:g} sps, less than the custom {s.custom:g} sps: written at "
                                 "its own rate (a sample rate is never raised)")
        elif rec.start > prev + GAP_SAMPLES / rec.rate:
            gap = rec.start - prev
            self._rec_log(s, f"GAP {sid}: {gap:.3f} s ({round(gap * rec.rate)} samples) from "
                             f"{mseed.fmt_time(prev, ms=True)} to {mseed.fmt_time(rec.start, ms=True)}")
        if prev is None or rec.end > prev:
            s.last_end[sid] = rec.end
        if out_rate is not None:
            self._resample(s, rec, out_rate, now)
            return
        if path in written:
            return
        written.add(path)
        self._write(s, [(path, rec.raw)], now)

    def _path(self, s, sid, t):
        """The file of recording s for a record of channel sid starting at t (kept per period)."""
        p0 = period_start(t, s.file_minutes)
        path = s.paths.get((sid, p0))
        if path is None:
            if len(s.paths) > 2000:
                s.paths.clear()
            old = [file_path(s.folder, sid, p0, s.file_minutes, s.layout, legacy) for legacy in (False, True)]
            path = next((p for p in old if os.path.exists(p)), None)    # begun by an older version: goes on there
            if path is None:
                path = record_path(s.folder, sid, p0, s.file_minutes, s.layout, self._project(s.folder, sid, p0))
            s.paths[(sid, p0)] = path
        return path

    def _project(self, folder, sid, t):
        """The project folder of a channel's station for the hour of t: the one that holds files of
        the station and hour already, else the one of its site name now."""
        key = (folder, period_start(t, 60))
        known = self._projects.get(key)
        if known is None:
            known = self._projects[key] = {
                station_of(code): os.path.basename(os.path.dirname(os.path.dirname(path)))
                for _t, code, path in hour_files(folder, t)}
            while len(self._projects) > HOURS_KNOWN:
                self._projects.popitem(last=False)
        station = station_of(sid)
        if station not in known:
            known[station] = project_folder(self.hub.description(station), station)
        return known[station]

    # ------------------------------------------------------------------ custom sample rate
    def _resample(self, s, rec, rate, now):
        """Feed a record to the run of its channel it continues (or a new run: a gap, older data
        from a backfill) and write what is ready."""
        sid = rec.sid
        pieces = s.pieces.setdefault(sid, [])
        tol = 0.5 / rec.rate
        same = [p for p in pieces if abs(p.rs.rate_in - rec.rate) <= RATE_EPS * rec.rate]
        for p in [p for p in pieces if p not in same]:      # the instrument's rate changed
            self._end_piece(s, sid, p, now)
        piece = next((p for p in same if abs(p.rs.next_in - rec.start) <= tol), None)
        if piece is None:
            before = [p for p in same if p.rs.next_in < rec.start - tol]
            if before:          # a gap after the run this record would have continued: that run ends
                self._end_piece(s, sid, max(before, key=lambda p: p.rs.next_in), now)
            while len(s.pieces.get(sid, [])) >= RESAMPLE_PIECES:
                self._end_piece(s, sid, min(s.pieces[sid], key=lambda p: p.used), now)
            try:
                piece = _Piece(Resampler(rec.rate, rate, rec.start), now)
            except ValueError as e:     # a filter far too long for this pair of rates: as it came
                if sid not in s.noted:
                    s.noted.add(sid)
                    self._rec_log(s, f"{sid}: {e}; written at its own rate")
                path = self._path(s, sid, rec.start)
                self._write(s, [(path, rec.raw)], now)
                return
            s.pieces.setdefault(sid, []).append(piece)
        piece.used = now
        piece.span = max(rec.end - rec.start, 0.0)
        # decoded here without keeping the samples on the record (the hub's ring holds raw bytes only)
        k, y = piece.rs.feed(mseed.decode_samples(rec))
        self._out(s, sid, piece, k, y, now, final=False)

    def _end_piece(self, s, sid, piece, now):
        k, y = piece.rs.finish()
        self._out(s, sid, piece, k, y, now, final=True)
        lst = s.pieces.get(sid) or []
        if piece in lst:
            lst.remove(piece)
        if not lst:
            s.pieces.pop(sid, None)

    def _finish_runs(self, s, now):
        for sid, lst in list(s.pieces.items()):
            for piece in list(lst):
                self._end_piece(s, sid, piece, now)

    def _out(self, s, sid, piece, k, y, now, final):
        """Add resampled samples (sample j at (k + j) / rate) to the run's waiting ones and write
        those that are ready: whole records once OUT_BATCH are waiting, everything at the end of a
        file period, after OUT_FLUSH s and when the run ends."""
        if y is not None and len(y):
            if piece.k is None or not piece.y:
                piece.k, piece.y = k, [np.asarray(y)]
            else:
                piece.y.append(np.asarray(y))
        if not piece.y:
            return
        y = np.concatenate(piece.y) if len(piece.y) > 1 else piece.y[0]
        rate = s.custom
        while y.size:
            t0 = piece.k / rate
            boundary = period_start(t0, s.file_minutes) + s.file_minutes * 60
            n_b = int(np.ceil(boundary * rate - RATE_EPS)) - piece.k     # samples before the boundary
            if 0 < n_b < y.size:
                part, everything = y[:n_b], True
            elif final or y.size / rate >= OUT_FLUSH or now - piece.since >= OUT_FLUSH:
                part, everything = y, True
            elif y.size >= OUT_BATCH:
                part, everything = y, False
            else:
                break
            used = self._write_resampled(s, sid, piece.k, part, rate, now, everything)
            if not used:
                break
            piece.k += used
            piece.since = now
            y = y[used:]
        piece.y = [y] if y.size else []

    def _write_resampled(self, s, sid, k, values, rate, now, everything):
        """Encode resampled samples (the first at k / rate) as Steim2 records and write them;
        everything=False keeps the last, not yet full record's samples for later. Returns the
        number of samples used (written or skipped)."""
        n = len(values)
        cov = self._covered.setdefault((s.folder, sid, round(rate, 6)), [])
        for a, b in cov:
            if a <= k < b:
                return min(n, b - k)      # written already (another recording here, or before a restart)
        nxt = min((a for a, _b in cov if a > k), default=None)
        if nxt is not None and nxt < k + n:
            values = values[:nxt - k]     # only up to what is written already: this part completely
            everything = True
        counts = to_counts(values)
        net, sta, loc, cha = sid.split(".")
        rfac, rmul = mseed.seed_rate(rate)
        seq = s.out_seq.get(sid, 1)
        data, _nxt = mseed.encode_segment(net, sta, loc, cha, rfac, rmul, k / rate, counts.tolist(),
                                          seq_start=seq)
        recs = [data[i:i + 512] for i in range(0, len(data), 512)]
        if not everything:
            if len(recs) < 2:
                return 0
            recs = recs[:-1]                 # the last record may not be full: its samples wait
        items, pos = [], k
        for raw in recs:
            ns = int.from_bytes(raw[30:32], "big")
            items.append((self._path(s, sid, pos / rate), raw))
            pos += ns
        s.out_seq[sid] = seq + len(recs)
        s.out_end[sid] = max(s.out_end.get(sid, 0.0), pos / rate)
        _cover_add(cov, k, pos)
        self._write(s, items, now)
        return pos - k

    def _write(self, s, items, now):
        """Append items [(path, raw)] after any still pending ones (oldest first). On a write
        error the session keeps running: the unwritten records wait in memory (bounded) and are
        retried with the next record. O(1) per record however many are waiting."""
        for item in items:
            s.pending.append(item)
            s.pending_bytes += len(item[1])
        try:
            while s.pending:
                path, raw = s.pending[0]
                self._append(s, path, raw, now)
                s.pending.popleft()
                s.pending_bytes -= len(raw)
        except (OSError, ValueError) as e:
            s.last_error = f"{type(e).__name__}: {e}"
            lost = []
            while s.pending_bytes > PENDING_MAX_BYTES and len(s.pending) > 1:
                item = s.pending.popleft()
                s.pending_bytes -= len(item[1])
                s.dropped += 1
                lost.append(item)
            if lost:
                self._report_lost(s, lost, "no memory left for unwritten records", quiet=True)
            if now - s.error_logged >= ERROR_LOG_EVERY:
                s.error_logged = now
                log.error("recording %r: writing failed (%s) - will retry with the next data; "
                          "%d records waiting", s.name, s.last_error, len(s.pending))
                self._rec_log(s, f"WRITE FAILED: {s.last_error} - retrying with the next data")
            return
        if s.last_error:
            log.info("recording %r: writing works again", s.name)
            self._rec_log(s, "writing works again" + (f" ({s.dropped} records were lost while it failed)"
                                                      if s.dropped else ""))
        s.pending_bytes, s.last_error = 0, ""

    def _report_lost(self, s, items, why, quiet=False):
        """Records that will never be written: say which time span is missing per channel and
        set the channel's end back, so the hole is logged as a GAP by the next record (also
        after a restart, as last_end is saved). quiet: only the first loss of a write error
        is logged (records are dropped one by one while the memory stays full)."""
        spans = {}
        for _path, raw in items:
            res = mseed.parse_record(raw, 0, check=False)
            if not isinstance(res, tuple):
                continue
            r = res[0]
            a, b = spans.get(r.sid, (r.start, r.end))
            spans[r.sid] = (min(a, r.start), max(b, r.end))
        for sid, (a, _b) in spans.items():
            if sid in s.last_end:
                s.last_end[sid] = min(s.last_end[sid], a)
        self._dirty = True
        if quiet and s.dropped > len(items):
            return
        text = "; ".join(f"{sid} {mseed.fmt_time(a, ms=True)} to {mseed.fmt_time(b, ms=True)}"
                         for sid, (a, b) in sorted(spans.items()))
        msg = f"{why}: {len(items)} records could not be written and are lost ({s.last_error}): {text}"
        log.error("recording %r: %s", s.name, msg)
        self._rec_log(s, "LOST " + msg)

    def _retry_pending(self, s):
        if s.pending:
            self._write(s, [], time.time())

    def _already_in(self, path, rec):
        """True when `rec` is already in a file that existed before this run appended to it."""
        if path not in self._seen_paths:
            self._seen_paths.add(path)
            if len(self._seen_paths) > 20000:
                self._seen_paths = {path}
            keys = set()
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
                keys = {(r.sid, round(r.start, 3), r.nsamp) for r in mseed.iter_records(data)}
            except OSError:
                pass   # a new file (or unreadable: appending then fails and is reported)
            if keys:
                self._existing[path] = keys
        keys = self._existing.get(path)
        if keys is None:
            return False
        key = (rec.sid, round(rec.start, 3), rec.nsamp)
        if key in keys:
            return True
        keys.add(key)
        return False

    def _append(self, s, path, raw, now):
        h = self._handles.get(path)
        if h is None:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            is_new = not os.path.exists(path)
            if len(self._handles) >= MAX_OPEN:   # make room first: the new handle is never closed
                oldest = min(self._handles, key=lambda p: self._handles[p][1])
                self._close_handle(oldest)
            # unbuffered: every write goes to the operating system at once, so a crash of
            # SeisZone loses nothing that was received
            fh = open(path, "ab", buffering=0)
            h = self._handles[path] = [fh, now]
            if is_new:
                s.files += 1
                s.last_file = path
                self._rec_log(s, f"new file {os.path.relpath(path, s.folder)}")
                self._dirty = True
                self._persisted = 0.0   # a new file is saved in the state at once
        fh = h[0]
        size = os.fstat(fh.fileno()).st_size
        try:
            n = fh.write(raw)
            if n != len(raw):
                raise OSError(f"only {n} of {len(raw)} bytes written (disk full?)")
        except OSError:
            self._close_handle(path, truncate_to=size)   # never leave half a record in the file
            raise
        h[1] = now
        s.bytes += len(raw)
        s.last_write = now
        self._dirty = True

    # ------------------------------------------------------------------ housekeeping
    def _loop(self):
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception:
                log.exception("recorder housekeeping failed")

    def tick(self, now=None):
        """Close idle files, report silent streams, check the disk, save the state."""
        now = time.time() if now is None else now
        with self.lock:
            for path in [p for p, h in self._handles.items() if now - h[1] >= IDLE_CLOSE]:
                self._close_handle(path)
            active = [s for s in self._sessions if s.active]
            for s in active:
                for station, t in s.arrival.items():
                    if station not in s.silent and now - t > SILENT_AFTER:
                        s.silent.add(station)
                        self._rec_log(s, f"{station}: stream silent for > {SILENT_AFTER / 60:.0f} min "
                                         f"(last data received {_both_times(t)})")
                for sid, lst in list(s.pieces.items()):
                    for piece in list(lst):
                        if now - piece.used > max(RESAMPLE_IDLE, 3 * piece.span):
                            self._end_piece(s, sid, piece, now)      # not continued: finished
                        else:
                            self._out(s, sid, piece, piece.k, None, now, final=False)
                if s.pending:
                    self._retry_pending(s)
            if now - self._disk_checked >= DISK_CHECK_EVERY:
                self._disk_checked = now
                for folder in {s.folder for s in active}:
                    _free, warn = self.disk_status(folder)
                    if warn and now - self._disk_warned.get(folder, 0.0) >= DISK_WARN_LOG_EVERY:
                        self._disk_warned[folder] = now
                        log.warning(warn)
                        for s in active:
                            if s.folder == folder:
                                self._rec_log(s, "WARNING " + warn)
            if self._dirty:
                self._persist()

    # ------------------------------------------------------------------ helpers
    def _find(self, rid):
        for s in self._sessions:
            if s.id == rid:
                return s
        return None

    @staticmethod
    def _stations_of(s):
        return sorted({".".join(sid.split(".")[:2]) for sid in s.sids}) if s.sids is not None else []

    def _close_handle(self, path, truncate_to=None):
        h = self._handles.pop(path, None)
        self._existing.pop(path, None)   # the resend after a restart is over by then
        if h is None:
            return
        try:
            if truncate_to is not None:
                h[0].truncate(truncate_to)
        except OSError:
            log.warning("could not remove a partly written record from %s", path)
        try:
            h[0].close()
        except OSError:
            pass

    def _close_handles(self):
        for path in list(self._handles):
            self._close_handle(path)

    def _persist(self, force=False):
        self.state.set("recordings", self._unreadable + [s.saved() for s in self._sessions])
        self._dirty = False
        self._persisted = time.time()
        if force:
            self.state.flush()

    def _rec_log(self, s, text, t=None):
        line = f"{_both_times(t or time.time())}  [{s.name}] {text}\n"
        try:
            with open(os.path.join(s.folder, LOG_NAME), "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass  # the folder is unusable: the write error itself is reported via last_error
