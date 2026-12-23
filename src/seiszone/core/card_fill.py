"""CardFill: the earlier data of an instrument, fetched from its own memory card.

A Guralp unit (Minimus, Fortimus, Certimus ...) records on a microSD card and gives the data of
any time from its web page: the maker's manuals (MAN-FOR-0002 7.10.5, MAN-MIN-0002 5.8.7) and the
Storage page itself (tab9.html) describe

    http://<unit>/data?channel=<recorded channel>&from=<epoch s>&to=<epoch s>     -> miniSEED

SeismoVerse needs it because the other ways reach back only a little or not at all: the unit's
SeedLink server keeps a limited number of records (2048 is one of its settings - a few minutes), and
GCF sends live data only. So after the link's own fetch (SeedLink TIME, GCF blocks by number) this
looks at what is still missing of the last day (hub.holes, exact to the sample) and asks the card for
it, the newest first; then it looks again every LOOK_AGAIN s, so an outage or blocks lost on the way
are filled as well.

Only reading: nothing on the instrument is changed (its "Flush data" button is never used - the
newest data reach the card a little later by themselves and are asked for again then). One request
at a time per unit (older firmware does not like many connections), at most MAX_PARALLEL units at once.

The card's channels have another location code than the live ones (recorded CI.TEDT.0L.HNZ, live
CI.TEDT.0J.HNZ): the same component of the same sensor at the same sample rate is taken and stored
under the live channel's name. Another sample rate is never mixed in.
"""

import asyncio
import html
import logging
import math
import re
import time
import urllib.parse

from . import mseed, probe, utc_clock

log = logging.getLogger("seiszone")

PAGE = "/tab9.html"          # the unit's Storage page: lists the recorded channels
SETTLE = 5.0                 # s after the first live data, so every channel is known
PAUSE = 0.5                  # s between two requests to one unit
LOOK_AGAIN = 60.0            # s between two looks for something missing
# s before a stretch the card did not have is asked for again (the last one again and again: a slow
# channel's data can take hours to reach the card)
RETRY = (60.0, 300.0, 900.0, 3600.0, 3 * 3600.0, 6 * 3600.0)
OFFLINE = 600.0              # s before a web page that did not answer is tried again
PAGE_WAIT = 10.0             # s between the first tries of it
PIECES = ((1200, 900), (2 * 3600, 3600), (6 * 3600, 4 * 3600), (math.inf, 6 * 3600))   # (age, s per request)
SHORTEST_PIECE = 600         # s: a unit that answers too slowly is asked for less at once, down to this
JOIN = 120.0                 # s: holes this close to each other are asked for together
ANSWER_MIN = 4 << 20         # bytes: an answer longer than this and than twice what the samples can need is stopped
MAX_PARALLEL = 4             # downloads at once, all units together
CONNECT_TIMEOUT = 15
READ_TIMEOUT = 45            # s without a byte (the unit searches its card first)
HEAD_MAX = 65536
PAGE_MAX = 4 << 20

_OPTION = re.compile(r'<option\s+value="([^"]+)"[^>]*>\s*([A-Za-z0-9]{1,2})\.([A-Za-z0-9]{1,5})\.([A-Za-z0-9]{0,2})\.'
                     r"([A-Za-z0-9]{3})\s*\[")
_busy = set()                # hosts a download is running from (engine thread only)


class WebError(Exception):
    """The web page answered, but not with what was asked."""


def recorded_channels(page):
    """[{tap, net, sta, loc, cha}] the Storage page offers for a download by time."""
    m = re.search(r'(?is)<select[^>]*id="channel".*?</select>', page)
    return [{"tap": html.unescape(tap), "net": net, "sta": sta, "loc": loc, "cha": cha}
            for tap, net, sta, loc, cha in _OPTION.findall(m.group(0) if m else "")]


def candidates(sid, listed):
    """The recorded channels that hold the live channel `sid`: its very name, else the same
    component of the same sensor (the first character of the location code is the sensor's number)."""
    net, sta, loc, cha = sid.split(".")
    same = [c for c in listed if (c["net"], c["sta"], c["cha"]) == (net, sta, cha)]
    return [c for c in same if c["loc"] == loc] or [c for c in same if c["loc"][:1] == loc[:1]]


def subtract(spans, taken):
    """The parts of spans [(a, b)] that lie in none of taken [(a, b)]."""
    out = list(spans)
    for x, y in taken:
        out = [p for a, b in out for p in ((a, min(b, x)), (max(a, y), b)) if p[1] - p[0] > 0.0 and
               (p[1] <= x or p[0] >= y)]
    return out


async def http_get(host, port, path, on_data):
    """GET; the body goes to on_data(bytes) piece by piece (False from it ends the download).
    WebError when the answer is not 200; OSError / TimeoutError for the network."""
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT)
    except TimeoutError:
        raise TimeoutError(f"no answer from {host}:{port}") from None
    try:
        w.write((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {probe.USER_AGENT}\r\n"
                 "Accept: */*\r\nConnection: close\r\n\r\n").encode("ascii"))
        await w.drain()
        head = b""
        while b"\r\n\r\n" not in head:
            d = await asyncio.wait_for(r.read(4096), READ_TIMEOUT)
            if not d or len(head) > HEAD_MAX:
                raise WebError("no proper answer")
            head += d
        head, body = head.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        m = re.match(r"HTTP/\d\.\d (\d{3})", lines[0])
        if not m or m.group(1) != "200":
            raise WebError(f"answer {lines[0][:60]!r}")
        fields = {k.strip().lower(): v.strip() for k, _c, v in (x.partition(":") for x in lines[1:])}
        chunked = "chunked" in fields.get("transfer-encoding", "").lower()
        left = int(fields["content-length"]) if not chunked and fields.get("content-length", "").isdigit() else None
        buf = body
        while True:
            if chunked:
                data, buf, end = _dechunk(buf)
            else:
                data, buf, end = buf, b"", False
                if left is not None:
                    data = data[:left]
                    left -= len(data)
                    end = left <= 0
            if data and on_data(data) is False:
                return
            if end:
                return
            d = await asyncio.wait_for(r.read(65536), READ_TIMEOUT)
            if not d:
                if left or chunked:
                    raise ConnectionError("the download was cut off")
                return
            buf += d
    finally:
        w.close()


def _dechunk(buf):
    """(data, rest, ended) of a chunked body as far as it has come."""
    out = b""
    while True:
        i = buf.find(b"\r\n")
        if i < 0:
            return out, buf, False
        n = int(buf[:i].split(b";")[0] or b"0", 16)
        if n < 0:
            raise ValueError(f"wrong chunk size {buf[:i][:20]!r}")
        if n == 0:
            return out, b"", True
        if len(buf) < i + 2 + n + 2:
            return out, buf, False
        out += buf[i + 2:i + 2 + n]
        buf = buf[i + 4 + n:]


def renamed(rec, sid):
    """The record under another channel name (only the name in its header changes)."""
    net, sta, loc, cha = sid.split(".")
    raw = bytearray(rec.raw)
    raw[8:20] = (sta.ljust(5)[:5] + loc.ljust(2)[:2] + cha.ljust(3)[:3] + net.ljust(2)[:2]).encode("ascii")
    out = mseed.parse_record(bytes(raw), 0, check=False)[0]
    out._samples = rec._samples
    return out


def only_missing(hub, rec, sid, first, last=math.inf):
    """The parts of a record (its samples decoded) the hub does not hold for channel sid, within
    [first, last), as Records named sid: the record itself when all of it is missing, else its
    missing samples - never a sample twice."""
    if hub.holes(sid, rec.start, rec.end, rec.end - rec.start) and first <= rec.start and rec.end <= last:
        return [rec if rec.sid == sid else renamed(rec, sid)]
    out = []
    for a, b in hub.holes(sid, max(rec.start, first), min(rec.end, last), 0.5 / rec.rate):
        k0 = max(0, round((a - rec.start) * rec.rate))
        k1 = min(rec.nsamp, round((b - rec.start) * rec.rate))
        if k1 > k0:
            try:
                out += mseed.encode_records(*sid.split("."), rec.rate, rec.start + k0 / rec.rate, rec.samples[k0:k1])
            except (ValueError, OverflowError) as e:
                log.debug("%s: a piece of earlier data not used (%s)", sid, e)
    return out


class CardFill:
    """One per link (a source); run() is a task that lives as long as the link is connected."""

    def __init__(self, link, seconds):
        self.link, self.hub = link, link.hub
        self.host = link.src["host"]
        self.seconds = seconds           # how far back
        self.listed = None               # recorded_channels of the unit (None: not read yet)
        self.offline_until = 0.0         # monotonic: no requests before
        self.failed = 0                  # downloads in a row that broke off
        self.longest = math.inf          # s asked for at once (less for a slow unit)
        self.fit = set()                 # (sid, tap) that gave data at the live channel's sample rate
        self.tried = {}                  # sid -> [[from, to, times asked, monotonic time of the next try]]
        self.unfit = set()               # (sid, tap): another sample rate
        self.records = 0
        self._told = set()

    # ------------------------------------------------------------------ what is missing
    def _channels(self):
        """[(sid, rate, end of its newest data)] of the channels this link brings."""
        return [(sid, st["rate"], st["last_end"]) for sid, st in self.hub.stats_snapshot().items()
                if st.get("source") == self.link.id and st["rate"] > 0]

    def _missing(self, sid, rate, end):
        """What may be asked for now: the holes of the last `seconds`, without what the card did
        not have when it was asked a moment ago."""
        holes = self.hub.holes(sid, utc_clock.now() - self.seconds, end, max(0.5, 1.5 / rate))
        now = time.monotonic()
        return subtract(holes, [(a, b) for a, b, _n, when in self.tried.get(sid, ()) if now < when])

    def _taps(self, sid):
        return [c for c in candidates(sid, self.listed or ()) if (sid, c["tap"]) not in self.unfit]

    def _next(self):
        """The request to make next: (sid, tap, rate, from, to), the newest missing data of all
        channels; None: nothing is missing."""
        best = None
        for sid, rate, end in self._channels():
            taps = self._taps(sid)
            holes = self._missing(sid, rate, end) if taps else []
            if not holes or (best is not None and holes[-1][1] <= best[4]):
                continue
            a, b = holes[-1]
            size = min(self.longest, next(s for age, s in PIECES if utc_clock.now() - b < age))
            k = len(holes) - 2
            while k >= 0 and a - holes[k][1] <= JOIN and b - holes[k][0] <= size:
                a = holes[k][0]
                k -= 1
            if b - a > size + 60:
                a = b - size
            best = (sid, taps[0]["tap"], rate, a, b)
        return best

    def _left(self):
        return max((sum(b - a for a, b in self._missing(sid, rate, end))
                    for sid, rate, end in self._channels() if self._taps(sid)), default=0.0)

    # ------------------------------------------------------------------ the task
    async def run(self):
        """Fill what is missing; then look again from time to time. Ends when the unit has no such
        web page (a unit without a card, another maker's, the page is not reachable)."""
        while not self._channels():
            await asyncio.sleep(0.2)
        await asyncio.sleep(SETTLE)
        while not await self._read_page():
            if self.listed is not None:
                return
            await asyncio.sleep(OFFLINE)
        busy = False
        while True:
            job = self._next() if time.monotonic() >= self.offline_until else None
            if job is None:
                if busy:
                    busy = False
                    self._finished()
                await asyncio.sleep(LOOK_AGAIN)
                continue
            if not busy:
                busy = True
                log.info("%s: fetching earlier data from the instrument's memory card", self.link.src.get("name") or
                         self.host)
            self.link.fetching(f"fetching earlier data from the memory card, {span_text(self._left())} to go")
            await self._fetch(*job)
            await asyncio.sleep(PAUSE)

    def _finished(self):
        self.link.fetching("")
        name = self.link.src.get("name") or self.host
        begins = [self.hub.first_held(sid) for sid, _r, _e in self._channels() if self._taps(sid)]
        begins = [b for b in begins if b is not None]
        log.info("%s: earlier data fetched from the memory card (%d records%s)", name, self.records,
                 f"; the history begins {mseed.fmt_time(min(begins))}" if begins else "")

    async def _read_page(self):
        if self.listed is not None:
            return bool(self.listed)
        for k in range(3):
            page = bytearray()
            try:
                await http_get(self.host, probe.HTTP_PORT, PAGE, lambda d: (page.extend(d), len(page) < PAGE_MAX)[1])
                self.listed = recorded_channels(bytes(page).decode("utf-8", "replace"))
                break
            except WebError as e:
                log.info("%s: no recorded data on its web page (%s)", self.host, e)
                self.listed = []
            except (OSError, TimeoutError, ValueError) as e:
                log.debug("storage page of %s, try %d: %s", self.host, k + 1, e)
                if k < 2 and not isinstance(e, ConnectionRefusedError):
                    await asyncio.sleep(PAGE_WAIT)
                    continue
            break
        if self.listed is None:           # not reachable now: tried again later
            self._tell("page", f"its web page (port {probe.HTTP_PORT}) is not reachable, so earlier data cannot be "
                               "fetched from its memory card")
            return False
        for sid, _rate, _end in self._channels():
            if self.listed and not candidates(sid, self.listed):
                self._tell(sid, f"{sid} is not recorded on the instrument's memory card - its earlier data cannot "
                                "be fetched from there")
        return bool(self.listed)

    def _tell(self, key, text):
        if key not in self._told:
            self._told.add(key)
            log.info("%s: %s", self.link.src.get("name") or self.host, text)

    async def _fetch(self, sid, tap, rate, a, b):
        while len(_busy) >= MAX_PARALLEL or self.host in _busy:
            await asyncio.sleep(0.2)
        _busy.add(self.host)
        buf, state = bytearray(), {"other": 0, "fit": 0, "bytes": 0}
        most = max(ANSWER_MIN, 8 * rate * (b - a))

        def on_data(data):
            self.link.bytes += len(data)
            state["bytes"] += len(data)
            buf.extend(data)
            self._records(buf, sid, rate, state)
            return state["bytes"] <= most
        path = f"/data?channel={urllib.parse.quote(tap)}&from={math.floor(a) - 1}&to={math.ceil(b) + 1}"
        try:
            await http_get(self.host, probe.HTTP_PORT, path, on_data)
        except WebError as e:
            log.debug("%s%s: %s", self.host, path, e)
        except (OSError, TimeoutError, ValueError) as e:
            wait = RETRY[min(self.failed, 3)]
            log.log(logging.DEBUG if self.failed else logging.INFO,
                    "%s: the download from the memory card stopped (%s); again in %d s",
                    self.link.src.get("name") or self.host, str(e) or type(e).__name__, wait)
            self.failed += 1
            self.offline_until = time.monotonic() + wait
            self.longest = max(SHORTEST_PIECE, (b - a) / 2)
            return                        # what has come is kept; the rest is still missing
        finally:
            _busy.discard(self.host)
        self.failed = 0
        if state["fit"]:
            self.fit.add((sid, tap))
        if state["other"] and (sid, tap) not in self.fit:
            self.unfit.add((sid, tap))
            self._tell((sid, tap), f"the memory card holds {sid} at another sample rate than the live data - not used")
            return
        self._note_tried(sid, a, b, max(0.5, 1.5 / rate))

    def _note_tried(self, sid, a, b, shortest):
        """Remember what the card did not have of [a, b): asked for again later (the newest data
        are written to the card after a while), less and less often."""
        old = self.tried.get(sid, [])
        new = []
        for x, y in self.hub.holes(sid, a, b, shortest):
            n = max((t[2] for t in old if t[0] < y and t[1] > x), default=0)
            new.append([x - 1.0, y + 1.0, n + 1, time.monotonic() + RETRY[min(n, len(RETRY) - 1)]])
        self.tried[sid] = ([t for t in old if t[1] <= a or t[0] >= b] + new)[-500:]

    # ------------------------------------------------------------------ the records
    def _records(self, buf, sid, rate, state):
        """Take every complete record from the front of buf; the live channel's sample rate only."""
        off, batch = 0, []
        while len(buf) - off >= 48:
            res = mseed.parse_record(buf, off, check=False)
            if res == "short":
                break
            if res is None:
                off += 64
                continue
            batch.append(res[0])
            off += res[1]
        del buf[:off]
        batch = [r for r in batch if r.nsamp and r.rate > 0 and [r.net, r.sta, r.cha] ==
                 [sid.split(".")[i] for i in (0, 1, 3)]]
        n = len(batch)
        batch = [r for r in batch if abs(r.rate - rate) <= 1e-6 * rate]
        state["fit"] += len(batch)
        state["other"] += n - len(batch)
        for rec, samples in zip(batch, mseed.decode_many(batch)):
            if samples is not None:
                rec._samples = samples
                self._add(rec, sid)

    def _add(self, rec, sid):
        """Hand the hub what it does not hold of this record - never a sample twice, and nothing
        newer than the live data."""
        st = self.hub.stats.get(sid)
        if st is None:
            return
        for part in only_missing(self.hub, rec, sid, utc_clock.now() - self.seconds, st["last_end"]):
            if self.hub.add_record(part, self.link.id):
                self.link.packets += 1
                self.records += 1


def span_text(seconds):
    s = max(0, int(seconds))
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    return f"{s // 60} min" if s >= 60 else f"{s} s"
