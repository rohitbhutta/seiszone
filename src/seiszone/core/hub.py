"""DataHub - the centre of SeisZone. Every source (SeedLink client, Gecko receiver, GCF link)
hands its miniSEED records to DataHub.add_record(); from there they go to

  * the packet ring        -> SeisZone's own SeedLink server (other programs read from it)
  * listeners              -> the recorder (continuous recordings), anything else registered
  * a per-channel buffer   -> the live waveform views (the last `buffer_minutes` per channel)
  * per-channel statistics -> the channel table (rate, latest sample, latency, gaps, packets)

A record that starts more than FUTURE_LIMIT s ahead of UTC now (utc_clock) and far past the channel's
newest data (GPS glitch, firmware time jump) still goes to the packet ring and the listeners
(so it is recorded), but not into the live buffer and the statistics: one bad time stamp
cannot wipe a channel's live data or pin its latest time in the future.

The packet ring keeps only the raw bytes of each record (the decoded samples are dropped once
they are in the live buffer). With a PacketStore (hub.store, core/packet_store.py) every packet
is also kept on disk for days, and the sequence-number methods (first_seq, has_seq,
packets_from, seq_for_time) reach back into it where the ring in memory ends. Sequence numbers wrap at 24 bits; the engine starts them where
the previous run ended (plus a safety gap), so a number a SeedLink client saved is never
reused for another packet after a restart.

Threading: add_record(), packet waiting and listeners run in the engine's asyncio thread only
(other threads use Engine.call_soon). The read methods (stats, window, ...) are safe from any
thread, e.g. the user interface.
"""

import asyncio
import collections
import logging
import threading
import time

import numpy as np

from . import history, utc_clock
from .coverage import Spans

log = logging.getLogger("seiszone")

GAP_TOLERANCE = 0.5     # in samples: a jump bigger than this between records is a gap / overlap
FUTURE_LIMIT = 600      # s ahead of UTC now before a record's time may be an outlier
FUTURE_LOG_EVERY = 60   # s between warnings about such records
OTHER_RATE_QUIET = 600  # s without data: then data of another sample rate count, however old they are
LATE_REACH = 60         # s: late data also change the start of a filtered hour after them
HELD_SECONDS = history.HISTORY_SECONDS + 3600   # how long the hub knows which data it has had


class _Segment:
    """Contiguous samples: arr[off:n] with time of arr[i] = t0 + i / rate. Filled values are never
    changed in place, so views handed out stay valid while new samples are appended."""

    __slots__ = ("t0", "rate", "arr", "n", "off")

    def __init__(self, t0, rate, samples):
        self.t0 = t0
        self.rate = rate
        cap = max(1024, len(samples) * 4)
        self.arr = np.empty(cap, dtype=np.float64)
        self.arr[:len(samples)] = samples
        self.n = len(samples)
        self.off = 0

    @property
    def start(self):
        return self.t0 + self.off / self.rate

    @property
    def end(self):  # time after the last sample
        return self.t0 + self.n / self.rate

    def append(self, samples):
        k = len(samples)
        if self.n + k > len(self.arr):
            live = self.n - self.off
            cap = max(1024, (live + k) * 2)
            new = np.empty(cap, dtype=np.float64)
            new[:live] = self.arr[self.off:self.n]
            self.t0 += self.off / self.rate
            self.arr, self.n, self.off = new, live, 0
        self.arr[self.n:self.n + k] = samples
        self.n += k

    def trim_before(self, t):
        i = int((t - self.t0) * self.rate)
        if i > self.off:
            self.off = min(i, self.n)

    def view(self, t0=None, t1=None):
        i0 = self.off if t0 is None else max(self.off, int(np.floor((t0 - self.t0) * self.rate)))
        i1 = self.n if t1 is None else min(self.n, int(np.ceil((t1 - self.t0) * self.rate)) + 1)
        if i1 <= i0:
            return None
        return self.t0 + i0 / self.rate, self.arr[i0:i1]


class StreamBuffer:
    """The last `seconds` of one channel as contiguous segments (gaps between them)."""

    def __init__(self, rate, seconds):
        self.rate = rate
        self.seconds = seconds
        self.segments = []

    def add(self, start, samples):
        rate = self.rate
        tol = GAP_TOLERANCE / rate
        samples = np.asarray(samples, dtype=np.float64)
        if not len(samples):
            return
        segs = self.segments
        if segs:
            last = segs[-1]
            if abs(start - last.end) <= tol:            # the normal case: continues the newest
                last.append(samples)
                self._trim()
                return
            if start < last.end - tol:                   # overlap / older data (backfill)
                self._insert(start, samples)
                self._trim()
                return
        segs.append(_Segment(start, rate, samples))
        self._trim()

    def _insert(self, start, samples):
        """Out-of-order data: keep only the part not held yet, then merge touching segments."""
        dt_ = 1.0 / self.rate
        tol = GAP_TOLERANCE * dt_
        end = start + len(samples) * dt_
        pieces = [(start, samples)]
        for seg in self.segments:
            out = []
            for s, y in pieces:
                e = s + len(y) * dt_
                if e <= seg.start + tol or s >= seg.end - tol:
                    out.append((s, y))
                    continue
                if s < seg.start - tol:                  # part before this segment
                    k = int(round((seg.start - s) / dt_))
                    out.append((s, y[:k]))
                if e > seg.end + tol:                    # part after it
                    k = int(round((seg.end - s) / dt_))
                    out.append((s + k * dt_, y[k:]))
            pieces = [(s, y) for s, y in out if len(y)]
        if not pieces:
            return
        for s, y in pieces:
            self.segments.append(_Segment(s, self.rate, y))
        self.segments.sort(key=lambda g: g.start)
        merged = [self.segments[0]]
        for seg in self.segments[1:]:
            prev = merged[-1]
            if abs(seg.start - prev.end) <= tol:
                prev.append(seg.arr[seg.off:seg.n])
            else:
                merged.append(seg)
        self.segments = merged
        del end

    def _trim(self):
        if not self.segments:
            return
        # a segment far in the future (bad time stamp) must never evict the real data
        cutoff = min(self.segments[-1].end, utc_clock.now() + FUTURE_LIMIT) - self.seconds
        while self.segments and self.segments[0].end <= cutoff:
            self.segments.pop(0)
        if self.segments:
            self.segments[0].trim_before(cutoff)

    def window(self, t0=None, t1=None):
        out = []
        for seg in self.segments:
            if t1 is not None and seg.start > t1:
                break
            if t0 is not None and seg.end < t0:
                continue
            v = seg.view(t0, t1)
            if v is not None:
                out.append((v[0], self.rate, v[1]))
        return out

    @property
    def first(self):
        return self.segments[0].start if self.segments else None

    @property
    def last(self):
        return self.segments[-1].end if self.segments else None


class DataHub:
    def __init__(self, ring_size=200000, buffer_seconds=3600, dedupe=200000):
        self.lock = threading.RLock()
        self.packets = collections.deque(maxlen=ring_size)   # (seq, Record), oldest first
        self.seq = 0                                         # sequence of the newest packet
        self.buffer_seconds = buffer_seconds
        self.buffers = {}                                    # sid -> StreamBuffer
        self.summaries = {}                                  # sid -> history.Summary (the last day)
        self._aside = {}                                     # sid -> the Summary of the sample rate before
        self.spans = {}                                      # sid -> coverage.Spans: the time held (the last day)
        self._last_run = {}                                  # sid -> until when the loaded history reaches
        self._saving = threading.Lock()                      # one save_history at a time
        self.late = {}                                       # sid -> {hour: time.time() late data came for it}
        self.stats = {}                                      # sid -> dict (see _new_stats)
        self.descriptions = {}                               # "NET.STA" -> site description
        self.listeners = []                                  # fn(rec, source_id)
        self._recent = collections.OrderedDict()
        self._dedupe = dedupe
        self._waiters = set()                                # asyncio.Event per SeedLink client
        self.started = time.time()
        self.duplicates = 0
        self.decode_errors = 0
        self.future_rejected = 0    # records with a time far ahead (kept out of the live data)
        self._future_logged = 0.0
        self.store = None           # PacketStore: the packets on disk (None: memory only)

    # ------------------------------------------------------------------ writing (engine thread)
    def add_record(self, rec, source_id=""):
        """Accept one record. Returns False for a duplicate (already received from any source)."""
        if rec.rate <= 0 or rec.nsamp <= 0:
            return False  # no time series data (log / info records)
        key = (rec.sid, round(rec.start, 3), rec.nsamp)
        if key in self._recent:
            self.duplicates += 1
            return False
        try:
            samples = rec.samples
        except Exception:
            self.decode_errors += 1
            return False
        self._recent[key] = True
        if len(self._recent) > self._dedupe:
            self._recent.popitem(last=False)
        now = time.time()        # PC clock: arrival times (compared with the PC clock)
        utc = utc_clock.now()    # true UTC: compared with the data's own time stamps
        with self.lock:
            self.seq = (self.seq + 1) & 0xFFFFFF
            seq = self.seq
            self.packets.append((seq, rec))
            sid = rec.sid
            st = self.stats.get(sid)
            if (st is not None and rec.start > utc + FUTURE_LIMIT
                    and rec.start > st["last_end"] + self.buffer_seconds):
                self._future(st, rec, utc)   # recorded and served, but kept out of the live data
            elif (st is not None and abs(st["rate"] - rec.rate) > 1e-6 and rec.end <= st["last_end"]
                    and now - st["last_arrival"] < OTHER_RATE_QUIET):
                self._older_rate(st, rec)    # the same
            else:
                if st is None or abs(st["rate"] - rec.rate) > 1e-6:
                    st = self.stats[sid] = self._new_stats(rec, source_id)
                    self.buffers[sid] = StreamBuffer(rec.rate, self.buffer_seconds)
                    self._use_rate(sid, rec.rate)
                else:
                    tol = GAP_TOLERANCE / rec.rate
                    if rec.start > st["last_end"] + tol:
                        st["gaps"] += 1
                        st["gap_seconds"] += rec.start - st["last_end"]
                        st["last_gap"] = (st["last_end"], rec.start)
                    elif rec.end < st["last_end"] - tol:
                        st["backfilled"] += 1
                        self._note_late(sid, rec, now)
                st["packets"] += 1
                st["source"] = source_id or st["source"]
                st["first"] = min(st["first"], rec.start)
                st["last_end"] = max(st["last_end"], rec.end)
                st["last_arrival"] = now
                st["span"] = rec.end - rec.start     # time one record holds (how often records come)
                st["latency"] = utc - st["last_end"]
                st["last_value"] = float(samples[-1])
                self.buffers[sid].add(rec.start, samples)
                self.summaries[sid].add(rec.start, rec.rate, samples)
                self._held(sid, rec, st["last_end"])
            rec._samples = None   # the ring keeps raw bytes only; the live buffer holds a copy
        store = self.store
        if store is not None:
            store.append(seq, rec)
        for ev in list(self._waiters):
            ev.set()
        for fn in list(self.listeners):
            try:
                fn(rec, source_id)
            except Exception:
                log.exception("data listener %r failed", fn)
        rec._samples = None   # what a listener decoded is not kept in the ring either
        return True

    def _use_rate(self, sid, rate):
        """The summary of the last day for this sample rate. The one of the rate before is kept aside: a
        change back must not blank the time that counts as held."""
        s = self.summaries.get(sid)
        if s is not None and abs(s.rate - rate) < 1e-6:
            return
        before = self._aside.pop(sid, None)
        if s is not None:
            self._aside[sid] = s
        s = before if before is not None and abs(before.rate - rate) < 1e-6 else history.Summary()
        s.rate = rate
        self.summaries[sid] = s

    def _held(self, sid, rec, newest):
        s = self.spans.get(sid)
        if s is None:
            s = self.spans[sid] = Spans()
        s.add(rec.start, rec.end, GAP_TOLERANCE / rec.rate)
        if s.a[0] < newest - HELD_SECONDS - 60:
            s.drop_before(newest - HELD_SECONDS)

    def _note_late(self, sid, rec, now):
        hours = self.late.setdefault(sid, {})
        for h in {int(rec.start // 3600) * 3600, int((rec.end + LATE_REACH) // 3600) * 3600}:
            hours[h] = now
        if len(hours) > 60:
            for h in sorted(hours)[:-50]:
                del hours[h]

    def _future(self, st, rec, now):
        st["future_rejected"] += 1
        self.future_rejected += 1
        if now - self._future_logged >= FUTURE_LOG_EVERY:
            self._future_logged = now
            log.warning("%s: record time %s is %.0f s ahead of UTC now - recorded, but not "
                        "shown live (bad time stamp?)", rec.sid,
                        time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(rec.start)), rec.start - now)

    def _older_rate(self, st, rec):
        """Data from before a change of the sample rate that come after newer ones (the backfill
        fetches the newest first): they must not reset the channel. Held all the same: nothing
        better would come by asking again."""
        st["other_rate"] += 1
        self._held(rec.sid, rec, st["last_end"])
        if st["other_rate"] == 1:
            log.info("%s: the data before %s UTC have another sample rate (%g instead of %g per second) - "
                     "recorded, but not shown", rec.sid, time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(rec.end)),
                     rec.rate, st["rate"])

    @staticmethod
    def _new_stats(rec, source_id):
        return {"sid": rec.sid, "net": rec.net, "sta": rec.sta, "loc": rec.loc, "cha": rec.cha,
                "rate": rec.rate, "source": source_id, "packets": 0, "first": rec.start,
                "last_end": rec.end, "last_arrival": 0.0, "latency": 0.0, "gaps": 0,
                "gap_seconds": 0.0, "last_gap": None, "backfilled": 0, "last_value": 0.0,
                "future_rejected": 0, "other_rate": 0, "span": rec.end - rec.start}

    def add_listener(self, fn):
        if fn not in self.listeners:
            self.listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self.listeners:
            self.listeners.remove(fn)

    # ------------------------------------------------------------------ SeedLink server side
    def new_waiter(self):
        """asyncio.Event set whenever a packet arrives (engine thread only)."""
        ev = asyncio.Event()
        self._waiters.add(ev)
        return ev

    def drop_waiter(self, ev):
        self._waiters.discard(ev)

    def first_seq(self):
        """The oldest packet number held: on disk (store) or else in the memory ring."""
        store = self.store
        disk = store.first_seq() if store is not None else None
        with self.lock:
            mem = self.packets[0][0] if self.packets else None
        if disk is None:
            return mem
        if mem is None:
            return disk
        return disk if ((mem - disk) & 0xFFFFFF) < 0x800000 else mem

    def _mem_first(self):
        with self.lock:
            return self.packets[0][0] if self.packets else None

    def packets_from(self, next_seq, limit=2000):
        """Packets with sequence >= next_seq (24-bit wrapping), oldest first, at most `limit`:
        from the disk store while next_seq is older than the memory ring, then from the ring.
        If next_seq is older than anything held, starts at the oldest packet held; numbers never
        given out (the gap after a restart) are skipped. Returns (list[(seq, Record)],
        next_seq_after_them)."""
        oldest = self.first_seq()
        if oldest is None:
            return [], next_seq
        if ((next_seq - oldest) & 0xFFFFFF) >= 0x800000:   # older than all held (fell behind)
            next_seq = oldest
        mem_first = self._mem_first()
        store = self.store
        if store is not None and (mem_first is None
                                  or ((next_seq - oldest) & 0xFFFFFF) < ((mem_first - oldest) & 0xFFFFFF)):
            out, after = store.read_from(next_seq, limit, stop_before=mem_first)
            if out:
                return out, after
            if mem_first is None:
                return [], next_seq
            next_seq = mem_first        # nothing more on disk before the ring: go on in memory
        with self.lock:
            if not self.packets:
                return [], next_seq
            first = self.packets[0][0]
            offset = (next_seq - first) & 0xFFFFFF
            if offset >= 0x800000:          # older than the ring (client fell behind / old resume)
                offset = 0
            if offset >= len(self.packets):  # not arrived yet
                return [], next_seq
            out = [self.packets[i] for i in range(offset, min(len(self.packets), offset + limit))]
        return out, (out[-1][0] + 1) & 0xFFFFFF

    def seq_for_time(self, t):
        """Where a request for data from time t can start: the first packet on disk that
        arrived after t (less a margin), else None (start at the oldest packet held)."""
        store = self.store
        return store.seq_at_time(t) if store is not None else None

    def next_seq(self):
        """Sequence number the next packet will get."""
        with self.lock:
            return (self.seq + 1) & 0xFFFFFF

    def has_seq(self, seq):
        """True when seq is between the oldest packet held (disk or memory) and the newest."""
        store = self.store
        if store is not None and store.first_seq() is not None:
            oldest = self.first_seq()
            return ((seq - oldest) & 0xFFFFFF) < ((self.next_seq() - oldest) & 0xFFFFFF)
        with self.lock:
            if not self.packets:
                return False
            return ((seq - self.packets[0][0]) & 0xFFFFFF) < len(self.packets)

    def snapshot_packets(self):
        with self.lock:
            return list(self.packets)

    # ------------------------------------------------------------------ reading (any thread)
    def stream_ids(self):
        with self.lock:
            return sorted(self.stats)

    def stats_snapshot(self):
        with self.lock:
            return {sid: dict(st) for sid, st in self.stats.items()}

    def window(self, sid, t0=None, t1=None):
        """[(start_epoch, rate, numpy float64 array)] of the buffered samples in [t0, t1].
        The arrays are read-only views: copy before changing them."""
        with self.lock:
            buf = self.buffers.get(sid)
            return buf.window(t0, t1) if buf else []

    def summary(self, sid, t0, t1):
        """Per-second (first bin, lo, hi, sum, count) of the last day for [t0, t1), or None."""
        with self.lock:
            s = self.summaries.get(sid)
            return s.query(t0, t1) if s is not None else None

    # --- which time is held (the backfill fetches exactly what is missing)
    def holes(self, sid, t0, t1, shortest):
        """[(from, to)] of [t0, t1) this PC has no data of for sid, without holes shorter than
        `shortest` s. Exact to the sample for the last day."""
        with self.lock:
            s = self.spans.get(sid)
            if s is not None:
                return s.holes(t0, t1, shortest)
        return [(t0, t1)] if t1 - t0 >= shortest else []

    def late_arrival(self, sid, hour):
        """When data of that hour (epoch s) last came late, i.e. behind newer data: time.time(),
        or None. For what was made from the recorded data of the hour (history.RecordedData)."""
        with self.lock:
            return self.late.get(sid, {}).get(hour)

    def held_channels(self):
        """The channels with data of the last day (also of the last run)."""
        with self.lock:
            return list(self.spans)

    def first_held(self, sid):
        """Where the held data of the last day begin (None: nothing)."""
        with self.lock:
            s = self.spans.get(sid)
            return s.a[0] if s is not None and s.a else None

    def coverage(self):
        """{sid: [[from, to], ...]}: the times held of every channel."""
        with self.lock:
            return {sid: self._coverage(sid) for sid in self.spans}

    def _coverage(self, sid):
        s = self.spans.get(sid)
        return [[round(a, 4), round(b, 4)] for a, b in s.list()] if s is not None else []

    def _load_held(self, sid, s):
        """What the last run held of a channel. One saved by a version before 2.7.6 did not note it:
        taken from its per-second summary."""
        pairs = s.held
        if pairs is None:
            bins = np.asarray(s.arrays(-1)["idx"])
            cut = np.flatnonzero(np.diff(bins) > 1)
            pairs = zip(bins[np.concatenate(([0], cut + 1))], bins[np.concatenate((cut, [-1]))] + 1) \
                if len(bins) else ()
        try:
            old = Spans.load(pairs)
        except (TypeError, ValueError):
            return
        if not old.b:
            return
        self._last_run[sid] = old.b[-1]
        for a, b in self.spans[sid].list() if sid in self.spans else ():
            old.add(a, b, 0.0)
        self.spans[sid] = old

    def first_time(self, sid):
        """From where on the live buffer has all this PC holds of sid (None: it has nothing). After a
        restart that is not its oldest sample: a hole of the last hour, filled now, is in the buffer,
        and the data of the last run behind it only in the summary."""
        with self.lock:
            buf = self.buffers.get(sid)
            first = buf.first if buf else None
            until = self._last_run.get(sid)
            if first is None or until is None or until <= first:
                return first
            spans, segs = self.spans.get(sid), buf.segments
            for i in range(len(segs) - 1, 0, -1):
                a, b = segs[i - 1].end, segs[i].start
                if a < until and b - a > 1.0 and spans is not None \
                        and sum(y - x for x, y in spans.holes(a, b, 0.0)) < b - a - 1.0:
                    return b
            return first

    def save_history(self, path):
        """Keep the per-second summaries of the last day, and which time exactly they are made of,
        for the next start. Any thread: the lock is held for one channel at a time."""
        def channels():
            since = history.oldest_bin()
            with self.lock:
                sids = sorted(self.summaries)
            for sid in sids:
                with self.lock:
                    s = self.summaries.get(sid)
                    one = None if s is None else (sid, s.rate, s.arrays(since), self._coverage(sid))
                if one is not None:
                    yield one
        with self._saving:
            return history.save_summaries(path, channels())

    def load_history(self, path):
        """The summaries saved by the last run (merged with anything already received)."""
        loaded = history.load_summaries(path)
        with self.lock:
            for sid, (rate, s) in loaded.items():
                cur, s.rate = self.summaries.get(sid), rate
                if cur is None:
                    self.summaries[sid] = s
                elif abs(cur.rate - rate) < 1e-6:
                    cur.load(s.arrays(-1))
                else:
                    self._aside.setdefault(sid, s)
                self._load_held(sid, s)
        return len(loaded)

    def latest_time(self):
        with self.lock:
            ends = [st["last_end"] for st in self.stats.values()]
        return max(ends) if ends else None

    def description(self, station):
        return self.descriptions.get(station, "")

    def forget_stream(self, sid):
        with self.lock:
            self.stats.pop(sid, None)
            self.buffers.pop(sid, None)
            self.summaries.pop(sid, None)
            self._aside.pop(sid, None)
            self.spans.pop(sid, None)
            self.late.pop(sid, None)
            self._last_run.pop(sid, None)

    def may_name(self, station, source_id):
        """True when another computer's link (source_id "net:..." / "slin:...") may give `station`
        its name: at least one of its channels comes over that link and none from one of this PC's
        own sources (an instrument, a Gecko) - a sender never names this PC's own stations, also
        not by sending one made-up channel of them."""
        with self.lock:
            sources = {str(st.get("source") or "") for st in self.stats.values()
                       if f"{st['net']}.{st['sta']}" == station}
        return source_id in sources and all(s.startswith(("net:", "slin:")) for s in sources)

    def forget_source(self, source_id):
        """Forget the channels whose data came from one source (a computer removed from the Data
        links): they leave the channel list. Returns their ids. Recordings and the packets
        already served stay."""
        with self.lock:
            sids = [sid for sid, st in self.stats.items() if st.get("source") == source_id]
        for sid in sids:
            self.forget_stream(sid)
        return sids

    def set_buffer_seconds(self, seconds):
        with self.lock:
            self.buffer_seconds = seconds
            for b in self.buffers.values():
                b.seconds = seconds
