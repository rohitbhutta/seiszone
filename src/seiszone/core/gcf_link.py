"""GcfLink - pulls GCF data from a Guralp digitiser / Scream server and turns it into miniSEED.

UDP ("gcf-udp", Scream protocol, default port 1567), the way Scream's own UDP pull works:
    GCFPING + GCFSEND:B, GCFSEND:B again every REFRESH s (servers drop pull clients that do
    not refresh), a fresh start after SILENT_RESTART s without blocks, GCFSTOP twice on stop
    (UDP may lose one; without it the instrument keeps sending to a port nobody reads).
TCP ("gcf-tcp"): the instrument streams BTP frames or bare blocks; every BTP frame is
    acknowledged, otherwise the instrument resends it.

Every data block becomes 512-byte Steim2 records named with src["gcf"]["net"/"sta"] and
src["gcf"]["map"] {gcf stream id: [loc, cha]}, with a sequence counter per channel; repeated
blocks (refreshes, BTP resends) are dropped before encoding. A non-empty map is the user's
channel selection: streams not in it are not used. Only with an empty map (a source added
without a channel list) are the names made by gcf.default_seed_name. A source belongs to one
digitiser: src["gcf"]["system_id"] (or, for older configs, the one the probe found, else the
first one seen) - blocks of other digitisers behind the same Scream server are dropped, so two
units with the same stream names never mix. Status blocks carry text from the instrument and
are logged.

Earlier data (2.7.6): GCF itself only sends what is measured now. What is missing of the last day
is fetched in the background (_older_data), the newest first, in the two ways the maker documents:
* blocks by number (DM24 MkIII manual 8.2.3), for servers whose datagrams have the trailer of
  that manual (version 40): TCP on the same port; 0xFE is answered with the oldest block number
  held (2 bytes, big-endian), 0xFF + number with that block as in its datagram, or FF FF FF FF
  when it is gone. Numbers that were lost on the way (UDP) are asked for the same way. The TCP
  form for version 45 datagrams is not published, so those servers are not asked;
* the memory card of a unit with a web page (core/card_fill.py): the Minimus family.
"""

import asyncio
import collections
import logging
import socket
import time

from . import gcf, mseed, netinfo, seedlink_client, utc_clock
from .card_fill import CardFill, only_missing
from .links import CONNECTED, CONNECTING, ERROR, STOPPED, WAITING, Link

log = logging.getLogger("seiszone")

REFRESH = 20            # s between GCFSEND:B refreshes
SILENT_RESTART = 60     # s without blocks before the pull is started again / TCP reconnected
CONNECT_TIMEOUT = 15
POLL = 0.5              # s; how quickly stop and kick are noticed
RECLEN = 512
SEEN_MAX = 20000        # remembered (stream, start) keys for dropping repeated blocks
REFUSED = "server refused (GCFNOSV)"
NUMBERED = 40           # datagram version whose blocks can be asked for again by number
NUMBERS = gcf.NUMBER_SPAN[NUMBERED]
RECOVER_WAIT = 1.0      # s after the first block before older ones are asked for
RECOVER_TIMEOUT = 10    # s for one answer
RECOVER_BATCH = 48      # blocks asked for (newest first) before they are handed on in order
RECOVER_AGAIN = 30.0    # s between two looks for numbers lost on the way
RECOVER_TRIES = 3       # connections in a row without a new block before that is given up
LOST_MAX = 5000         # a bigger jump of the numbers is a new start of the server, no loss


def block_records(names, b, seqs):
    """miniSEED Records for one GCF data block. `names` is src["gcf"]; `seqs` holds the next
    record sequence number per "loc.cha" and is updated."""
    mapped = (names.get("map") or {}).get(b.stream_id)
    loc, cha = mapped if mapped else gcf.default_seed_name(b.stream_id, b.rate)
    rfac, rmul = mseed.seed_rate(b.rate)
    key = f"{loc}.{cha}"
    data, seqs[key] = mseed.encode_segment(names.get("net", "XX"), names.get("sta", "GCF"), loc, cha,
                                           rfac, rmul, b.start, b.samples, seq_start=seqs.get(key, 1),
                                           reclen=RECLEN)
    return [mseed.parse_record(data, i, check=False)[0] for i in range(0, len(data), RECLEN)]


async def _end(task):
    """Cancel a background task and wait until it has ended."""
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


class _BlockServer:
    """Blocks by number from a GCF server (the maker's DM24 MkIII manual 8.2.3)."""

    SIZE = gcf.V40_BLOCK + 5 + gcf.V40_NAME      # the block as in its datagram

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def open(cls, host, port):
        return cls(*await asyncio.wait_for(asyncio.open_connection(host, port), CONNECT_TIMEOUT))

    async def _ask(self, command, n):
        self.writer.write(command)
        await self.writer.drain()
        return await asyncio.wait_for(self.reader.readexactly(n), RECOVER_TIMEOUT)

    async def oldest(self):
        return int.from_bytes(await self._ask(b"\xfe", 2), "big")

    async def block(self, n):
        """Block number n, or None when the server no longer has it. ValueError: something else
        came (a server that does not work this way)."""
        d = await self._ask(b"\xff" + n.to_bytes(2, "big"), 4)
        if d == b"\xff" * 4:
            return None
        d += await asyncio.wait_for(self.reader.readexactly(self.SIZE - 4), RECOVER_TIMEOUT)
        b = gcf.parse_datagram(d)
        trailer = gcf.scream_trailer(d, b.size) if b is not None else None
        if trailer is None or trailer[:2] != (NUMBERED, n):
            raise ValueError("unexpected answer")
        return b

    def close(self):
        self.writer.close()


class _Broken(Exception):
    """The connection for older blocks broke after block number n was fetched."""

    def __init__(self, n, reason):
        super().__init__(n, reason)
        self.n, self.reason = n, reason


class _UdpProtocol(asyncio.DatagramProtocol):
    """Replies (GCFACKN / GCFNOSV) change the link state; everything else is queued as data."""

    def __init__(self, link, queue):
        self.link = link
        self.queue = queue

    def datagram_received(self, data, addr):
        link = self.link
        if data.startswith(b"GCFACKN"):
            if link.state in (CONNECTING, REFUSED):
                link.set_state(CONNECTED, "GCFACKN received, waiting for blocks")
                log.info("GCF %s answered GCFPING", link.label)
        elif data.startswith(b"GCFNOSV"):
            if link.state != REFUSED:
                log.warning("GCF %s: the server refused the pull (GCFNOSV)", link.label)
            link.set_state(REFUSED)
        else:
            try:
                self.queue.put_nowait(data)
            except asyncio.QueueFull:
                pass  # the engine is far behind; the blocks come again after the next refresh

    def error_received(self, exc):
        # Windows reports an ICMP "port unreachable" as an error on the next receive
        log.debug("GCF %s: %s", self.link.label, exc)


class GcfLink(Link):
    kind = "gcf-udp"

    def __init__(self, src, hub, state=None):
        super().__init__(src, hub, state)
        self.kind = src.get("kind", "gcf-udp")
        self.names = src.get("gcf") or {}
        self.seqs = {}                           # "loc.cha" -> next miniSEED sequence number
        self.seen = collections.OrderedDict()    # (system id, stream id, start) of blocks already used
        self.blocks = 0
        self.last_block = 0.0
        self.skipped = 0                         # blocks of streams that are not selected
        self.foreign = 0                         # blocks of another digitiser (system id)
        found = str((src.get("details") or {}).get("system_id") or "")
        self.system_id = self.names.get("system_id") or (found if found and "," not in found else None)
        self._noted = set()                      # stream / system ids already logged as skipped
        self.old_seqs = {}                       # as seqs, for blocks fetched later
        self.recovered = 0                       # blocks fetched again by number
        self._number = None                      # number of the newest datagram (NUMBERED servers)
        self._first_number = None                # number of this connection's first datagram
        self._lost = {}                          # numbers that did not arrive -> times asked for
        self._card = None                        # CardFill
        self._last_error = ""

    @property
    def label(self):
        return f"{self.src.get('name') or self.id} ({self.address})"

    def status(self):
        st = super().status()
        st["blocks"] = self.blocks
        st["last_block"] = self.last_block
        st["skipped"] = self.skipped
        st["foreign"] = self.foreign
        return st

    def handle_block(self, b):
        """Use one decoded block (None = not a block: ignored)."""
        if b is None:
            return
        if self.system_id is None:
            self.system_id = b.system_id
            log.info("GCF %s: using digitiser %s", self.label, b.system_id)
        if b.system_id != self.system_id:
            self.foreign += 1
            if ("sys", b.system_id) not in self._noted:
                self._noted.add(("sys", b.system_id))
                log.info("GCF %s: blocks of digitiser %s ignored (this source is %s)", self.label,
                         b.system_id, self.system_id)
            return
        if b.is_status:
            log.info("GCF %s status %s: %s", self.label, b.stream_id, (b.status_text or "")[:500])
            return
        key = (b.system_id, b.stream_id, round(b.start, 3))
        if key in self.seen:
            self.duplicates += 1
            return
        self.seen[key] = True
        if len(self.seen) > SEEN_MAX:
            self.seen.popitem(last=False)
        self.blocks += 1
        self.last_block = time.time()
        gmap = self.names.get("map") or {}
        if gmap and b.stream_id not in gmap:   # not selected by the user
            self.skipped += 1
            if b.stream_id not in self._noted:
                self._noted.add(b.stream_id)
                log.debug("GCF %s: stream %s is not selected - not used", self.label, b.stream_id)
            return
        for rec in block_records(self.names, b, self.seqs):
            self.feed(rec)

    # ------------------------------------------------------------------ earlier data
    def _note_number(self, data, b):
        """Follow the block numbers of a server that gives blocks again by number."""
        trailer = gcf.scream_trailer(data, b.size) if b is not None else None
        if trailer is None or trailer[0] != NUMBERED:
            return
        n = trailer[1]
        if self._number is None:
            self._number = self._first_number = n
            return
        step = (n - self._number) % NUMBERS
        if step >= NUMBERS // 2:                 # a late or repeated one
            self._lost.pop(n, None)
            return
        if 1 < step < LOST_MAX:
            for k in range(1, step):
                self._lost[(self._number + k) % NUMBERS] = 0
            for k in list(self._lost)[:-LOST_MAX]:
                del self._lost[k]
        self._number = n

    async def _older_data(self):
        """The task beside a connection that brings what is missing of the last day."""
        seconds = seedlink_client.BACKFILL_SECONDS
        blocks = self.blocks
        while self.blocks == blocks:
            await asyncio.sleep(0.1)
        await asyncio.sleep(RECOVER_WAIT)
        if seconds <= 0:
            return
        if self._card is None:
            self._card = CardFill(self, seconds)
        try:
            by_number = self._first_number is not None and await self._recover_older(seconds)
            async with asyncio.TaskGroup() as tasks:       # (one that fails takes the other with it)
                tasks.create_task(self._card.run())
                if by_number:
                    tasks.create_task(self._recover_lost())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("GCF %s: fetching earlier data", self.label)

    async def _recover_older(self, seconds):
        """The blocks from before this connection the server still holds, the newest first, as far
        as something is missing. False: this server does not give blocks again."""
        n, before, first = self._first_number, self.recovered, utc_clock.now() - seconds
        works, tries = False, 0
        try:
            while tries < RECOVER_TRIES:
                conn, at, got, pause = None, n, False, RECOVER_AGAIN
                try:
                    conn = await _BlockServer.open(self.src["host"], int(self.src["port"]))
                    left = (n - await conn.oldest()) % NUMBERS
                    if not works:
                        log.info("GCF %s: the server still holds %d earlier blocks - fetching what is missing",
                                 self.label, left)
                    while left > 0:
                        n, ended = await self._recover_batch(conn, n, min(left, RECOVER_BATCH), first)
                        works, left = True, 0 if ended else (left - RECOVER_BATCH)
                    log.info("GCF %s: %d earlier blocks fetched", self.label, self.recovered - before)
                    return True
                except _Broken as e:             # in the middle of a batch: n is where it was
                    n, got, reason = e.n, e.n != at, e.reason
                    works = works or got
                    if works and isinstance(reason, ValueError):     # one damaged block: go on behind it
                        n, pause = (n - 1) % NUMBERS, RECOVER_WAIT
                except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
                    reason = e
                finally:
                    if conn is not None:
                        conn.close()
                text = str(reason) or type(reason).__name__
                if not works:
                    log.info("GCF %s: gives no earlier blocks by number (%s)", self.label, text)
                    return False
                tries = 0 if got else tries + 1
                log.info("GCF %s: fetching earlier blocks stopped (%s); going on in %d s", self.label, text, pause)
                await asyncio.sleep(pause)
            return True
        finally:
            self.fetching("")

    async def _recover_batch(self, conn, n, count, first):
        """`count` blocks before number n, handed on also when the connection breaks in between
        (_Broken). Returns (the last number, True when there is no need to go on)."""
        batch, ended, broken = [], False, None
        for _ in range(count):
            try:
                b = await conn.block((n - 1) % NUMBERS)
            except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
                broken = e
                break
            if b is None:                        # gone meanwhile, and so are all before it
                ended = True
                break
            n = (n - 1) % NUMBERS
            batch.append(b)
        for b in reversed(batch):                # in order: the live buffer grows piece by piece
            self._add_old(b, first)
        times = [b.start for b in batch if not b.is_status and b.system_id == self.system_id]
        if times:
            self.fetching(f"fetching earlier data, now at {mseed.fmt_time(min(times))}")
        if broken is not None:
            raise _Broken(n, broken)
        return n, ended or bool(times) and max(times) < self._missing_from(first)

    def _missing_from(self, first):
        """Where the oldest hole of the last day begins, over all channels (far ahead: no hole)."""
        out = float("inf")
        for sid, st in self.hub.stats_snapshot().items():
            if st.get("source") == self.id:
                holes = self.hub.holes(sid, first, st["last_end"], 2.0)
                out = min(out, holes[0][0] if holes else out)
        return out

    async def _recover_lost(self):
        """Ask again for the datagrams that did not arrive (each number at most three times)."""
        while True:
            await asyncio.sleep(RECOVER_AGAIN)
            numbers = [n for n, k in self._lost.items() if k < 3]
            if not numbers:
                continue
            conn = None
            try:
                conn = await _BlockServer.open(self.src["host"], int(self.src["port"]))
                for n in numbers:
                    self._lost[n] = self._lost.get(n, 0) + 1
                    b = await conn.block(n)
                    self._lost.pop(n, None)
                    if b is not None:
                        self._add_old(b, 0.0)
            except (OSError, TimeoutError, asyncio.IncompleteReadError, ValueError) as e:
                log.debug("GCF %s: asking for lost blocks: %s", self.label, e)
            finally:
                if conn is not None:
                    conn.close()

    def _add_old(self, b, first):
        """Use a block fetched again: like handle_block, but only what is missing of it."""
        gmap = self.names.get("map") or {}
        if b.is_status or b.system_id != self.system_id or (gmap and b.stream_id not in gmap):
            return
        self.recovered += 1
        for rec in block_records(self.names, b, self.old_seqs):
            for part in only_missing(self.hub, rec, rec.sid, first):
                if self.hub.add_record(part, self.id):
                    self.packets += 1

    async def run(self, stop):
        g = self.names
        if g.get("desc"):
            self.hub.descriptions[f"{g.get('net', 'XX')}.{g.get('sta', 'GCF')}"] = g["desc"]
        session = self._udp_session if self.kind == "gcf-udp" else self._tcp_session
        while not stop.is_set():
            before = self.blocks
            try:
                await session(stop)
            except (OSError, TimeoutError) as e:
                self._error(str(e) or "connection timed out")
            except Exception as e:
                log.exception("GCF %s failed", self.label)
                self._error(f"{type(e).__name__}: {e}")
            if stop.is_set():
                break
            self.failures = 0 if self.blocks > before else self.failures + 1
            if self.kick.is_set():  # TCP: the user asked for a new connection now
                self.kick.clear()
                continue
            if await self.pause(stop):
                break
        self.set_state(STOPPED)

    def _error(self, detail):
        self.set_state(ERROR, detail)
        if detail != self._last_error:
            log.warning("GCF %s: %s", self.label, detail)
        self._last_error = detail

    # ------------------------------------------------------------------ UDP pull
    async def _udp_session(self, stop):
        loop = asyncio.get_running_loop()
        host, port = self.src["host"], int(self.src["port"])
        self.set_state(CONNECTING, f"GCFPING to {host}:{port}")
        infos = await self._until_stop(
            loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM), stop, CONNECT_TIMEOUT)
        if infos is None:
            return
        addr = infos[0][4]
        queue = asyncio.Queue(maxsize=5000)
        older = None
        # an instrument briefly unreachable must not leave the socket deaf until the next restart
        transport, _p = await loop.create_datagram_endpoint(lambda: _UdpProtocol(self, queue),
                                                            sock=netinfo.udp_socket("0.0.0.0", 0))
        try:
            self.since = time.time()
            self.kick.clear()
            transport.sendto(b"GCFPING", addr)
            transport.sendto(b"GCFSEND:B", addr)
            last_send = started = time.time()
            self._number = self._first_number = None
            self._lost.clear()
            older = asyncio.ensure_future(self._older_data())
            while not stop.is_set():
                try:
                    data = await asyncio.wait_for(queue.get(), POLL)
                    self.bytes += len(data)
                    b = gcf.parse_datagram(data)
                    self._note_number(data, b)
                    self.handle_block(b)
                except TimeoutError:
                    pass
                now = time.time()
                if self.kick.is_set():
                    self.kick.clear()
                    transport.sendto(b"GCFPING", addr)
                    transport.sendto(b"GCFSEND:B", addr)
                    last_send = now
                    log.info("GCF %s: GCFPING + GCFSEND:B sent on request", self.label)
                elif now - last_send > REFRESH:
                    transport.sendto(b"GCFSEND:B", addr)
                    last_send = now
                if now - max(self.last_block, started) > SILENT_RESTART:
                    self.set_state(WAITING, f"no data for {SILENT_RESTART} s - asking again")
                    log.warning("GCF %s: no blocks for %d s, starting the pull again", self.label, SILENT_RESTART)
                    return
        finally:
            await _end(older)
            for _ in range(2):
                transport.sendto(b"GCFSTOP", addr)
            await self._flush(transport)
            transport.close()

    @staticmethod
    async def _flush(transport, timeout=0.5):
        """Let queued datagrams leave before closing (on Windows the second GCFSTOP is still
        queued right after sendto, and close() would drop it)."""
        end = time.monotonic() + timeout
        while transport.get_write_buffer_size() and time.monotonic() < end:
            await asyncio.sleep(0.01)

    # ------------------------------------------------------------------ TCP stream
    async def _tcp_session(self, stop):
        host, port = self.src["host"], int(self.src["port"])
        self.set_state(CONNECTING, f"TCP {host}:{port}")
        conn = await self._until_stop(asyncio.open_connection(host, port), stop, CONNECT_TIMEOUT)
        if conn is None:
            return
        reader, writer = conn
        self.since = time.time()
        self.kick.clear()
        self.set_state(CONNECTED, "waiting for blocks")
        log.info("GCF %s: connected", self.label)
        parser = gcf.StreamParser()
        last_data = time.time()
        older = asyncio.ensure_future(self._older_data())
        try:
            while not stop.is_set():
                if self.kick.is_set():  # TCP has no GCFSEND:B: reconnect at once instead
                    self.set_state(CONNECTING, "reconnecting on request")
                    log.info("GCF %s: reconnecting on request", self.label)
                    return
                try:
                    data = await asyncio.wait_for(reader.read(65536), POLL)
                except TimeoutError:
                    if time.time() - last_data > SILENT_RESTART:
                        self.set_state(WAITING, f"no data for {SILENT_RESTART} s - reconnecting")
                        log.warning("GCF %s: no data for %d s, reconnecting", self.label, SILENT_RESTART)
                        return
                    continue
                if not data:
                    self.set_state(WAITING, "closed by the instrument")
                    log.info("GCF %s: connection closed by the instrument", self.label)
                    return
                last_data = time.time()
                self.bytes += len(data)
                for b, ack in parser.feed(data):
                    if ack:
                        writer.write(ack)
                    self.handle_block(b)
                await writer.drain()
        finally:
            await _end(older)
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 2)
            except (OSError, TimeoutError):
                pass
