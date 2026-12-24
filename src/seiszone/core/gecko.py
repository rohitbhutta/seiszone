"""Kelunji Gecko recorders over their serial-to-TCP link (USR-W610, modem), in both directions:

  * the Gecko calls (USR-W610 as TCP Client): its telemetry port is configured to call a "hub" at
    this PC (TCP 58772 by default); the Engine listens there and hands every connection to
    GeckoReceiver.handle();
  * SeismoVerse calls (USR-W610 as TCP Server, 2.7.7): a source of its own, added with IP address
    and port like any instrument - GeckoLink, one per Gecko, any number of them, also all on the
    same port number (each has its own address).

No vendor streaming software is needed: SeisZone speaks the Gecko's native telemetry framing
itself. The byte-level behaviour below (hello, `sampling 1`, `? "sitename"`, acknowledgement
rhythm, 120 s silence) was reverse engineered and proven against a real SMR03 that called - change
it only with a new capture. GeckoLink says exactly the same after it has called; that a real Gecko
answers it the same way is not proven yet (2026-12-23: pretend recorders only).

Names: one table (config["gecko"]["rename"], by serial number) for both directions, held by the
GeckoReceiver. Two recorders with one station name would become one station: note() says so.

Frame:  0x55 | type u8 | len u16 | src u32 | dst u32 | time u32 | seq u8 |
        payload[len] | xor32 u32          (all little-endian)
time = seconds since 2000-01-01, xor32 = for each byte: a ^= b; a = ror(a, 8)
Gecko -> hub: 0xFC hello, 0x8A text (station_name=..., settings answers, SOH lines),
              0x88 512-byte miniSEED record (seq = link counter, wraps 255 -> 0)
hub -> Gecko: 0xFB hello, 0xFD hello reply, 0xFF ack (seq = last packet received),
              0x8A text commands ("sampling 1", '? "setting"')
"""

import asyncio
import logging
import re
import struct
import time

from . import mseed
from .links import CONNECTED, CONNECTING, ERROR, STOPPED, Link

log = logging.getLogger("seiszone")

RAS_EPOCH = 946684800  # 2000-01-01T00:00:00Z
T_MSEED, T_TEXT, T_HELLO, T_HUB_HELLO, T_HELLO_REPLY, T_ACK = 0x88, 0x8A, 0xFC, 0xFB, 0xFD, 0xFF
HUB_ID = 1
HDR = struct.Struct("<BBHIIIB")  # 17 bytes (serials are unsigned: 0x82000143 stays positive)
FROM_GECKO = frozenset((T_MSEED, T_TEXT, T_HELLO))      # what a recorder sends
FRAME_TYPES = FROM_GECKO | {T_HUB_HELLO, T_HELLO_REPLY, T_ACK}
MAX_PAYLOAD = 4096     # real 0x88 frames carry 512 bytes; a longer length is a false sync byte
SILENCE = 120          # s without any byte before the link is closed (the Gecko calls again)
FIRST_ANSWER = 30      # s a Gecko that was called has for its first answer
CONNECT_TIMEOUT = 15
NO_ANSWER = "connected, but the Gecko does not answer (check the cable and the serial settings of its USR-W610)"
IS_A_HUB = "a program that receives Geckos answers there, not a Gecko"
NOBODY = "nothing answers on port {port} there (set the Gecko's USR-W610 to TCP Server with this port)"
START_COMMANDS = (b"sampling 1", b'? "sitename"')
NAME_OK = re.compile(r"^[A-Za-z0-9]*$")


def xor32(data):
    a = 0
    for b in data:
        a ^= b
        a = ((a >> 8) | (a << 24)) & 0xFFFFFFFF
    return a


def make_frame(ftype, dst, seq=0, payload=b"", src=HUB_ID):
    """One telemetry frame. `src` is the hub's id for frames we send; tests build Gecko frames
    by passing the recorder's serial."""
    hdr = HDR.pack(0x55, ftype, len(payload), src, dst,
                   (int(time.time()) - RAS_EPOCH) & 0xFFFFFFFF, seq & 0xFF)
    return hdr + payload + struct.pack("<I", xor32(hdr + payload))


class FrameParser:
    """Byte stream -> [(type, src, dst, seq, payload)]. Bytes between frames and frames with a
    bad checksum are skipped (counted in `bad`), so a noisy radio link resynchronises itself:
    a 0x55 with an unknown type or an impossible length is no frame start, and a frame start
    that is still incomplete is given up as soon as a complete, valid frame follows it (a stray
    0x55 can never hold back the real frames behind it)."""

    def __init__(self):
        self.buf = bytearray()
        self.bad = 0
        self._scan = 0      # where the search past an incomplete frame start continues

    def _start(self, i):
        """Payload length when buf[i] can start a frame, else None."""
        buf = self.buf
        if buf[i] != 0x55 or buf[i + 1] not in FRAME_TYPES:
            return None
        ln = buf[i + 2] | (buf[i + 3] << 8)
        return ln if ln <= MAX_PAYLOAD else None

    def _complete(self, i, ln):
        """The frame at i when it is complete and its checksum is right, else None."""
        buf = self.buf
        if i + 21 + ln > len(buf):
            return None
        body = bytes(buf[i:i + 17 + ln])
        if xor32(body) != struct.unpack_from("<I", buf, i + 17 + ln)[0]:
            return None
        return body

    def _next_valid(self, i):
        """Index of the next complete, valid frame after i (None if there is none yet)."""
        buf = self.buf
        j = buf.find(0x55, max(i + 1, self._scan))
        waiting = None      # first later frame start that is itself still incomplete
        while j >= 0 and len(buf) - j >= 21:
            ln = self._start(j)
            if ln is not None:
                if self._complete(j, ln) is not None:
                    self._scan = 0
                    return j
                if waiting is None and j + 21 + ln > len(buf):
                    waiting = j
            j = buf.find(0x55, j + 1)
        # next time continue where a frame may still complete (checked bytes stay checked)
        self._scan = waiting if waiting is not None else max(i + 1, len(buf) - 20)
        return None

    def feed(self, data):
        self.buf += data
        out = []
        i = 0
        buf = self.buf
        while len(buf) - i >= 21:
            ln = self._start(i)
            if ln is None:
                i += 1
                continue
            end = i + 21 + ln
            if end > len(buf):
                j = self._next_valid(i)
                if j is None:
                    break  # wait for the rest of the frame
                self.bad += 1  # a false frame start: go on with the valid frame behind it
                i = j
                continue
            body = self._complete(i, ln)
            if body is None:
                self.bad += 1
                i += 1
                continue
            _s, ftype, _l, src, dst, _t, seq = HDR.unpack_from(body)
            out.append((ftype, src, dst, seq, body[17:]))
            i = end
        del buf[:i]
        self._scan = max(0, self._scan - i)
        if len(buf) > 65536:
            self._scan = max(0, self._scan - (len(buf) - 32768))
            del buf[:-32768]
        return out


def serial_key(serial):
    """Rename-table key for a serial: hex, upper case, no 0x and no leading zeros
    (so "0x02000143", "02000143" and "2000143" all name the same recorder)."""
    if isinstance(serial, int):
        serial = f"{serial & 0xFFFFFFFF:08X}"
    return str(serial).upper().lstrip("0X")


def names_of(rename, serial, net, sta, loc=""):
    """(net, sta, loc) of a recorder's data after the naming table `rename`."""
    for k, m in (rename or {}).items():
        if serial and serial_key(k) == serial_key(serial):
            return m.get("net") or net, m.get("sta") or sta, m["loc"] if m.get("loc") is not None else loc
    return net, sta, loc


def name_holder(config, status, net, sta, serial="", skip=""):
    """Which other instrument of this PC already uses the station name net.sta, in words ("" =
    none): a source of `config` or a Gecko that calls (`status`: Engine.status(), {} without one).
    The recorder `serial` itself and the source with the id `skip` do not count."""
    me, name = serial_key(serial) if serial else None, f"{net}.{sta}"
    links = (status or {}).get("sources") or {}
    rename = config.get("gecko", "rename") or {}
    for s in config.sources():
        if s.get("id") == skip:
            continue
        used = {f"{x.get('net')}.{x.get('sta')}" for x in s.get("stations") or []}
        if s.get("kind") == "gecko":
            g, now = s.get("gecko") or {}, links.get(s.get("id")) or {}
            theirs = now.get("serial") or g.get("serial")
            if me and theirs and serial_key(theirs) == me:
                continue
            used = {now.get("station") or ".".join(names_of(rename, theirs, g.get("net"), g.get("sta"))[:2])}
        elif s.get("gcf"):
            used = {f"{s['gcf'].get('net')}.{s['gcf'].get('sta')}"}
        if name in used:
            return f"'{s.get('name') or s.get('host')}' ({s.get('host')}:{s.get('port')})"
    for x in ((status or {}).get("gecko") or {}).get("links") or []:
        if x.get("station") == name and x.get("serial") and serial_key(x["serial"]) != me:
            return f"Gecko {x['serial']}, which calls this PC"
    return ""


class GeckoReceiver:
    """Talks to Gecko recorders directly. One handle() task per TCP connection that comes in;
    those records go to the hub as source "gecko:<serial hex>". GeckoLink uses talk() for the
    connections it makes itself."""

    def __init__(self, hub, rename=None):
        self.hub = hub
        self.links = {}   # that called: "ip:port" -> {peer, serial, station, sitename, records, bytes, since}
        self.sessions = []    # the same of every connection, also of those a GeckoLink made
        self.rename = {}
        for k, v in (rename or {}).items():
            names = {f: str(v[f]).strip() for f in ("net", "sta", "loc") if v.get(f) is not None}
            if all(NAME_OK.match(x) for x in names.values()):
                self.rename[serial_key(k)] = names
            else:  # a record with such a name would be rejected and the data lost
                log.warning("Gecko rename entry %s ignored: names may only hold letters and digits", k)

    def _renamed(self, serial, rec):
        """Apply the naming table {serial: {"net", "sta", "loc"}} by patching the raw header
        (recordings and the SeedLink server forward raw bytes, so the bytes must carry the name)."""
        m = self.rename.get(serial_key(serial)) if serial else None
        if not m:
            return rec
        raw = bytearray(rec.raw)
        if m.get("sta"):
            raw[8:13] = m["sta"].encode("ascii")[:5].ljust(5)
        if "loc" in m:
            raw[13:15] = m["loc"].encode("ascii")[:2].ljust(2)
        if m.get("net"):
            raw[18:20] = m["net"].encode("ascii")[:2].ljust(2)
        res = mseed.parse_record(bytes(raw), 0, check=True)
        return res[0] if isinstance(res, tuple) else rec

    def note(self, st):
        """What the user should know about one connection ("" = nothing): its station name is also
        used by another recorder that is connected now."""
        others = sorted({x["serial"] for x in list(self.sessions) if x["station"] == st["station"]
                         and x["serial"] and x["serial"] != st["serial"]}) if st["station"] else []
        return f"same station name as Gecko {', '.join(others)}" if others else ""

    async def handle(self, reader, writer):
        """A Gecko that called."""
        peer = writer.get_extra_info("peername") or ("?", 0)
        sock = writer.get_extra_info("sockname") or ("?", 0)
        key = f"{peer[0]}:{peer[1]}"
        log.info("Gecko link connected from %s (port %d)", key, sock[1])
        st = self.links[key] = new_session(key)
        try:
            await self.talk(reader, writer, st, lambda rec: self.hub.add_record(rec, f"gecko:{st['serial']}"))
        except (ConnectionError, OSError):
            pass
        except Exception:
            log.exception("Gecko link %s error", key)
        finally:
            self.links.pop(key, None)

    async def talk(self, reader, writer, st, add, called=False, skip=()):
        """The conversation with one Gecko until the connection ends (it is closed then). st: see
        new_session(); add(record) takes the data; skip: {(loc, cha)} that are not wanted. called:
        this PC made the connection. Returns why it ended, in words ("" = closed by the other side)."""
        key = st["peer"]
        self.sessions.append(st)
        parser = FrameParser()
        serial = 0
        last_seq = None
        pending = 0
        last_ack = time.time()
        cmd_seq = 0
        started = False
        try:
            writer.write(make_frame(T_HUB_HELLO, 0))
            await writer.drain()
            while True:
                first = called and not serial
                left = FIRST_ANSWER - (time.time() - st["since"]) if first else SILENCE
                if left <= 0:                    # bytes came, but none of a Gecko
                    return NO_ANSWER
                try:
                    data = await asyncio.wait_for(reader.read(65536), timeout=left)
                except asyncio.TimeoutError:
                    if first:
                        return NO_ANSWER
                    log.warning("Gecko link %s silent for %d s, closing (it will %s again)", key, SILENCE,
                                "be called" if called else "call")
                    return f"nothing came for {SILENCE} s"
                if not data:
                    return ""
                st["bytes"] += len(data)
                for ftype, src, _dst, seq, payload in parser.feed(data):
                    if ftype not in FROM_GECKO:      # a hub's words: a receiving program like this one
                        if called and not serial:
                            return IS_A_HUB
                        continue
                    if src and not serial:
                        serial = src
                        st["serial"] = f"{serial:08X}"
                    if ftype == T_HELLO:
                        writer.write(make_frame(T_HELLO_REPLY, serial))
                        if not started:
                            for cmd in START_COMMANDS:
                                writer.write(make_frame(T_TEXT, serial, cmd_seq, cmd))
                                cmd_seq = (cmd_seq + 1) & 0xFF
                            started = True
                    elif ftype == T_MSEED:
                        last_seq = seq
                        pending += 1
                        self._record(serial, payload, st, key, add, skip)
                    elif ftype == T_TEXT:
                        self._text(serial, payload.decode("latin-1", "replace"), st)
                # acknowledge like the vendor hub: every read at the start, then every 3 packets / 1 s
                now = time.time()
                if last_seq is not None and pending and (
                        st["records"] < 50 or pending >= 3 or now - last_ack >= 1):
                    writer.write(make_frame(T_ACK, serial, last_seq))
                    pending = 0
                    last_ack = now
                await writer.drain()
        finally:
            self.sessions.remove(st)
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass
            log.info("Gecko link %s closed (%s): %d bytes, %d records, %d bad frames",
                     key, st["station"] or "no data", st["bytes"], st["records"], parser.bad)

    def _record(self, serial, payload, st, key, add, skip):
        res = mseed.parse_record(payload, 0, check=True)
        if not isinstance(res, tuple):
            log.debug("Gecko %s: frame 0x88 without a valid miniSEED record (%d bytes)", key, len(payload))
            return
        st["records"] += 1
        if (res[0].loc, res[0].cha) in skip:     # by the recorder's own names
            return
        rec = self._renamed(serial, res[0])
        station = rec.station
        if st["station"] != station:
            log.info("Gecko %s (serial %08X) sends data from %s", station, serial, key)
            st["station"] = station
            if self.note(st):
                log.warning("Gecko %08X has the %s: their data are mixed in one station, %s. Give one of them "
                            "another name (Settings > Gecko receiver)", serial, self.note(st), station)
            if st["sitename"]:
                self.hub.descriptions[station] = f"{st['sitename']} - Kelunji Gecko {serial:08X}"
            else:
                self.hub.descriptions.setdefault(station, f"Kelunji Gecko {serial:08X}")
        add(rec)

    def _text(self, serial, txt, st):
        if txt.startswith("station_name="):
            log.info("Gecko %08X identifies as %s", serial, txt.split("=", 1)[1])
        elif txt.startswith('"sitename"='):
            st["sitename"] = txt.split("=", 1)[1].strip().strip('"')
            if st["station"]:
                self.hub.descriptions[st["station"]] = f"{st['sitename']} - Kelunji Gecko {serial:08X}"
        else:
            log.debug("Gecko %08X: %s", serial, txt[:200])


def new_session(peer):
    """What is known about one connection (Engine.status() shows it to the user)."""
    return {"peer": peer, "serial": None, "station": None, "sitename": None, "records": 0, "bytes": 0,
            "since": time.time()}


class GeckoLink(Link):
    """A Gecko added with its IP address and port: this PC calls it (its USR-W610 is a TCP Server)
    and calls again whenever the line breaks. What the recorder could not send meanwhile it sends
    by itself afterwards. src["gecko"]: {serial, net, sta, loc, desc} as found when it was added
    (its own names; the naming table is applied to them) and skip [[loc, cha]]: the channels the
    user did not tick. Everything else it sends is used, also channels that come later."""

    kind = "gecko"

    def __init__(self, src, hub, state=None, receiver=None):
        super().__init__(src, hub, state)
        self.receiver = receiver or GeckoReceiver(hub)      # holds the names and talks to it
        g = src.get("gecko") or {}
        self.expected = serial_key(g.get("serial") or "")
        self.skip = {(str(loc), str(cha)) for loc, cha in g.get("skip") or []}
        self.session = new_session(self.address)
        self._other = None                                  # another recorder that was reported
        self._last_error = ""

    @property
    def label(self):
        return f"{self.src.get('name') or self.id} ({self.address})"

    def status(self):
        s = self.session
        st = super().status()
        st.update(serial=s["serial"], station=s["station"], sitename=s["sitename"], note=self.note(),
                  bytes=self.bytes + s["bytes"])
        return st

    def note(self):
        s = self.session
        if self.expected and s["serial"] and serial_key(s["serial"]) != self.expected:
            return f"another Gecko answers here: {s['serial']}"
        return self.receiver.note(s) if self.state != STOPPED else ""

    def _add(self, rec):
        serial = self.session["serial"]
        if self.expected and serial_key(serial) != self.expected and self._other != serial:
            self._other = serial
            log.warning("Gecko %s: the recorder %s answers there, not %s. Its data are used under its own name; if "
                        "it was exchanged, add it again", self.label, serial, self.src["gecko"]["serial"])
        self.feed(rec)

    async def run(self, stop):
        while not stop.is_set():
            before = self.packets
            try:
                why = await self._session(stop)
                if why is not None and not stop.is_set() and not self.kick.is_set():
                    self._error(why or "the connection was closed by the Gecko's side")
            except (OSError, TimeoutError) as e:
                self._error(self._reason(e))
            except Exception as e:
                log.exception("Gecko %s failed", self.label)
                self._error(f"{type(e).__name__}: {e}")
            if stop.is_set():
                break
            self.failures = 0 if self.packets > before else self.failures + 1
            if self.kick.is_set():          # the user asked for a new connection now
                self.kick.clear()
                continue
            if await self.pause(stop):
                break
        self.set_state(STOPPED)

    def _reason(self, e):
        if isinstance(e, (ConnectionRefusedError, TimeoutError)):
            return NOBODY.format(port=self.src["port"])
        return str(e) or type(e).__name__

    def _error(self, detail):
        self.set_state(ERROR, detail)
        if detail != self._last_error:
            log.warning("Gecko %s: %s", self.label, detail)
        self._last_error = detail

    async def _session(self, stop):
        """One connection. Returns why it ended (see talk()), None when stopped or kicked."""
        self.set_state(CONNECTING)
        pair = await self._until_stop(asyncio.open_connection(self.src["host"], int(self.src["port"])), stop,
                                      CONNECT_TIMEOUT)
        if pair is None:
            return None
        log.info("Gecko %s: connected", self.label)
        self.kick.clear()
        self.bytes += self.session["bytes"]
        self.session = new_session(self.address)
        self.since = self.session["since"]
        self.set_state(CONNECTED, "waiting for the Gecko's data")
        talk = asyncio.ensure_future(self.receiver.talk(*pair, self.session, self._add, called=True, skip=self.skip))
        stop_t, kick_t = asyncio.ensure_future(stop.wait()), asyncio.ensure_future(self.kick.wait())
        try:
            await asyncio.wait({talk, stop_t, kick_t}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (talk, stop_t, kick_t):
                t.cancel()
            ended = await asyncio.gather(talk, return_exceptions=True)
        if isinstance(ended[0], asyncio.CancelledError):
            return None
        if isinstance(ended[0], Exception):
            raise ended[0]
        self._last_error = "" if self.session["records"] else self._last_error
        return ended[0]
