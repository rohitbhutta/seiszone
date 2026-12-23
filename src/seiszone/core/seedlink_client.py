"""SeedLink 3 client: receives miniSEED records from a SeedLink server (Guralp Fortimus on
18000, any public or private SeedLink server, another SeisZone) and hands them to the hub.

Negotiation (multi-station mode, one block per configured station):

    HELLO                       -> 2 lines (software, organization)
    STATION sta net             -> OK | ERROR (station not on this server: skipped, noted)
    SELECT x                    -> OK | ERROR, one per selector of the station
    DATA <last seq + 1> <time>  -> OK | ERROR (some servers refuse it: DATA <seq>, then DATA)
    END                         -> the server streams "SL" + 6 hex digits + 512-byte record

With no stations configured the uni-station form is used (SELECTs, then DATA starts the stream
at once). The last sequence number received per station and the end time of that record are kept
in State, so after a restart or a lost VPN the server sends exactly what was missed (while it
still holds it); the time ("DATA n begin", as libslink sends it) lets a server whose numbers no
longer match start at the right packet.

Live first, then what is missing. A SeedLink server sends what a client missed oldest first, so
over a slow line the newest sample stayed hours old until all of it had come. When the resume
position is older than LIVE_FIRST seconds, or there is none (a new station: its last day,
BACKFILL_SECONDS), the main connection asks for plain DATA - live at once - and the missed time
is noted in State (GAPS). The task _older_data fetches it beside the live data (rewritten in
2.7.6; until then one connection asked for the whole time, oldest first, so a viewer stayed
empty before the moment of connecting for as long as that took):

  * once per start, longer holes of the last day are added to the list (_old_holes)
  * a channel that is new here while its station is not gets its last day too, alone (_new_channels)
  * rounds of NEWEST_FIRST, each over a second connection with TIME <begin>: the last 15 minutes
    first, then the hour, the four hours, the rest. A round ends where the live data began, or
    when every channel is past the end of the piece. Progress is saved: a restart goes on there
  * a lost connection is not the end: the same piece is asked for again
  * a server that refuses TIME tells the number of its oldest packet with INFO; DATA <number>
  * a Guralp unit often holds only minutes to hours in its SeedLink buffer: what is still missing
    then comes from its memory card, over its web page (card_fill.py)

Keep-alive "INFO ID" after KEEPALIVE seconds without data; the connection is dropped and made
again after SILENT_RECONNECT seconds without any byte. run() never raises.
"""

import asyncio
import fnmatch
import logging
import re
import time
import xml.etree.ElementTree as ET
from collections import deque

from . import mseed, probe, utc_clock
from .card_fill import CardFill, span_text
from .coverage import Spans, common, joined
from .hub import FUTURE_LIMIT
from .links import CONNECTED, CONNECTING, ERROR, STOPPED, Link

log = logging.getLogger("seiszone")

PACKET = 520                 # "SL" + 6 hex digits + 512-byte record
BACKFILL_SECONDS = 24 * 3600  # history asked for the first time a station is read (TIME)
LIVE_FIRST = 120             # a resume position older than this: live data first, the gap behind it
GAPS = "seedlink_gaps"       # State key: {"<source id>|<station>": what is still to fetch (_pieces)}
NEWEST_FIRST = (900, 3600, 4 * 3600)   # s of missed data per round, the newest first; then all the rest
SHORT_REST = 60              # s: a rest shorter than this is fetched with the piece before it
OVERRUN = 60                 # s a fetch reads past the end of its piece (channels are not sent in step)
SHORTEST = 2.0               # s: a shorter hole is no reason to ask for a piece again
OLD_HOLE = 10.0              # s: a longer hole of the last day is asked for again at the next start
OLD_HOLES = 8                # in at most so many pieces: each costs a connection
NEW_CHANNEL = 900            # s: a new channel that lacks so much of its station's time gets its own fetch
NEW_LOOK = 10.0              # s between two looks for one
FILLS_LATER = ("seismoverse", "seiszone")   # servers (HELLO) that fetch older data behind the live ones
BACKFILL_MARGIN = 300        # s the saved begin time stays behind the fetch (long low-rate records)
BACKFILL_IDLE = 90           # s without a packet before a fetch counts as finished
BACKFILL_RETRY = 30          # s before a failed fetch is tried again
TRIES = 3                    # rounds in a row without anything new before the fetch is left for later
TRY_LATER = 900              # s until then
ROUND_PAUSE = 0.2            # s between two rounds (a unit closes the old connection first)
LIVE_IDS = 1000              # first live records remembered per station (where a fetch ends)
LATEST = 1000                # latest records remembered, live and of a fetch (where the two meet)
INFO_MAX = 4 << 20
LIVE_WAIT = 20               # s a fetch waits for the live connection's first record of its stations
MASK = 0xFFFFFF
CONNECT_TIMEOUT = 15
REPLY_TIMEOUT = 30           # one answer during negotiation
KEEPALIVE = 60               # seconds without data -> INFO ID
SILENT_RECONNECT = 180       # seconds without any byte -> reconnect
POLL = 5                     # read timeout, so the silence checks run
UNI = "*"                    # State key of the resume position in uni-station mode
HEX6 = re.compile(rb"[0-9A-Fa-f]{6}")


class SeedLinkError(Exception):
    """The server is no SeedLink server, or refused what was asked."""


class _AskAgain(Exception):
    """The fetch starts over at once with other commands (the server refused some)."""


class _Job:
    """One station's part of a fetch: [begin, end) (end None: up to the live data); others: what
    stays to be fetched after it. through: read all the server holds from `begin` on, in whatever
    order it has it (_read_through)."""

    __slots__ = ("begin", "end", "others", "through", "done", "added", "newest", "before", "past", "taken")

    def __init__(self, begin, end, others, through=False):
        self.begin, self.end, self.others, self.through = begin, end, others, through
        self.done, self.added, self.newest = False, 0, begin
        self.before, self.past = set(), set()      # channels seen before / after the end
        self.taken = deque(maxlen=LATEST)          # (channel, start) of the latest new records


def with_open_piece(pieces, begin):
    """pieces [[begin, end]] with everything from `begin` on added."""
    keep = [p for p in pieces if p[1] is not None and p[1] < begin]
    return keep + [[min([begin] + [p[0] for p in pieces[len(keep):]]), None]]


def alone(key):
    """True for the State key of one channel ("NET.STA.LOC.CHA"), fetched without the others of its station."""
    return key.count(".") == 3


def oldest_packet(xml, key):
    """begin_seq of a station ("NET.STA", wildcards allowed; "*" the first one) in INFO XML, or None."""
    net, _dot, sta = key.partition(".")
    try:
        for st in ET.fromstring(xml).iter("station"):
            if key == UNI or (fnmatch.fnmatchcase(st.get("name") or "", sta)
                              and fnmatch.fnmatchcase(st.get("network") or "", net)):
                seq = (st.get("begin_seq") or "").strip()
                if HEX6.fullmatch(seq.encode("ascii", "replace")):
                    return int(seq, 16)
    except ET.ParseError:
        pass
    return None


def _ok(reply, command):
    """True for OK, False for ERROR; anything else is a protocol error."""
    up = reply.upper()
    if up.startswith("OK"):
        return True
    if up.startswith("ERROR"):
        return False
    raise SeedLinkError(f"unexpected answer {reply!r} to {command}")


def wire_selector(sel):
    """A selector as sent to the server. SeedLink selectors are [LL]CCC[.T]: a two-character
    location or none. Units whose location code is one character ("1", padded "1 " in the data:
    Minimus Lite and older Minimus) were given "1HH?", which they refuse ("refused selector 1HH?",
    every reconnect of Tuljapur until 1.6.0). The location's second character becomes "?", which
    matches the padding: "1HH?" -> "1?HH?" (checked read-only on Tuljapur: OK, its HH? channels)."""
    sel = str(sel).strip()
    neg = "!" if sel.startswith("!") else ""
    base, dot, typ = sel[len(neg):].partition(".")
    if len(base) == 4:
        base = base[0] + "?" + base[1:]
    return neg + base + dot + typ


class SeedLinkClient(Link):
    kind = "seedlink"

    def __init__(self, src, hub, state=None):
        super().__init__(src, hub, state)
        self.name = src.get("name") or self.address
        self.server = ""          # banner line of the server
        self.organization = ""
        self.bad = 0              # packets whose record did not decode (skipped)
        self.garbage = 0          # bytes skipped while looking for the next packet
        self.missing = []         # configured stations the server does not have
        self._keys = {}           # "NET.STA" of a record -> State key (configured station)
        self._patterns = []       # [(net, sta, key)] of the stations accepted by the server
        self._uni_retry = []      # uni-station: DATA commands to send after an ERROR
        self._last_data = self._last_byte = self._last_keepalive = 0.0
        self._live_ids = {}       # State key -> {(channel, start)}: the first live records of this connection
        self._live_new = {}       # State key -> (channel, start) of the latest live records
        self._live_seq = {}       # State key -> packet number of the first live record
        self._live_last = {}      # State key -> monotonic time of the last live record
        self._no_time = set()     # State keys of stations this server refuses TIME for
        self._fetch_seq = {}      # their packet number where the next fetch begins
        self._card = None         # CardFill of a unit with a memory card
        self._looked = False      # _old_holes: once per start
        self._asked = {}          # State key -> from when on missed data were asked for
        self._through = {}        # State key -> times read through without anything new (_read_through)
        self._read_until = {}     # State key -> when that was last done
        self._oldest = {}         # State key -> time of the oldest record a fetch has met
        self._known = None        # channels that are not new here (_new_channels)
        self._fetched = {}        # State key -> Spans: the time that was fetched for all its channels
        self.backfilled = 0       # records fetched by the background fetch

    def set_state(self, state, detail=""):
        """Keep the note about stations missing on the server visible while receiving."""
        if not detail and state != STOPPED:
            detail = self.usual_detail()
        super().set_state(state, detail)

    def usual_detail(self):
        return self._missing_text() if self.missing else ""

    def _missing_text(self):
        if len(self.missing) == 1:
            return f"station {self.missing[0]} not on this server"
        return f"stations {', '.join(self.missing)} not on this server"

    # ------------------------------------------------------------------ run loop
    async def run(self, stop):
        """Connect, receive, reconnect - until `stop` is set. A set `kick` drops the
        connection and connects again at once."""
        while not stop.is_set():
            self.kick.clear()
            session = asyncio.ensure_future(self._session())
            stop_t = asyncio.ensure_future(stop.wait())
            kick_t = asyncio.ensure_future(self.kick.wait())
            try:
                await asyncio.wait({session, stop_t, kick_t}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                stop_t.cancel()
                kick_t.cancel()
                if not session.done():
                    session.cancel()
                    try:
                        await session
                    except BaseException:  # its own cancellation / error: reported below
                        pass
            err = session.exception() if session.done() and not session.cancelled() else None
            if err is not None:
                self._report(err)
            if stop.is_set():
                break
            if self.kick.is_set():
                log.info("SeedLink %s: reconnecting to %s on request", self.name, self.address)
                continue
            if await self.pause(stop):
                break
        self.set_state(STOPPED)
        self._flush_state()

    def _report(self, err):
        self.failures += 1
        if isinstance(err, TimeoutError) and not str(err):
            text = "timed out"
        elif isinstance(err, (OSError, SeedLinkError, ConnectionError, TimeoutError)):
            text = str(err) or type(err).__name__
        else:
            log.error("SeedLink %s: unexpected error", self.name, exc_info=err)
            text = f"internal error: {err}"
        self.set_state(ERROR, text)
        if self.failures == 1:
            log.warning("SeedLink %s (%s): %s", self.name, self.address, text)
        else:
            log.debug("SeedLink %s (%s): %s (attempt %d)", self.name, self.address, text, self.failures)

    def _flush_state(self):
        if self.state_store is not None:
            self.state_store.flush()

    # ------------------------------------------------------------------ one connection
    async def _session(self):
        host, port = self.src["host"], int(self.src["port"])
        self.missing = []
        if self._known is None:
            self._known = set(self.hub.held_channels())
        self.set_state(CONNECTING)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT)
        except TimeoutError:
            raise TimeoutError(f"no answer from {self.address} within {CONNECT_TIMEOUT} s") from None
        self.since = time.time()
        log.info("SeedLink %s: connected to %s", self.name, self.address)
        reason = "closed"
        fetch = None
        try:
            self._live_ids, self._live_new, self._live_seq = {}, {}, {}
            self._live_last, self._fetch_seq = {}, {}
            await self._negotiate(reader, writer)
            if BACKFILL_SECONDS > 0 and (self.state_store is not None or self._has_card()):
                fetch = asyncio.ensure_future(self._older_data())
            await self._receive(reader, writer)
        except asyncio.CancelledError:
            reason = "stopped" if not self.kick.is_set() else "reconnect requested"
            raise
        except Exception as e:
            reason = str(e) or type(e).__name__
            raise
        finally:
            if fetch is not None and not fetch.done():
                fetch.cancel()
                try:
                    await fetch
                except BaseException:
                    pass
            try:
                writer.write(b"BYE\r\n")
                writer.close()
            except Exception:
                pass
            log.info("SeedLink %s: disconnected from %s (%s)", self.name, self.address, reason)
            self._flush_state()

    async def _command(self, reader, writer, text, lines=1):
        writer.write(text.encode("ascii") + b"\r\n")
        await writer.drain()
        out = []
        for _ in range(lines):
            line = await asyncio.wait_for(reader.readline(), REPLY_TIMEOUT)
            if not line:
                raise ConnectionError(f"{self.address} closed the connection after {text.split()[0]}")
            out.append(line.decode("latin-1", "replace").strip())
        return out[0] if lines == 1 else out

    def _data_commands(self, key):
        """DATA commands to try in turn: with the resume sequence number and the end time of the
        last record, with the number only, plain DATA (servers that refuse the arguments)."""
        store = self.state_store
        seq = store.get_seq(self.id, key) if store is not None else None
        now = time.time()
        if store is not None and BACKFILL_SECONDS > 0:
            # live first: plain DATA now, the missed time is fetched by _backfill
            t = store.get_seq_time(self.id, key)
            pieces = self._pieces(key)
            if seq is None:
                pieces = with_open_piece(pieces, now - BACKFILL_SECONDS)     # a new station: its last day
            elif t is not None and now - t > LIVE_FIRST:
                pieces = with_open_piece(pieces, float(t))
            if pieces and pieces[-1][1] is None:
                self._set_pieces(key, pieces)
                return ["DATA"]
        if seq is None:
            if BACKFILL_SECONDS <= 0:
                return ["DATA"]
            begin = time.strftime("%Y,%m,%d,%H,%M,%S", time.gmtime(now - BACKFILL_SECONDS))
            return [f"TIME {begin}", "DATA"]
        cmd = f"DATA {(int(seq) + 1) & MASK:06X}"
        t = store.get_seq_time(self.id, key)
        if t is None:
            return [cmd, "DATA"]
        stamp = time.strftime("%Y,%m,%d,%H,%M,%S", time.gmtime(int(t)))
        return [f"{cmd} {stamp}", cmd, "DATA"]

    # ------------------------------------------------------------------ missed data: what
    def _pieces(self, key):
        """[[begin, end]] still to fetch for a station, ascending; end None: up to the live data.
        (A single number is such an open piece: the form of 2.7.4 and older.)"""
        gaps = self.state_store.get(GAPS) if self.state_store is not None else None
        v = (gaps or {}).get(f"{self.id}|{key}")
        if isinstance(v, (int, float)):
            return [[float(v), None]]
        try:
            return [[float(a), None if b is None else float(b)] for a, b in v or ()]
        except (TypeError, ValueError):
            return []

    def _set_pieces(self, key, pieces):
        if self.state_store is None:
            return
        gaps = dict(self.state_store.get(GAPS) or {})
        k = f"{self.id}|{key}"
        value = pieces[0][0] if len(pieces) == 1 and pieces[0][1] is None else [list(p) for p in pieces]
        if value == [] and k not in gaps or gaps.get(k) == value:
            return
        if value == []:
            del gaps[k]
        else:
            gaps[k] = value
        self.state_store.set(GAPS, gaps)

    def _station_keys(self):
        """The State keys of this connection's stations."""
        return list(dict.fromkeys(k for _n, _s, k in self._patterns)) if self.src.get("stations") else [UNI]

    def _station(self, key):
        """The State key of the station a key belongs to (a channel's; a station's is its own)."""
        if not alone(key):
            return key
        net, sta = key.split(".")[:2]
        return self._key(f"{net}.{sta}", net, sta)

    def pending_gaps(self):
        """{State key: begin time} of this connection's stations with missed data to fetch, then of
        its channels to be fetched alone."""
        stations, mine = self._station_keys(), f"{self.id}|"
        gaps = (self.state_store.get(GAPS) if self.state_store is not None else None) or {}
        single = [k[len(mine):] for k in gaps if k.startswith(mine) and alone(k[len(mine):])]
        out = {}
        for key in stations + [k for k in single if self._station(k) in stations]:
            pieces = self._pieces(key)
            if pieces:
                out[key] = pieces[0][0]
        return out

    def _sids(self, key):
        """The channels of a station this PC holds data of."""
        if alone(key):
            return [key]
        if key == UNI:
            return [sid for sid, st in self.hub.stats_snapshot().items() if st.get("source") == self.id]
        out = []
        for sid in self.hub.held_channels():
            net, sta = sid.split(".")[:2]
            if self._key(f"{net}.{sta}", net, sta) == key:
                out.append(sid)
        return out

    def _still_missing(self, key):
        """The pieces of a station without what this PC holds already (all its channels): after a
        restart, or when another way has brought it meanwhile."""
        pieces = self._pieces(key)
        sids = self._sids(key) if pieces else []
        now = utc_clock.now()
        out = []
        for a, b in pieces:
            holes = [h for sid in sids for h in self.hub.holes(sid, a, now if b is None else b, SHORTEST)]
            if sids and not holes:
                continue
            if holes:
                a = min(h[0] for h in holes)
                b = None if b is None else max(h[1] for h in holes)
            out.append([a, b])
        self._set_pieces(key, out)
        return out

    def _old_holes(self):
        """Once per start: a time of the last day all channels of a station lack (a fetch that
        was given up - versions before 2.7.6 did that without a note) is asked for again. A hole
        of one channel alone is its own (a slow channel; a new one: _new_channels)."""
        keys = self._station_keys()
        if self._looked or not keys or self.state_store is None or BACKFILL_SECONDS <= 0:
            return
        self._looked = True
        now = utc_clock.now()
        for key in keys:
            holes = self._common_holes(key, now - BACKFILL_SECONDS, now)
            if holes and holes[-1][1] >= now:
                holes.pop()                        # after the newest data: they are on the way
            pieces = self._pieces(key)
            old = [[a, b] for a, b in holes
                   if not any(p[0] < b and (p[1] is None or p[1] > a) for p in pieces)]
            self._set_pieces(key, sorted(pieces + joined(old, OLD_HOLES), key=lambda p: p[0]))

    def _common_holes(self, key, begin, end):
        """[(from, to)] of [begin, end), OLD_HOLE s or longer, that all channels of a station lack."""
        holes = None
        for sid in self._sids(key):
            mine = self.hub.holes(sid, begin, end, SHORTEST)
            holes = mine if holes is None else common(holes, mine)
        return [h for h in holes or () if h[1] - h[0] >= OLD_HOLE]

    def _new_channels(self):
        """A channel that is new here while its station is not (added to the source, or the source was
        removed and added again) gets its last day as well: alone, not the whole station once more.
        Looked for again and again, as a slow channel's first record comes long after the others'.
        True: there is one to fetch."""
        stats, found = self.hub.stats_snapshot(), False
        new = {s for s, st in stats.items() if st.get("source") == self.id and s not in self._known}
        if not new or self.state_store is None:
            return False
        begin = utc_clock.now() - BACKFILL_SECONDS
        for key in self._station_keys():
            if self._pieces(key):
                continue                           # what the station lacks comes first, for all its channels
            sids = self._sids(key)
            oldest = max(begin, min((self.hub.first_held(s) or begin for s in sids), default=begin))
            for sid in new.intersection(sids):
                self._known.add(sid)
                end = stats[sid]["last_end"]
                holes = common(self.hub.holes(sid, oldest, end, SHORTEST),
                               self._fetched.get(key, Spans()).holes(oldest, end, SHORTEST))
                if sum(b - a for a, b in holes) > NEW_CHANNEL:
                    self._set_pieces(sid, [[begin, holes[-1][1]]])
                    found = True
        return found

    def _read_through(self):
        """After the last round: is something still missing that this server may hold all the same?
        Its packets are numbered as they came. One that filled its own gaps later (another
        SeismoVerse) holds older data behind newer ones, and a round ends at the first newer one.
        So all from the first hole on is read once more, up to the live data (what is held already
        is dropped unread). Not for a time before the oldest data an ordinary server sent (it just
        holds less), and not for a Guralp unit: it sends its own data in order, and its memory card
        comes next. True: there is a piece to read."""
        now, more = utc_clock.now(), False
        late = any(name in self.server.lower() for name in FILLS_LATER)
        for key, begin in self._asked.items():
            if key in self._no_time or self._has_card():
                continue
            after = max(self._read_until.get(key, 0.0), 0.0 if late else self._oldest.get(key, now) + OLD_HOLE)
            holes = [h for h in self._common_holes(key, begin, now) if after < h[1] < now]
            if holes:
                self._set_pieces(key, [[holes[0][0], holes[-1][1]]])
                self._through[key], more = 0, True
            self._read_until[key] = now
        return more

    def _jobs(self, rounds):
        """{key: _Job} of the next round: the newest missing piece of every station, at most
        NEWEST_FIRST[round] s of it. A channel alone gets a round of its own, after the stations
        (one connection cannot ask for a station twice)."""
        jobs = {}
        for key in self.pending_gaps():
            if jobs and alone(key):
                break
            pieces = self._still_missing(key)
            if not pieces:
                self._through.pop(key, None)
                continue
            if key in self._through and len(pieces) == 1 and pieces[0][1] is not None:
                jobs[key] = _Job(pieces[0][0], None, [], through=True)
                continue
            if key in self._no_time:           # asked by packet number: oldest first, all at once
                jobs[key] = _Job(pieces[0][0], pieces[-1][1], [])
                continue
            a, b = pieces[-1]
            r = rounds.get(key, 0)
            if r < len(NEWEST_FIRST):
                cut = (utc_clock.now() if b is None else b) - NEWEST_FIRST[r]
                if cut - a > SHORT_REST:
                    jobs[key] = _Job(cut, b, pieces[:-1] + [[a, cut]])
                    continue
            jobs[key] = _Job(a, b, pieces[:-1])
        for key, job in jobs.items():
            if alone(key):
                job.before.add(key)            # complete at the first record after its end
        return jobs

    # ------------------------------------------------------------------ missed data: the fetch
    async def _older_data(self):
        """The task beside a connection that brings what is missing of the last day (and of the
        time SeismoVerse was closed): from the SeedLink server, then from the instrument's
        memory card (a Guralp unit). Lives as long as the connection."""
        try:
            if not self._looked:
                await self._wait_for_live(self._station_keys())
                self._old_holes()
            for key, begin in self.pending_gaps().items():
                if not alone(key):
                    self._asked[key] = min(begin, self._asked.get(key, begin))
            await self._backfill()
            self.fetching("")
            if self._has_card() and self._card is None:
                self._card = CardFill(self, BACKFILL_SECONDS)
            async with asyncio.TaskGroup() as tasks:       # (one that fails takes the other with it)
                tasks.create_task(self._backfill_later())
                if self._card is not None:
                    tasks.create_task(self._card.run())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("SeedLink %s: fetching earlier data", self.name)

    async def _backfill_later(self):
        """As long as the connection lasts: what was left is tried again, and new channels are looked for."""
        again = time.monotonic() + TRY_LATER
        while True:
            if self._new_channels() or time.monotonic() >= again and self.pending_gaps():
                await self._backfill()
                self.fetching("")
                again = time.monotonic() + TRY_LATER
            await asyncio.sleep(min(NEW_LOOK, TRY_LATER))

    def _has_card(self):
        return BACKFILL_SECONDS > 0 and probe.looks_guralp([self.server, self.organization])

    async def _backfill(self):
        """Fetch the missed data over a second connection, while the main one receives live: the
        last minutes first (what a viewer shows), then hour by hour, then the rest. What a round
        did not finish (a lost connection) is asked for again from where it stopped; after TRIES
        rounds without anything new it is left for later (_older_data)."""
        gaps = self.pending_gaps()
        if not gaps:
            return
        log.info("SeedLink %s: live; fetching the data missed since %s in the background", self.name,
                 mseed.fmt_time(min(gaps.values())))
        rounds, tries, before = {}, 0, self.backfilled
        await self._wait_for_live(gaps)
        while tries < TRIES:
            jobs = self._jobs(rounds)
            self._show_left()
            if not jobs and self._read_through():
                continue
            if not jobs:
                log.info("SeedLink %s: the missed data is fetched (%d records)", self.name, self.backfilled - before)
                return
            reason = "the server did not send all"
            try:
                await self._fetch(jobs)
            except asyncio.CancelledError:
                raise
            except _AskAgain:
                continue
            except Exception as e:
                reason = str(e) or type(e).__name__
            finally:
                self._flush_state()
            for key, job in jobs.items():
                self._save_progress(key, job)
                if job.through:
                    self._count_through(key, job)
                if job.done:      # nothing new in it: the server holds nothing older, so all the rest at once
                    rounds[key] = rounds.get(key, 0) + 1 if job.added else len(NEWEST_FIRST)
            if all(job.done for job in jobs.values()):
                tries = 0
                await asyncio.sleep(ROUND_PAUSE)
                continue
            tries = 0 if any(job.added for job in jobs.values()) else tries + 1
            log.log(logging.INFO if tries < 2 else logging.DEBUG,
                    "SeedLink %s: fetching missed data from %s stopped (%s); again in %d s",
                    self.name, self.address, reason, BACKFILL_RETRY)
            await asyncio.sleep(BACKFILL_RETRY)

    def _count_through(self, key, job):
        """Reading through ends when it is done, or after TRIES connections that sent something, but
        nothing new (a line that never lasts long enough). One that failed at once does not count."""
        if job.added:
            self._through[key] = 0
        elif job.newest > job.begin and not job.done:
            self._through[key] += 1
        if job.done or self._through[key] >= TRIES:
            del self._through[key]
            self._set_pieces(key, [])

    async def _wait_for_live(self, keys):
        # The fetch stops where the live data begin (the first records of the live connection).
        # Started before they have come, it could not know where that is: it took the first live
        # records itself (counted as missed data; the hub kept them once) and read on past the
        # live start. So it waits for them first - for a quiet station at most LIVE_WAIT s.
        deadline = time.monotonic() + LIVE_WAIT
        while any(self._station(k) not in self._live_ids for k in keys) and time.monotonic() < deadline:
            await asyncio.sleep(0.1)

    async def _fetch(self, jobs):
        """One round: ask for the pieces in `jobs` over a connection of its own and hand the hub
        what comes. A finished job has .done set and its piece taken off the saved list."""
        opened = utc_clock.now()
        host, port = self.src["host"], int(self.src["port"])
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT)
        try:
            await self._command(reader, writer, "HELLO", lines=2)
            await self._find_oldest(reader, writer, jobs)
            if self.src.get("stations"):
                await self._ask_stations(reader, writer, jobs)
                writer.write(b"END\r\n")
            else:
                for key, _net, _sta, selectors in self._targets(jobs):
                    for sel in selectors:
                        await self._command(reader, writer, f"SELECT {wire_selector(sel)}")
                    writer.write(self._fetch_command(key, jobs[key]).encode("ascii") + b"\r\n")
            await writer.drain()
            await self._fetch_records(reader, jobs, opened)
        finally:
            try:
                writer.write(b"BYE\r\n")
                writer.close()
            except Exception:
                pass

    def _fetch_command(self, key, job):
        if key in self._no_time:
            return f"DATA {self._fetch_seq[key]:06X}"
        return "TIME " + time.strftime("%Y,%m,%d,%H,%M,%S", time.gmtime(int(job.begin)))

    def _targets(self, jobs):
        """[(State key, net, sta, selectors)] of what `jobs` asks for: stations, or one channel."""
        out = [(UNI, "", "", self.src.get("selectors") or [])]
        for st in self.src.get("stations") or []:
            out.append((f"{st['net']}.{st['sta']}", st["net"], st["sta"], st.get("selectors") or []))
        for net, sta, loc, cha in (k.split(".") for k in jobs if alone(k)):
            out.append((f"{net}.{sta}.{loc}.{cha}", net, sta, [loc + cha]))
        return [t for t in out if t[0] in jobs and not jobs[t[0]].done]

    async def _ask_stations(self, reader, writer, jobs):
        refused = False
        for key, net, sta, selectors in self._targets(jobs):
            job, cmd = jobs[key], f"STATION {sta} {net}"
            if not _ok(await self._command(reader, writer, cmd), cmd):
                raise SeedLinkError(f"{key} not on this server")
            for sel in selectors:
                await self._command(reader, writer, f"SELECT {wire_selector(sel)}")
            cmd = self._fetch_command(key, job)
            if not _ok(await self._command(reader, writer, cmd), cmd):
                self._refused(key, job, cmd)
                refused = True
        if refused:
            raise _AskAgain

    def _refused(self, key, job, cmd):
        """The server refused TIME: it is asked by packet number, from its oldest packet. Refused
        that too: it gives nothing older."""
        if key not in self._no_time:
            log.info("SeedLink %s: %s refused %s; asking from its oldest packet on", self.name, self.address, cmd)
            self._no_time.add(key)
        else:
            self._give_up(key, job, cmd)

    def _give_up(self, key, job, cmd):
        log.warning("SeedLink %s: %s refused %s - the data missed for %s is not available from this server",
                    self.name, self.address, cmd, self.name if key == UNI else key)
        self._set_pieces(key, [])
        job.done = True

    async def _find_oldest(self, reader, writer, jobs):
        """The number of the oldest packet the server holds, for the stations that need it."""
        need = [k for k in jobs if k in self._no_time and k not in self._fetch_seq]
        for level in ("STATIONS", "STREAMS") if need else ():
            xml = await self._info(reader, writer, level)
            for key in list(need):
                seq = oldest_packet(xml, ".".join(key.split(".")[:2]))
                if seq is not None:
                    self._fetch_seq[key] = seq
                    need.remove(key)
            if not need:
                return
        for key in need:
            self._give_up(key, jobs[key], "TIME")
        if need:
            raise _AskAgain

    async def _info(self, reader, writer, level):
        """The XML text of INFO <level>; "" when the server refuses it."""
        writer.write(f"INFO {level}\r\n".encode("ascii"))
        await writer.drain()
        xml = bytearray()
        while len(xml) < INFO_MAX:
            head = await asyncio.wait_for(reader.readexactly(6), REPLY_TIMEOUT)
            if head != b"SLINFO":
                await asyncio.wait_for(reader.readline(), REPLY_TIMEOUT)      # ERROR
                break
            pkt = await asyncio.wait_for(reader.readexactly(PACKET - 6), REPLY_TIMEOUT)
            rec = pkt[2:]
            n, off = int.from_bytes(rec[30:32], "big"), int.from_bytes(rec[44:46], "big")
            xml += rec[off:off + n].rstrip(b"\x00")
            if pkt[:2] != b" *":
                break
        return xml.decode("utf-8", "replace")

    async def _fetch_records(self, reader, jobs, opened):
        buf = bytearray()
        got = bool(self.src.get("stations"))
        saved = useful = time.monotonic()
        while not all(job.done for job in jobs.values()):
            try:
                chunk = await asyncio.wait_for(reader.read(65536), min(POLL, BACKFILL_IDLE))
            except TimeoutError:
                chunk = None
            if chunk == b"":
                raise ConnectionError("the connection was closed")
            if chunk:
                self.bytes += len(chunk)
                buf += chunk
                if not got and buf.startswith(b"ERROR"):   # (uni-station: the only answer)
                    for key, job in jobs.items():
                        self._refused(key, job, self._fetch_command(key, job))
                    raise _AskAgain
                got = got or buf.startswith(b"SL")
                if self._take(buf, jobs, opened):
                    useful = time.monotonic()
            now = time.monotonic()
            if now - useful > BACKFILL_IDLE:
                # nothing more for the stations still open: a station that is quiet live as well has
                # nothing more; one that sends live should have come here too - the line is stuck
                for key, job in jobs.items():
                    if not job.done and self._quiet(key, now):
                        self._finish(key, job)
                if not all(job.done for job in jobs.values()):
                    raise TimeoutError(f"nothing came for {BACKFILL_IDLE:.0f} s")
            if now - saved >= 5:
                saved = now
                for key, job in jobs.items():
                    self._save_progress(key, job)
                self._show_left()

    def _quiet(self, key, now):
        """True when no live data have come for BACKFILL_IDLE s (of the station, or of the channel alone)."""
        if alone(key):
            last = self.hub.stats_snapshot().get(key, {}).get("last_arrival", 0.0)
            return time.time() - last > BACKFILL_IDLE
        return now - self._live_last.get(key, -1e9) > BACKFILL_IDLE

    def _take(self, buf, jobs, opened):
        """Every complete packet from the front of buf. True: something came for an open job."""
        batch, useful = [], False
        for key, job in jobs.items():
            # A server may send every new packet here first and to the live connection a moment
            # later: then none is ever held already, and this would go on beside the live data for
            # ever. The live connection has one this fetch took: from there on it gets them all.
            live = self._live_new.get(self._station(key))
            if not job.done and live and job.newest >= live[0][1] and not set(live).isdisjoint(job.taken):
                self._finish(key, job)
        while len(buf) >= PACKET:
            if not (buf.startswith(b"SL") and HEX6.fullmatch(bytes(buf[2:8]))):
                nxt = buf.find(b"SL", 1)
                del buf[:nxt if nxt > 0 else len(buf)]
                continue
            seq, body = int(buf[2:8], 16), bytes(buf[8:PACKET])
            del buf[:PACKET]
            res = mseed.parse_record(body, 0, check=False)
            if not isinstance(res, tuple):
                continue
            rec = res[0]
            if rec.nsamp == 0 or rec.rate <= 0:
                continue
            station = self._key(rec.station, rec.net, rec.sta)
            key = rec.sid if rec.sid in jobs else station
            job = jobs.get(key)
            if job is None or job.done:
                continue
            useful = True
            held = not self.hub.holes(rec.sid, rec.start, rec.end, 0.5 / rec.rate)
            wrong_time = rec.start > opened + FUTURE_LIMIT     # (says nothing about where the fetch is)
            if not wrong_time:
                self._oldest[station] = min(rec.start, self._oldest.get(station, rec.start))
            if not wrong_time and self._reached_end(rec, seq, station, job, opened, held):
                self._finish(key, job)
                continue
            if key in self._no_time:
                self._fetch_seq[key] = seq
                if rec.end <= job.begin:
                    continue                     # older than what is missing
            if not wrong_time:
                job.newest = max(job.newest, rec.start)
            if not held:
                batch.append((rec, job))
                job.taken.append((rec.sid, round(rec.start, 3)))
        # the records of this read decoded together: numpy over all of them is 7-10x faster than
        # word by word per record (a day of history is ~100 000 records); a damaged record gets
        # None and is dropped, as parse_record(check=True) did
        for (rec, job), samples in zip(batch, mseed.decode_many([r for r, _j in batch])):
            if samples is None:
                continue
            rec._samples = samples
            if self.hub.add_record(rec, self.id):
                self.packets += 1
                self.backfilled += 1
                job.added += 1
        return useful

    def _reached_end(self, rec, seq, station, job, opened, held):
        """A server sends a station's packets in the order it got them. So the piece is complete
        at the first packet the live connection has had as well (a station that sends nothing
        live: at data newer than this connection), or - a piece that ends earlier - once its
        channels have come to that time (what a slow channel sends later belongs to the next
        newer piece, which was asked for by the same time and is fetched already)."""
        live = self._live_ids.get(station)
        if live:
            if (rec.sid, round(rec.start, 3)) in live:
                return True
            # (only the first live records are remembered: a fetch that begins hours after them)
            if held and (rec.end >= opened or len(live) >= LIVE_IDS
                         and (seq - self._live_seq[station]) & MASK < 0x800000):
                return True
        elif rec.end >= opened:
            return True
        if job.end is None:
            return False
        if rec.start < job.end:
            job.before.add(rec.sid)
            return False
        job.past.add(rec.sid)
        return rec.start >= job.end + OVERRUN or bool(job.before) and job.before <= job.past

    def _finish(self, key, job):
        job.done = True
        self._set_pieces(key, job.others)

    def _save_progress(self, key, job):
        """The saved piece begins where the fetch is, so the next one goes on there - closer to
        it when this one brought nothing new (a line that is cut within BACKFILL_MARGIN)."""
        self._fetched.setdefault(key, Spans()).add(
            job.begin, (job.end or utc_clock.now()) if job.done else job.newest, 1.0)
        if not job.done and not job.through and job.newest > job.begin:
            margin = BACKFILL_MARGIN if job.added else BACKFILL_MARGIN / 10
            self._set_pieces(key, job.others + [[max(job.begin, job.newest - margin), job.end]])

    def _show_left(self):
        now = utc_clock.now()
        left = [sum((now if b is None else b) - a for a, b in self._pieces(key)) for key in self.pending_gaps()]
        self.fetching(f"fetching missed data, {span_text(max(left))} to go" if left else "")

    async def _negotiate(self, reader, writer):
        banner = await self._command(reader, writer, "HELLO", lines=2)
        if "seedlink" not in banner[0].lower():
            raise SeedLinkError(f"{self.address} is not a SeedLink server (answer {banner[0][:60]!r})")
        self.server, self.organization = banner
        self._patterns, self._keys = [], {}
        self._uni_retry = []
        stations = self.src.get("stations") or []
        if not stations:
            await self._negotiate_uni(reader, writer)
            return
        for st in stations:
            net, sta = st["net"], st["sta"]
            key = f"{net}.{sta}"
            cmd = f"STATION {sta} {net}"
            if not _ok(await self._command(reader, writer, cmd), cmd):
                log.warning("SeedLink %s: station %s is not on %s", self.name, key, self.address)
                self.missing.append(key)
                continue
            for sel in st.get("selectors") or []:
                cmd = f"SELECT {wire_selector(sel)}"
                if not _ok(await self._command(reader, writer, cmd), cmd):
                    log.warning("SeedLink %s: %s refused selector %s for %s", self.name, self.address,
                                wire_selector(sel), key)
            accepted = False
            for cmd in self._data_commands(key):
                if accepted:
                    break
                accepted = _ok(await self._command(reader, writer, cmd), cmd)
                if not accepted and cmd != "DATA":
                    log.info("SeedLink %s: %s refused %s for %s; asking again with less", self.name,
                             self.address, cmd, key)
            if not accepted:
                log.warning("SeedLink %s: %s refused DATA for %s", self.name, self.address, key)
                self.missing.append(key)
                continue
            self._patterns.append((net, sta, key))
        if not self._patterns:
            raise SeedLinkError(self._missing_text())
        writer.write(b"END\r\n")
        await writer.drain()
        self.set_state(CONNECTED, self.server)

    async def _negotiate_uni(self, reader, writer):
        for sel in self.src.get("selectors") or []:
            cmd = f"SELECT {wire_selector(sel)}"
            if not _ok(await self._command(reader, writer, cmd), cmd):
                log.warning("SeedLink %s: %s refused selector %s", self.name, self.address, wire_selector(sel))
        cmd, *self._uni_retry = self._data_commands(UNI)
        writer.write(cmd.encode("ascii") + b"\r\n")   # no answer: the data follows at once
        await writer.drain()
        self.set_state(CONNECTED, self.server)

    # ------------------------------------------------------------------ receiving
    async def _receive(self, reader, writer):
        buf = bytearray()
        self._last_data = self._last_byte = self._last_keepalive = time.time()
        while True:
            try:
                chunk = await asyncio.wait_for(reader.read(65536), POLL)
            except TimeoutError:
                chunk = None
            now = time.time()
            if chunk is not None:
                if not chunk:
                    raise ConnectionError(f"{self.address} closed the connection")
                self.bytes += len(chunk)
                self._last_byte = now
                buf += chunk
                self._consume(buf, writer)
            if now - self._last_byte > SILENT_RECONNECT:
                raise TimeoutError(f"nothing received for {SILENT_RECONNECT} s")
            if now - max(self._last_data, self._last_keepalive) > KEEPALIVE:
                writer.write(b"INFO ID\r\n")
                self._last_keepalive = now
            await writer.drain()

    def _consume(self, buf, writer):
        """Take every complete packet (and reply line) from the front of buf; partial ones
        stay for the next read. Bytes that are neither are skipped up to the next "SL"."""
        pos, n = 0, len(buf)
        while pos < n:
            rest = n - pos
            if buf.startswith(b"SL", pos):
                if rest < 8:
                    break
                head = bytes(buf[pos + 2:pos + 8])
                if head.startswith(b"INFO") or HEX6.fullmatch(head):
                    if rest < PACKET:
                        break
                    if not head.startswith(b"INFO"):
                        self._packet(int(head, 16), bytes(buf[pos + 8:pos + PACKET]))
                    else:                              # keep-alive answers, or an asked-for INFO
                        self._info_packet(head, bytes(buf[pos + 8:pos + PACKET]))
                    pos += PACKET
                    continue
            elif buf.startswith((b"OK", b"ERROR"), pos):
                nl = buf.find(b"\n", pos, pos + 200)
                if nl >= 0:
                    self._text(bytes(buf[pos:nl]).decode("latin-1").strip(), writer)
                    pos = nl + 1
                    continue
                if rest < 200:
                    break
            elif buf.startswith(b"SVBYE", pos):
                # a SeismoVerse that sends to this PC over a connection it opened ends it
                # (core/seedlink_push.py); a SeedLink server never sends this
                nl = buf.find(b"\n", pos, pos + 64)
                if nl < 0 and rest < 64:
                    break
                self._sender_bye()           # PushedLink: raises, the connection ends
                pos = nl + 1 if nl >= 0 else pos + 5
                continue
            elif rest < 5 and any(t.startswith(bytes(buf[pos:])) for t in (b"SL", b"OK", b"ERROR", b"SVBYE")):
                break   # the beginning of a packet or reply; the rest is on its way
            nxt = buf.find(b"SL", pos + 1)
            end = nxt if nxt >= 0 else (n - 1 if buf.endswith(b"S") else n)
            end = max(end, pos + 1)
            if not self.garbage:
                log.warning("SeedLink %s: unexpected bytes from %s skipped", self.name, self.address)
            self.garbage += end - pos
            pos = end
        del buf[:pos]

    def _info_packet(self, head, record):
        """An INFO packet (head b"INFO *": more follow, b"INFO  ": the last). Only keep-alive
        answers here; core/seedlink_push.PushedLink reads the station names from them."""

    def _sender_bye(self):
        """SVBYE from the other end: only a connection another SeismoVerse opened to send its
        data has it (core/seedlink_push.PushedLink ends there); elsewhere it is skipped."""
        log.debug("SeedLink %s: SVBYE from %s ignored", self.name, self.address)

    def _text(self, line, writer):
        if line.upper().startswith("ERROR") and self._uni_retry:
            cmd = self._uni_retry.pop(0)
            log.info("SeedLink %s: %s refused the resume position; sending %s",
                     self.name, self.address, cmd)
            writer.write(cmd.encode("ascii") + b"\r\n")
        else:
            log.debug("SeedLink %s: server says %r", self.name, line)

    def _packet(self, seq, body):
        self._uni_retry = []
        self._last_data = time.time()
        res = mseed.parse_record(body, 0, check=True)
        if not isinstance(res, tuple):
            if not self.bad:
                log.warning("SeedLink %s: packet %06X from %s is no valid miniSEED record; skipped",
                            self.name, seq, self.address)
            self.bad += 1
            return
        rec = res[0]
        if rec.nsamp == 0 or rec.rate <= 0:
            return  # log / event records: no time series
        self.feed(rec)
        if self.failures:
            self.failures = 0
        key = self._key(rec.station, rec.net, rec.sta)
        ids = self._live_ids.setdefault(key, set())
        if len(ids) < LIVE_IDS:
            ids.add((rec.sid, round(rec.start, 3)))
        self._live_new.setdefault(key, deque(maxlen=LATEST)).append((rec.sid, round(rec.start, 3)))
        self._live_seq.setdefault(key, seq)
        self._live_last[key] = time.monotonic()
        if self.state_store is not None:
            self.state_store.set_seq(self.id, key, seq, rec.end)

    def _key(self, station, net, sta):
        """State key of a record: the configured station it belongs to (wildcards allowed)."""
        key = self._keys.get(station)
        if key is None:
            key = UNI
            for pnet, psta, pkey in self._patterns:
                if fnmatch.fnmatchcase(sta, psta) and fnmatch.fnmatchcase(net, pnet):
                    key = pkey
                    break
            self._keys[station] = key
        return key
