"""A pretend instrument on 127.0.0.1 for the tests of the backfill (never a real one).

It behaves like the units SeismoVerse reads: a SeedLink server with a buffer of a limited number of
records, the web page with "download recorded data by time" (the maker's manual: /data?channel=...
&from=...&to=...), and a GCF server (UDP, with the numbered blocks of the maker's DM24 manual 8.2:
0xFE = the oldest block number, 0xFF + number = that block again, over TCP on the same port).

Every sample is a function of the channel and its time (`value`), so a test can check that each
sample SeismoVerse got is the right one at the right place."""

import asyncio
import fnmatch
import re
import socket
import struct
import time
import urllib.parse

import numpy as np

from seiszone.core import gcf, mseed
from seiszone.core.seedlink_server import _parse_sl_time, build_info_records

NET, STA = "KS", "HEM"
RATE = 20
CHANS = ("HNZ", "HNN", "HNE")
SYSTEM = "HEMA"


def value(cha, k):
    """Sample number k (time k / rate) of a channel."""
    k = np.asarray(k, dtype=np.int64)
    return ((k * 7919 + sum(map(ord, cha)) * 131) % 2001 - 1000).astype(np.int64)


def records(cha, k0, k1, rate=RATE, loc="0J", reclen=512, net=NET, sta=STA):
    if k1 <= k0:
        return []
    return mseed.encode_records(net, sta, loc, cha, rate, k0 / rate, value(cha, np.arange(k0, k1)), reclen=reclen)


def wrong_samples(hub, sid, t0, t1, rate=RATE):
    """How many samples the hub holds in [t0, t1) that are not what the instrument measured."""
    cha, bad = sid.split(".")[3], 0
    for start, _r, y in hub.window(sid, t0, t1):
        k = np.round(start * rate).astype(np.int64) + np.arange(len(y))
        bad += int(np.count_nonzero(np.asarray(y) != value(cha, k)))
    return bad


def covered(hub, sid, t0, t1):
    """Share of the seconds of [t0, t1) for which the hub holds data (its summary of the last day)."""
    s = hub.summary(sid, t0, t1)
    return 0.0 if s is None or not len(s[4]) else float(np.count_nonzero(s[4])) / len(s[4])


class Unit:
    """hours: data before now. ring: SeedLink records kept (None: all). time_ok: answers TIME.
    bps: speed of one SeedLink connection (bits/s). soh: the first live record is of a slow
    state-of-health channel that began minutes ago. drop_after: the first TIME connections are cut
    after that many records each. card: hours on the memory card (None: no web page).
    card_rate: sample rate on the card. card_lag: s before the newest data are on the card.
    card_slow: requests for more than this many s of data get no answer. rate_changed: s before now
    the sample rate was another one. card_endless: every request is answered without an end.
    gcf_ring: GCF blocks kept for a request by number. maker: the second line it says to HELLO.
    late: (channel, s): that channel's first live record comes only so long after the start.
    live_lag: a connection that asks for no time gets every new record so many s after the others."""

    def __init__(self, hours=2.0, ring=None, time_ok=True, bps=None, soh=False, drop_after=(), card=None,
                 card_rate=RATE, card_lag=0.0, card_slow=None, rate_changed=None, card_endless=False, gcf_ring=0, version=40, chans=CHANS, info=True,
                 maker="Guralp Systems Ltd", late=("", 0.0), live_lag=0.0):
        self.maker, self.late, self.live_lag = maker, late, live_lag
        self.time_ok, self.bps, self.soh, self.info = time_ok, bps, soh, info
        self.ring, self.drops, self.chans = ring, list(drop_after), chans
        self.card, self.card_rate, self.card_lag = card, card_rate, card_lag
        self.card_slow, self.rate_changed, self.card_endless = card_slow, rate_changed, card_endless
        self.sent_web = 0
        self.version, self.gcf_ring = version, gcf_ring
        self.t0 = float(int(time.time()))
        self.k = int(self.t0 * RATE)
        self.kept, self.seq = [], 100
        self.wake = asyncio.Event()
        self.said = []           # SeedLink command lines, all connections
        self.asked = []          # web paths asked for
        self.gcf_asked = []      # block numbers asked for again
        self.blocks, self.number = [], 5000
        self.gcf_client = None
        recs = []
        if hours:
            for c in chans:
                recs += records(c, self.k - int(hours * 3600 * RATE), self.k)
        for r in sorted(recs, key=lambda r: r.end):
            self._keep(r)

    # --- life cycle
    async def __aenter__(self):
        self._servers = []
        s = await asyncio.start_server(self._seedlink, "127.0.0.1", 0)
        self._servers.append(s)
        self.port = s.sockets[0].getsockname()[1]
        s = await asyncio.start_server(self._http, "127.0.0.1", 0)
        self._servers.append(s)
        self.http_port = s.sockets[0].getsockname()[1]
        for _ in range(500):     # the GCF port: the same number over UDP and TCP
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.bind(("127.0.0.1", 0))
            try:
                s = await asyncio.start_server(self._gcf_tcp, "127.0.0.1", u.getsockname()[1])
                break
            except OSError:
                u.close()
        self._servers.append(s)
        self.gcf_port = u.getsockname()[1]
        unit = self

        class Udp(asyncio.DatagramProtocol):
            def connection_made(self, tr):
                unit.udp = tr

            def datagram_received(self, d, addr):
                if d.startswith(b"GCFPING"):
                    unit.udp.sendto(b"GCFACKN\0", addr)
                elif d.startswith(b"GCFSEND"):
                    unit.gcf_client = addr
                elif d.startswith(b"GCFSTOP"):
                    unit.gcf_client = None
        await asyncio.get_running_loop().create_datagram_endpoint(Udp, sock=u)
        self._live = asyncio.ensure_future(self._feed())
        return self

    async def __aexit__(self, *exc):
        self._live.cancel()
        self.udp.close()
        for s in self._servers:
            s.close()
            s.close_clients()
        await asyncio.sleep(0)

    # --- data
    def _keep(self, rec):
        self.seq = (self.seq + 1) & 0xFFFFFF
        self.kept.append((self.seq, rec))
        if self.ring and len(self.kept) > self.ring:
            del self.kept[:len(self.kept) - self.ring]

    async def _feed(self):
        """Live data: half a second of every channel, every half second."""
        if self.soh:             # a slow channel's record that began ten minutes ago comes first
            await asyncio.sleep(0.3)
            t = int(self.t0) - 600
            self._keep(mseed.encode_records(NET, STA, "9R", "LIO", 1, t, np.arange(600) % 50)[0])
            self._woke()
        step = RATE // 2
        for i in range(self.gcf_ring // len(self.chans), 0, -1):
            for c in self.chans:     # held for a request by number (8 s each, oldest first)
                self._block(c, self.k - i * 8 * RATE, 8 * RATE, send=False)
        while True:
            await asyncio.sleep(0.5)
            for c in self.chans:
                if c == self.late[0] and self.k < (self.t0 + self.late[1]) * RATE:
                    continue
                for r in records(c, self.k, self.k + step):
                    self._keep(r)
            if self.k % RATE == 0:
                for c in self.chans:
                    self._block(c, self.k, RATE)
            self.k += step
            self._woke()

    def _woke(self):
        self.wake.set()
        self.wake = asyncio.Event()

    def _block(self, cha, k0, n, send=True):
        block = gcf.encode_block(SYSTEM, f"{STA}{cha[2]}0"[-6:], k0 / RATE, RATE, value(cha, np.arange(k0, k0 + n)))
        self.number += 1
        pkt = gcf.scream_packet(block, self.number, f"{SYSTEM}-{cha}/test/unit", self.version)
        self.blocks.append((self.number, pkt))
        del self.blocks[:max(0, len(self.blocks) - max(1, self.gcf_ring))]
        if send and self.gcf_client:
            self.udp.sendto(pkt, self.gcf_client)

    # --- SeedLink
    async def _seedlink(self, r, w):
        begin = seq = None
        multi, select = False, []
        cut = None
        try:
            while True:
                line = (await r.readline()).decode("ascii", "replace").strip()
                if not line:
                    return
                self.said.append(line)
                verb, *args = line.split()
                if verb == "HELLO":
                    name = "MINP-7461 HEM" if "Guralp" in self.maker else "ring"
                    w.write(f"SeedLink v3.0 ({name}) :: SLPROTO:3.0\r\n{self.maker}\r\n".encode())
                elif verb == "STATION":
                    multi = True
                    w.write(b"OK\r\n")
                elif verb == "SELECT":
                    select.append(args[0])
                    w.write(b"OK\r\n")
                elif verb == "INFO":
                    if not self.info:
                        w.write(b"ERROR\r\n")
                        continue
                    xml = (f'<?xml version="1.0"?><seedlink><station name="{STA}" network="{NET}" description="HEM" '
                           f'begin_seq="{self.kept[0][0]:06X}" end_seq="{self.kept[-1][0]:06X}">'
                           + "".join(f'<stream location="0J" seedname="{c}" type="D"/>' for c in self.chans)
                           + "</station></seedlink>")
                    for p in build_info_records(xml):
                        w.write(p)
                elif verb == "TIME" and not self.time_ok:
                    w.write(b"ERROR\r\n")
                elif verb in ("TIME", "DATA"):
                    if verb == "TIME":
                        begin = _parse_sl_time(args[0])
                        cut = self.drops.pop(0) if self.drops else None
                    elif args:
                        seq = int(args[0], 16)
                        if len(args) > 1:        # (a time as well: it says where, as in real servers)
                            begin = _parse_sl_time(args[1])
                    if not multi:
                        break
                    w.write(b"OK\r\n")
                elif verb == "END":
                    break
                elif verb == "BYE":
                    return
            pos = self.seq + 1
            if begin is not None:
                # (a record with a wrong time, far ahead, is not where it looks for the time)
                pos = next((s for s, x in self.kept if begin < x.end < self.t0 + 7200), pos)
            elif seq is not None:
                pos = max(seq, self.kept[0][0])
            sent = 0
            while True:
                ev = self.wake
                out = [(s, x) for s, x in self.kept if s >= pos and (
                    not select or any(fnmatch.fnmatchcase(f"{x.loc:<2}{x.cha}", p) for p in select))]
                last = self.kept[-1][0]
                for i in range(0, len(out), 16):
                    part = out[i:i + 16]
                    if cut is not None and sent + len(part) > cut:
                        return           # the line is cut in the middle
                    w.write(b"".join(b"SL%06X" % s + x.raw for s, x in part))
                    await w.drain()
                    sent += len(part)
                    pos = part[-1][0] + 1
                    if self.bps:
                        await asyncio.sleep(len(part) * 520 * 8 / self.bps)
                pos = max(pos, last + 1)
                await ev.wait()
                if self.live_lag and begin is None:
                    await asyncio.sleep(self.live_lag)
        except (ConnectionError, OSError):
            pass
        finally:
            w.close()

    # --- the web page and the memory card
    async def _http(self, r, w):
        try:
            head = await r.readuntil(b"\r\n\r\n")
            path = head.split()[1].decode()
            self.asked.append(path)
            u = urllib.parse.urlsplit(path)
            body = None
            if self.card is not None and u.path == "/tab9.html":
                body = ('<html><select id="channel">' + "".join(
                    f'<option value="S0Seis{c[2]}A" text="{NET}.{STA}.0L.{c} [S0Seis{c[2]}A]">'
                    f"{NET}.{STA}.0L.{c} [S0Seis{c[2]}A]</option>\n" for c in self.chans)
                    + '<option value="S0TemprA" text="x">KS.HEM.9T.LKO [S0TemprA]</option></select></html>').encode()
            elif self.card is not None and u.path == "/data":
                q = urllib.parse.parse_qs(u.query)
                tap = q["channel"][0]
                a, b = float(q["from"][0]), float(q["to"][0])
                if self.card_slow and b - a > self.card_slow:
                    await asyncio.sleep(3)
                    return
                body = b""
                m = re.fullmatch(r"S0Seis([ZNE])A", tap)
                if m:
                    rate = self.card_rate
                    first = self.t0 - self.card * 3600
                    last = time.time() - self.card_lag
                    a, b = max(a - 7, first), min(b + 7, last)     # whole records: a little more than asked
                    split = max(a, self.t0 - self.rate_changed) if self.rate_changed else a
                    parts = ((a, min(b, split), 50), (split, b, rate))
                    body = b"".join(x.raw for t, u, r_ in parts for x in records(
                        "HN" + m.group(1), int(t * r_), int(u * r_), r_, loc="0L", reclen=4096))
            if body is None:
                w.write(b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n")
            else:
                w.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
                while True:
                    for i in range(0, len(body), 30000):
                        w.write(body[i:i + 30000])
                        self.sent_web += len(body[i:i + 30000])
                        await w.drain()
                    if not self.card_endless or not body or "channel=" not in path:
                        break
            await w.drain()
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            w.close()

    # --- GCF blocks again, by number (the maker's DM24 manual 8.2.3)
    async def _gcf_tcp(self, r, w):
        try:
            while self.gcf_ring:
                cmd = await r.readexactly(1)
                if cmd == b"\xfe":
                    w.write(struct.pack(">H", self.blocks[0][0] & 0xFFFF))
                elif cmd == b"\xff":
                    n = struct.unpack(">H", await r.readexactly(2))[0]
                    self.gcf_asked.append(n)
                    w.write(next((p for k, p in self.blocks if k & 0xFFFF == n), b"\xff" * 4))
                else:
                    return
                await w.drain()
        except (ConnectionError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            w.close()


class BadLine:
    """A line to `port` like a failing VPN (measured on a real one, there 10 to 100 x slower): all its
    connections share `speed` bytes/s; `up` s after it began it goes silent without a word, `down` s
    later every connection breaks; and so on. `breaks`: how often it did."""

    def __init__(self, port, speed, up, down):
        self.to, self.speed, self.up, self.down = port, speed, up, down
        self.port, self.breaks, self.free, self.began, self.open = 0, 0, 0.0, time.monotonic(), set()

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        self._task = asyncio.ensure_future(self._breaks())
        return self

    async def __aexit__(self, *_exc):
        self._task.cancel()
        self._server.close()
        self._break()

    def _silent(self):
        return (time.monotonic() - self.began) % (self.up + self.down) > self.up

    def _break(self):
        for w in list(self.open):
            w.transport.abort()

    async def _breaks(self):
        was = False
        while True:
            await asyncio.sleep(0.02)
            now = self._silent()
            if was and not now:
                self.breaks += 1
                self._break()
            was = now

    async def _pump(self, reader, writer):
        try:
            while data := await reader.read(16384):
                self.free = max(self.free, time.monotonic()) + len(data) / self.speed
                await asyncio.sleep(max(0.0, self.free - time.monotonic()))
                while self._silent():
                    await asyncio.sleep(0.02)
                writer.write(data)
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()

    async def _handle(self, reader, writer):
        if self._silent():
            writer.transport.abort()
            return
        r2, w2 = await asyncio.open_connection("127.0.0.1", self.to)
        self.open |= {writer, w2}
        await asyncio.gather(self._pump(reader, w2), self._pump(r2, writer))
        self.open -= {writer, w2}
