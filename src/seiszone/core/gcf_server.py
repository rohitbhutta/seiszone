"""SeisZone's own GCF data server: another computer on the network gets every channel SeisZone
receives, over UDP - another SeismoVerse (its Receive side, core/gcf_receiver.py), or any program
that pulls from a Guralp digitiser or from the earlier viewer's own server (config["gcf_server"],
default port 1567, off until the user switches it on - the earlier viewer on the same PC uses
that port too, and only one program can own it).

2.6.0: the server answers "SVFIND" (core/peer_find.py: who is here?) and asks every computer
added by hand the same every CHECK_EVERY s, so the Clients list says what is at that address:
another SeismoVerse that receives, one whose Receive is off, or nothing that answers (a wrong
address such as the router: the user's case on 2026-12-06). A block whose samples or their
differences do not fit 32 bits (a broken channel) is not sent - noted once per channel - so one
channel can never stop the others or the status blocks (it did in 2.5.0: an error every second).

The receiver of this PC can share the socket (attach): the server answers the requests
(GCFPING, GCFSEND, GCFSTOP) and hands every other datagram - data that other computers send to
this PC, and their answers - to self.receiver. Data arriving while nothing receives is noted
once per computer (Control), so the user sees why it is not used.

Protocol (the server side of core/gcf_link.py; core/gcf.py describes the blocks and datagrams;
text replies end in a zero byte, as the earlier viewer's own server sends them):

    client -> server  GCFPING        server -> client  GCFACKN
    client -> server  GCFSEND:B      server -> client  GCFACKN; the client is added (or refreshed);
                                     from now on it gets every data block, one per datagram, plus a
                                     status block per station at once and every STATUS_EVERY s
    client -> server  GCFSEND:L      server -> client  GCFNOSV (little-endian is not sent)
    client -> server  GCFSTOP        server -> client  GCFACKN; the client is removed
    server -> every client  GCFNOSV  when the server stops

Every datagram is numbered (gcf.scream_packet, one counter for all streams, kept in the State so
it goes on after a restart): version 45 like the instruments (default) or version 40
(config["gcf_server"]["protocol"]), so the earlier viewer sees lost datagrams. The last TX_LINES
datagrams are listed for the Data server window (Block Tx). A broadcast address (255.255.255.255,
192.168.0.255) can be a client added by hand.

A client that sends nothing for CLIENT_TIMEOUT s is removed (pull clients refresh their
GCFSEND:B every 20 s; the earlier viewer every 2 minutes).

Clients added by hand (set_fixed, from config["gcf_server"]["clients"], the Add button of the Data
server window): the server sends them every block without being asked first, they are never
removed for being idle, and only the user removes them. A GCFSEND:B from such a computer only
refreshes it; its GCFSTOP is answered and noted, but it keeps its data until the user removes it. Channels above config["gcf_server"]["max_rate"] sps are not sent (the
"sps transmitted block limit" of the earlier viewer's server; 0 = status blocks only).

The data comes from the DataHub as miniSEED records and is cut again into GCF blocks per channel:
a block starts on a whole second (on a multiple of 1/den s for the rates above 250 sps), holds at
most BLOCK_SECONDS of data (250 samples) and the smallest differences that fit (8, 16 or 32
bit). Records that continue a channel are joined; records that do not (the first one, after a
gap, or a SeedLink backfill arriving between live records) start a piece of their own, so live
and backfilled data never mix (MAX_PIECES pieces per channel; a piece not continued for
PIECE_IDLE s is sent as it is). A piece starts at its first sample on the block-start grid: up
to one second at the very start of a piece is not sent, and times are rounded to the nearest
sample (at most half a sample). Rates GCF has no code for (below 1 sps other than 0.1 / 0.125 /
0.2 / 0.25 / 0.5) are not sent.

Source name in every datagram: "<system id>-<stream id>/<SEED name>/SeismoVerse"
(KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse), so a SeismoVerse that receives it keeps the exact
channel name (core/gcf_receiver.seed_name).

GCF names: a channel received over GCF keeps its digitiser's system id and stream id. Any other
channel gets the station code as system id and band + instrument + location + component + tap
as stream id (KA.KAND.0J.HNZ -> system KAND, stream HN0JZ0). The ids are kept in the State
("gcf_server_ids"), so they stay the same across restarts; the tap (last character) is raised
when two channels of a station would get the same stream id. The status block of a station
says "SeisZone <version> <NET.STA> <site> seedlink=<port>" and lists its channels, so a
SeisZone that pulls from here can connect to the SeedLink server instead (exact names, and
missed data fetched again after an outage).

Threading: everything runs in the engine's asyncio loop (hub listeners too).
"""

import asyncio
import collections
import ipaddress
import logging
import math
import re
import struct
import time

import numpy as np

from .. import VERSION
from . import gcf, netinfo, peer_find
from .hub import OTHER_RATE_QUIET

log = logging.getLogger("seiszone")

CLIENT_TIMEOUT = 180.0       # s without a request before a client is removed
MAX_CLIENTS = 32
STATUS_EVERY = 300.0         # s between the status blocks of a station
BLOCK_SECONDS = 2            # longest block (at most 250 samples)
MAX_PIECES = 4               # pieces of one channel open at once (live + backfill)
PIECE_IDLE = 30.0            # s: a piece not continued for this long is sent as it is
CONTROL_LINES = 200          # control log lines kept for the user interface
CHECK_EVERY = 15.0           # s between the "who is there?" questions to a computer added by hand
NO_ANSWER_AFTER = 35.0       # s without an answer before it says "no SeismoVerse answers"
TX_LINES = 200               # datagrams listed in Block Tx
DEFAULT_PORT = 1567          # the usual GCF UDP port (also of a client added by hand)
DEFAULT_PROTOCOL = 45        # datagram version (gcf.scream_packet): 45 like the instruments, or 40
HOST_NAME = "SeismoVerse"    # last part of the source name in every datagram
NUMBER_KEY = "gcf_server_number"   # State: the next datagram number


def parse_client(text, port_text="", default_port=DEFAULT_PORT):
    """(ip, port) of a computer typed in the Data server window: an IPv4 address, optionally
    with ":port", and/or a port box (empty: 1567). ValueError with a message for the user."""
    text = str(text or "").strip()
    port_text = str(port_text or "").strip()
    host, sep, typed = text.partition(":")
    host = host.strip()
    if not host:
        raise ValueError("Type the other computer's IP address, for example 192.168.1.20.")
    try:
        ip = str(ipaddress.IPv4Address(host))
    except ValueError:
        raise ValueError(f"{host} is not an IP address: type it like 192.168.1.20.") from None
    if sep and port_text and typed.strip() != port_text:
        raise ValueError(f"The address says port {typed.strip()} and the Port box says {port_text}: keep only one.")
    p = (typed.strip() if sep else "") or port_text or str(default_port)
    try:
        port = int(p)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("The port must be a number from 1 to 65535.")
    return ip, port


def client_list(items):
    """[(ip, port)] from config["gcf_server"]["clients"] (["ip:port", ...]); bad entries are
    skipped (and logged)."""
    out = []
    for item in items or []:
        try:
            addr = parse_client(item)
        except ValueError as e:
            log.warning("GCF server: client %r in the settings is skipped: %s", item, e)
            continue
        if addr not in out:
            out.append(addr)
    return out
STATE_KEY = "gcf_server_ids"
B36 = re.compile(r"[^0-9A-Z]")
TAPS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _clean(text):
    return B36.sub("", str(text).upper())


def _utc(t):
    return time.strftime("%d-%m-%Y %H:%M:%S", time.gmtime(t))


def _block_samples(rate, den):
    """Samples per full block: whole steps of the block-start grid, at most 250 samples and
    BLOCK_SECONDS."""
    g = int(round(rate / den))
    k = max(1, min(250 // g, BLOCK_SECONDS * den)) if g <= 250 else 1
    return g * k, g


class _Piece:
    __slots__ = ("t", "buf", "next", "used")

    def __init__(self, t, buf, nxt, now):
        self.t = t           # time of buf[0] (on the block-start grid)
        self.buf = buf       # int32 samples not sent yet
        self.next = nxt      # true end time of the last record joined (continuity check)
        self.used = now


NAME_MAX = 47             # longest source name that fits both datagram versions (v40: 48 bytes)


def source_name(sid, ids):
    """Source name in a datagram's trailer, laid out like the instruments' "A46D-ACC/Ainstrument/
    FMUS-A46D" (source / place / host): <system id>-<stream id>/<SEED name>/SeismoVerse. The SEED
    name lets another SeismoVerse keep the channel's own name; a name too long for the trailer
    has NET.STA only (the receiver then takes the names from the status blocks)."""
    system, stream = ids
    name = f"{system}-{stream}/{sid}/{HOST_NAME}"
    if len(name) > NAME_MAX:
        name = f"{system}-{stream}/{'.'.join(sid.split('.')[:2])}/{HOST_NAME}"[:NAME_MAX]
    return name


class _Channel:
    __slots__ = ("sid", "rate", "code", "den", "n", "grid", "pieces", "ids", "name", "newest", "used")

    def __init__(self, sid, rate, ids):
        self.sid, self.rate, self.ids = sid, rate, ids
        self.code, self.den = gcf.rate_code(rate)
        self.n, self.grid = _block_samples(rate, self.den)
        self.pieces = []
        self.name = source_name(sid, ids)
        self.newest = self.used = 0.0          # end of the newest data; time.time() of the last


class GcfServer(asyncio.DatagramProtocol):
    """The UDP endpoint and the GCF encoder. open() / close() run in the engine loop."""

    def __init__(self, hub, state=None, max_rate=1000.0, seedlink_port=None, gcf_names=None,
                 protocol=DEFAULT_PROTOCOL):
        self.hub = hub
        self.state = state
        self.max_rate = 1e9 if max_rate is None else max(0.0, float(max_rate))   # 0: status blocks only
        self.seedlink_port = seedlink_port          # told to SeismoVerse clients in the status blocks
        self.gcf_names = dict(gcf_names or {})      # sid -> (system id, stream id) of GCF sources
        self.protocol = protocol if protocol in gcf.SCREAM_VERSIONS else DEFAULT_PROTOCOL
        self.transport = None
        self.receiver = None         # GcfReceiver sharing this socket (gets the datagrams that are not requests)
        self.about = None            # fn(ip) -> dict: what this PC answers to "SVFIND" (engine)
        self.on_bye = None           # fn(addr, info): another PC ends a link (engine)
        self.find_port = peer_find.FIND_PORT     # where other SeismoVerse PCs answer "who is there?"
        self._invited = {}           # (ip, port) -> time this server last asked it to switch Receive on
        self.answers = {}            # (ip, port) of a computer added by hand -> (time, its SVHERE dict)
        self._last_check = 0.0
        self._bad = {}               # sid -> blocks not sent (values too large for GCF)
        self._last_error_log = 0.0
        self._unheard = set()        # computers whose data arrived while nothing received them (noted once)
        self._checks_started = time.time()
        self.clients = {}            # (ip, port) -> {"params", "since", "last", "blocks", "fixed"}
        self.control = []            # [text] like the earlier viewer's Control box
        self.tx = collections.deque(maxlen=TX_LINES)   # [text] like the earlier viewer's Block Tx box
        self.blocks_sent = 0
        try:
            self.number = int((state.get(NUMBER_KEY) if state is not None else None) or 0)
        except (TypeError, ValueError):
            self.number = 0          # the next datagram number (goes on after a restart)
        self._channels = {}          # sid -> _Channel (None: not sent, with the reason in _skipped)
        self._skipped = {}           # sid -> why it is not sent
        self._stations = {}          # NET.STA -> one of its channel ids (status blocks, also of skipped ones)
        self._status_sent = {}       # NET.STA -> wall time of its last status block
        self._ids = dict((state.get(STATE_KEY) if state is not None else None) or {})
        self._ids_dirty = False
        self._house = None

    # ------------------------------------------------------------------ life cycle
    async def open(self, bind, port):
        loop = asyncio.get_running_loop()
        # broadcast allowed: a computer added by hand may be 255.255.255.255 or 192.168.0.255
        sock = netinfo.udp_socket(bind, port, broadcast=True)    # never deaf after a closed port
        self.transport, _p = await loop.create_datagram_endpoint(lambda: self, sock=sock)
        self.hub.add_listener(self.on_record)
        self._house = asyncio.ensure_future(self._housekeeping())
        return self.transport.get_extra_info("sockname")[1]

    def close(self, farewell=True):
        """Stop. farewell: tell every client "the server shuts down" (GCFNOSV), as the earlier
        viewer's server does; not when the engine opens a new server on the same port at once."""
        self.hub.remove_listener(self.on_record)
        if self._house is not None:
            self._house.cancel()
            self._house = None
        for addr in list(self.clients) if farewell else []:
            self._send(gcf.NOSV, addr)
        self._save_ids()
        if self.transport is not None:
            self.transport.close()
            self.transport = None
        self.clients.clear()
        self._channels.clear()

    # ------------------------------------------------------------------ protocol
    def datagram_received(self, data, addr):
        # a request is a short text; anything longer is data (a block may start with "GCF" too)
        cmd = bytes(data[:64]).strip(b" \t\r\n\0").upper() if len(data) <= 64 else b""
        now = time.time()
        if peer_find.is_find(data):                  # who is here? (Find SeismoVerse PCs / a check)
            self._send(peer_find.here_packet(self._about(addr[0])), addr)
            return
        info = peer_find.parse_here(data)
        if info is not None:                         # the answer of a computer this server checks
            self._answered(addr, info, now)
            if self.receiver is not None:            # or of one the receiver asks for data
                self.receiver.here(addr, info, now)
            return
        bye = peer_find.parse_bye(data)
        if bye is not None:                          # another PC ends a link (engine.on_bye)
            if self.on_bye is not None:
                self.on_bye(addr, bye)
            return
        if not cmd.startswith((b"GCFPING", b"GCFSEND", b"GCFSTOP")):
            if self.receiver is not None:
                self.receiver.datagram_received(data, addr)      # data of another computer, or its answer
            elif not cmd.startswith(b"GCF") and addr[0] not in self._unheard:
                self._unheard.add(addr[0])
                self._note(f"{addr[0]}:{addr[1]} sends data to this PC, but this PC does not receive "
                           "(Data server > Receive: tick \"Receive data from other computers\")")
                log.info("GCF server: data from %s:%d arrive, but receiving is off", addr[0], addr[1])
            return
        if cmd.startswith(b"GCFPING"):
            self._send(gcf.ACKN, addr)
            if addr in self.clients:
                self.clients[addr]["last"] = now
        elif cmd.startswith(b"GCFSEND"):
            params = cmd.partition(b":")[2].strip(b" \0").decode("latin-1", "replace") or "B"
            if params.startswith("L"):
                self._send(gcf.NOSV, addr)
                self._note(f"Refused client {addr[0]}:{addr[1]}: it asked for little-endian data "
                           "(GCFSEND:L); only GCFSEND:B is served")
                return
            c = self.clients.get(addr)
            if c is not None:
                c["last"], c["params"] = now, params
                self._send(gcf.ACKN, addr)
                return
            if len(self.clients) >= MAX_CLIENTS:
                self._send(gcf.NOSV, addr)
                self._note(f"Refused client {addr[0]}:{addr[1]} ({MAX_CLIENTS} clients already)")
                return
            self.clients[addr] = {"params": params, "since": now, "last": now, "blocks": 0}
            self._note(f"Added client {addr[0]}:{addr[1]}")
            log.info("GCF server: client %s:%d added (%d now)", addr[0], addr[1], len(self.clients))
            self._status_sent.clear()          # the new client gets every station's status at once
            self._send(gcf.ACKN, addr)         # acknowledged once it is listed
        elif cmd.startswith(b"GCFSTOP"):
            self._send(gcf.ACKN, addr)
            c = self.clients.get(addr)
            if c is not None and c.get("fixed"):
                c["last"] = now
                self._note(f"Client {addr[0]}:{addr[1]} asked to stop; it was added by hand and keeps "
                           "getting data until it is removed here")
                return
            if self.clients.pop(addr, None) is not None:
                self._note(f"Removed client {addr[0]}:{addr[1]} (GCFSTOP)")
                log.info("GCF server: client %s:%d stopped (%d left)", addr[0], addr[1], len(self.clients))
                if not self.clients:
                    self._channels.clear()

    def error_received(self, exc):
        # Windows reports an ICMP "port unreachable" (a client that went away) on the next receive
        log.debug("GCF server: %s", exc)

    def _about(self, ip=None):
        try:
            info = peer_find.ask_about(self.about, ip)
        except Exception:  # noqa: BLE001 - an answer must never break the server
            info = {}
        info.setdefault("version", VERSION)
        info.setdefault("send", True)
        info.setdefault("receive", self.receiver is not None)
        return info

    def _answered(self, addr, info, now):
        """An answer to the "who is there?" question this server asks the computers added by hand.
        A SeismoVerse whose Receive is off is asked to switch it on (its user answers there)."""
        key = addr if addr in self.clients else next((a for a in self.clients if a[0] == addr[0]
                                                      and self.clients[a].get("fixed")), None)
        if key is None:
            return
        before = self.answers.get(key)
        if not info.get("receive") and now - self._invited.get(key, 0.0) >= peer_find.INVITE_EVERY:
            self._invited[key] = now
            self._send(peer_find.invite_packet("receive", self._about(), key[1]), (key[0], self.find_port))
            self._note(f"Asked SeismoVerse on {info.get('name') or key[0]} to switch its Receive on (port {key[1]}): "
                       "its user answers there")
            log.info("GCF server: asked %s to switch its Receive on", key[0])
        self.answers[key] = (now, info)
        was = before[1].get("receive") if before else None
        if was != bool(info.get("receive")) or before is None or now - before[0] > NO_ANSWER_AFTER:
            name = info.get("name") or "another PC"
            if info.get("receive"):
                self._note(f"{key[0]}:{key[1]} is SeismoVerse on {name}: it receives the data")
            else:
                self._note(f"{key[0]}:{key[1]} is SeismoVerse on {name}, but its Receive is off: tick \"Receive "
                           "data from other computers\" there (Data server > Receive)")

    def check_state(self, addr, now=None):
        """What answered at a computer added by hand: {"state": "receiving" | "receive off" |
        "no answer" | "checking", "name", "version"}."""
        now = time.time() if now is None else now
        c = self.clients.get(addr) or {}
        got = self.answers.get(addr)
        if got and now - got[0] <= NO_ANSWER_AFTER:
            info = got[1]
            return {"state": "receiving" if info.get("receive") else "receive off",
                    "name": str(info.get("name") or ""), "version": str(info.get("version") or "")}
        since = max(c.get("since", now), self._checks_started)
        return {"state": "no answer" if now - since > NO_ANSWER_AFTER else "checking", "name": "", "version": ""}

    def _check(self, now):
        """Ask every computer added by hand who is there (not the broadcast addresses)."""
        self._last_check = now
        for addr, c in list(self.clients.items()):
            if c.get("fixed") and not addr[0].endswith(".255"):
                # to the find port only: a receiver of another program never gets this question
                self._send(peer_find.FIND, (addr[0], self.find_port))
            st = self.check_state(addr, now)["state"] if c.get("fixed") else None
            if st == "no answer" and c.get("check") != st:
                self._note(f"{addr[0]}:{addr[1]}: no SeismoVerse answers at this address. Is it the right computer "
                           "(not the router), is SeismoVerse running there with Receive on? (Another program "
                           "that receives GCF does not answer this question.)")
                log.warning("GCF server: no SeismoVerse answers at %s:%d", addr[0], addr[1])
            if c.get("fixed"):
                c["check"] = st

    def say_bye(self, addr):
        """Tell a computer this server no longer sends to it (SVBYE, to its GCF port and its find
        port, twice: UDP may lose one): a SeismoVerse there drops this PC and its channels."""
        if addr[0].endswith(".255") or addr[0] == "255.255.255.255":
            return
        pkt = peer_find.bye_packet("sender", "gcf", self._about(), addr[1])
        for _ in range(2):
            self._send(pkt, addr)
            self._send(pkt, (addr[0], self.find_port))

    def _send(self, data, addr):
        if self.transport is not None:
            try:
                self.transport.sendto(data, addr)
            except OSError as e:
                log.debug("GCF server: sending to %s failed: %s", addr, e)

    def _note(self, text):
        self.control.append(f"{time.strftime('%d-%m-%Y %H:%M:%S')}  {text}")
        del self.control[:-CONTROL_LINES]

    def pull_clients(self):
        """{addr: entry} of the clients that asked by themselves (not those added by hand)."""
        return {a: dict(c) for a, c in self.clients.items() if not c.get("fixed")}

    def adopt(self, clients):
        """Take over the pull clients of the server this one replaces (same port)."""
        for addr, c in (clients or {}).items():
            if addr not in self.clients and len(self.clients) < MAX_CLIENTS:
                self.clients[addr] = dict(c, blocks=0)
        if clients:
            self._status_sent.clear()

    def peers(self):
        now = time.time()
        # timeout: seconds left before a pull client is dropped; None for one added by hand (the
        # earlier viewer's Time-out column: a count-down for pull clients, "None" for push clients)
        return [{"address": f"{a[0]}:{a[1]}", "params": c["params"], "since": c["since"],
                 "idle": now - c["last"], "blocks": c["blocks"], "fixed": bool(c.get("fixed")),
                 "timeout": None if c.get("fixed") else max(0.0, CLIENT_TIMEOUT - (now - c["last"])),
                 "check": self.check_state(a, now) if c.get("fixed") else None}
                for a, c in list(self.clients.items())]

    def set_fixed(self, addrs):
        """The clients added by hand: [(ip, port)]. New ones get every block from now on (and
        every station's status at once); hand-added ones no longer listed are removed. A client
        that asked by itself and is now listed becomes hand-added (it is kept)."""
        want = []
        for ip, port in addrs or []:
            addr = (str(ip), int(port))
            if addr not in want:
                want.append(addr)
        now = time.time()
        for addr, c in list(self.clients.items()):
            if c.get("fixed") and addr not in want:
                del self.clients[addr]
                self.answers.pop(addr, None)
                self.say_bye(addr)
                self._note(f"Removed client {addr[0]}:{addr[1]} (removed by hand): it is told so and drops "
                           "this PC's channels")
                log.info("GCF server: client %s:%d removed by hand", addr[0], addr[1])
        added = False
        for addr in want:
            c = self.clients.get(addr)
            if c is not None:
                c["fixed"] = True
                continue
            if len(self.clients) >= MAX_CLIENTS:
                self._note(f"Not sending to {addr[0]}:{addr[1]} ({MAX_CLIENTS} clients already)")
                continue
            self.clients[addr] = {"params": "B", "since": now, "last": now, "blocks": 0, "fixed": True}
            self._note(f"Added client {addr[0]}:{addr[1]} by hand: it gets all data from now on")
            log.info("GCF server: client %s:%d added by hand (%d now)", addr[0], addr[1], len(self.clients))
            added = True
        if added:
            self._status_sent.clear()          # the new client gets every station's status at once
            if self.transport is not None:
                self._check(now)               # and is asked at once who is there
        if not self.clients:
            self._channels.clear()

    # ------------------------------------------------------------------ data
    def on_record(self, rec, source_id=""):
        """Hub listener: cut the record into GCF blocks and send them to every client."""
        if not self.clients or self.transport is None:
            return
        self._stations.setdefault(".".join(rec.sid.split(".")[:2]), rec.sid)   # its status blocks
        ch = self._channel(rec)
        if ch is None:
            return
        try:
            y = np.asarray(rec.samples)
        except Exception:  # noqa: BLE001 - the hub decoded it already; never break the engine
            return
        if y.dtype.kind == "f":
            y = np.round(y)
        y = y.astype(np.int64)
        now = ch.used = time.time()
        ch.newest = max(ch.newest, rec.end)
        tol = 0.5 / ch.rate
        piece = None
        for p in ch.pieces:
            if abs(rec.start - p.next) <= tol:
                piece = p
                break
        if piece is None:
            if len(ch.pieces) >= MAX_PIECES:
                oldest = min(ch.pieces, key=lambda q: q.used)
                self._flush(ch, oldest)
                ch.pieces.remove(oldest)
            # the first sample on the block-start grid (rounded to the nearest sample)
            step = 1.0 / ch.den
            first = math.ceil((rec.start - tol) / step - 1e-9) * step
            k = max(0, int(round((first - rec.start) * ch.rate)))
            if k >= len(y):
                return
            piece = _Piece(first, y[k:], rec.end, now)
            ch.pieces.append(piece)
        else:
            piece.buf = np.concatenate([piece.buf, y])
            piece.next = rec.end
            piece.used = now
        self._emit(ch, piece)

    def _emit(self, ch, piece, everything=False):
        while len(piece.buf) >= ch.n or (everything and len(piece.buf)):
            n = min(ch.n, len(piece.buf))
            try:
                block = gcf.encode_block(ch.ids[0], ch.ids[1], piece.t, ch.rate, piece.buf[:n])
            except (struct.error, ValueError, OverflowError) as e:
                block = None                   # samples or their steps beyond 32 bits: not GCF
                self._not_fit(ch.sid, e)
            if block is not None:
                self._broadcast(block, ch.name,
                                f"{ch.ids[0]:>6} {ch.ids[1]:>6}  {_utc(piece.t)}  {ch.rate:g} sps  {n} samples")
            piece.buf = piece.buf[n:]
            piece.t += n / ch.rate

    def _not_fit(self, sid, err):
        k = self._bad.get(sid, 0)
        self._bad[sid] = k + 1
        if k == 0:
            self._note(f"{sid}: a block was not sent - its values are too large for GCF (32 bits). Such blocks "
                       "of this channel are left out; the other channels are not affected")
            log.warning("GCF server: %s has values too large for a GCF block (%s) - such blocks are not sent",
                        sid, err)

    def _flush(self, ch, piece):
        self._emit(ch, piece, everything=True)

    def _broadcast(self, block, name, what):
        """Send one block to every client, numbered in the Scream trailer (one datagram number for
        all clients), and list it in Block Tx."""
        number = self.number
        packet = gcf.scream_packet(block, number, name, self.protocol)
        self.number = (number + 1) % gcf.NUMBER_SPAN[self.protocol]
        for addr, c in list(self.clients.items()):
            self._send(packet, addr)
            c["blocks"] += 1
        self.blocks_sent += 1
        self.tx.append(f"{time.strftime('%H:%M:%S')}  #{number:<8d} {what}  {len(packet)} bytes  "
                       f"-> {len(self.clients)} client{'s' if len(self.clients) != 1 else ''}")

    def _channel(self, rec):
        sid = rec.sid
        ch = self._channels.get(sid)
        if ch is not None and abs(ch.rate - rec.rate) < 1e-9:
            return ch
        if ch is not None and rec.end <= ch.newest and time.time() - ch.used < OTHER_RATE_QUIET:
            return None         # from before a change of the sample rate, fetched later (as DataHub.add_record)
        if sid in self._skipped and ch is None:
            return None
        if self.max_rate <= 0:
            self._skip(sid, "only status blocks are sent (Channels up to 0)")
            return None
        if rec.rate > self.max_rate:
            self._skip(sid, f"{rec.rate:g} sps is above the limit of {self.max_rate:g} sps")
            return None
        if gcf.rate_code(rec.rate) is None:
            self._skip(sid, f"GCF has no code for {rec.rate:g} sps")
            return None
        ch = self._channels[sid] = _Channel(sid, rec.rate, self.ids_for(sid))
        return ch

    def _skip(self, sid, why):
        self._skipped[sid] = why
        self._channels.pop(sid, None)
        self._note(f"{sid} not sent: {why}")
        log.info("GCF server: %s not sent: %s", sid, why)

    # ------------------------------------------------------------------ names
    def ids_for(self, sid):
        """(system id, stream id) of a channel: kept in the State so it never changes."""
        got = self._ids.get(sid)
        if got:
            return tuple(got)
        if sid in self.gcf_names:
            ids = tuple(self.gcf_names[sid])
        else:
            net, sta, loc, cha = (sid.split(".") + ["", "", "", ""])[:4]
            system = (_clean(sta).lstrip("0") or _clean(net).lstrip("0") or "SZ")[:6]
            if int(system, 36) >= 0x80000000:      # does not fit the 6-character form
                system = system[:5]
            cha = _clean(cha).ljust(3, "X")
            loc = _clean(loc).rjust(2, "X")[-2:]
            base = cha[:2] + loc + cha[2]          # HN 0J Z: never starts with a digit 0
            if base[0] == "0":
                base = "X" + base[1:]
            used = {tuple(v) for k, v in self._ids.items() if k != sid}
            ids = None
            for tap in TAPS:
                if (system, base + tap) not in used:
                    ids = (system, base + tap)
                    break
            if ids is None:
                ids = (system, base + "Z")
        self._ids[sid] = list(ids)
        self._ids_dirty = True
        return ids

    def _save_ids(self):
        if self.state is None:
            return
        if self._ids_dirty:
            self.state.set(STATE_KEY, dict(self._ids))
            self._ids_dirty = False
        if self.state.get(NUMBER_KEY) != self.number:      # numbers go on after a restart
            self.state.set(NUMBER_KEY, self.number)

    def status_text(self, station):
        """Status block text of one station: who sends, its SeedLink port and its channels."""
        site = self.hub.descriptions.get(station, "")
        chans = sorted((sid, ch.ids) for sid, ch in self._channels.items()
                       if ch is not None and sid.startswith(station + "."))
        text = f"SeismoVerse {VERSION} {station}" + (f" {site}" if site else "")
        if self.seedlink_port:
            text += f" seedlink={self.seedlink_port}"
        for sid, ids in chans:
            text += f"\r\n{ids[0]} {ids[1]} = {sid}"
        return text

    # ------------------------------------------------------------------ housekeeping
    def _log_error(self, text):
        """log.exception at most once a minute (2.5.0 wrote one every second and filled the log)."""
        now = time.time()
        if now - self._last_error_log >= 60.0:
            self._last_error_log = now
            log.exception(text)

    async def _housekeeping(self):
        while True:
            await asyncio.sleep(1.0)
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                self._log_error("GCF server housekeeping failed")

    def tick(self, now=None):
        now = time.time() if now is None else now
        for addr, c in list(self.clients.items()):
            if not c.get("fixed") and now - c["last"] > CLIENT_TIMEOUT:
                del self.clients[addr]
                self._note(f"Removed client {addr[0]}:{addr[1]} (no request for {CLIENT_TIMEOUT:.0f} s)")
                log.info("GCF server: client %s:%d timed out", addr[0], addr[1])
        if not self.clients:
            self._channels.clear()
            self._stations.clear()
            self._save_ids()
            return
        if now - self._last_check >= CHECK_EVERY:
            self._check(now)
        for ch in list(self._channels.values()):
            for p in list(ch.pieces):
                if now - p.used > PIECE_IDLE:
                    if p in ch.pieces:
                        ch.pieces.remove(p)        # first: a failure below never repeats every second
                    try:
                        self._flush(ch, p)
                    except Exception:  # noqa: BLE001 - one channel never stops the others
                        self._log_error(f"GCF server: {ch.sid} could not be sent")
        for station, sid in sorted(self._stations.items()):     # also stations whose channels are not sent
            if now - self._status_sent.get(station, 0.0) >= STATUS_EVERY:
                self._status_sent[station] = now
                system = self.ids_for(sid)[0]
                stream = system[:4] + "00"
                self._broadcast(gcf.encode_status(system, stream, now, self.status_text(station)),
                                source_name(sid, (system, stream)), f"{system:>6} {stream:>6}  status")
        self._save_ids()
