"""GcfReceiver: the data that other computers send to this PC over UDP - the receiving half of
the Data server, so two SeismoVerse PCs share their channels the way the earlier viewer's
Network Control does (its "My Server" page on one PC, its "My Client" page on the other).

config["gcf_client"]: {"enabled": False, "bind": "0.0.0.0", "port": 1567, "servers": ["ip:port"]}

The data come into one UDP port (default 1567) in two ways:

  * sent without asking (push): this PC is in the other PC's Data server > Send > "Send to a
    computer" list, so its GCF server sends every block here. Nothing else to set up here than
    "Receive data from other computers".
  * asked for (pull): this PC asks the computers in "servers": GCFPING + GCFSEND:B at once and
    GCFSEND:B again every REFRESH s from this port (a GCF server drops a computer that has not
    asked for 3 minutes), GCFSTOP twice (UDP may lose one) when one is removed or receiving
    stops.

When this PC's own GCF server (Send) uses the same port, both share its socket, as on the
earlier viewer: the server answers the requests of other computers (GCFPING, GCFSEND, GCFSTOP)
and hands everything else - their data and their answers GCFACKN / GCFNOSV - to the receiver
(attach). Otherwise the receiver has the port to itself (open); a computer that asks it for
data then gets GCFNOSV (this PC does not send).

Names: a SeismoVerse server puts each channel's own SEED name into the source name of every
datagram ("KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse", core/gcf_server.source_name), so KA.KAND.0J.HNZ
on the first PC is KA.KAND.0J.HNZ here too. Its status blocks ("SeismoVerse <version> <NET.STA>
<site>" and "<system> <stream> = <SEED name>" lines) give the site names, and the names when a
datagram has none. Data of any other GCF sender (a digitiser, another program's server) are
named from the GCF stream ids (network XX, station = system id).

Every data block becomes 512-byte Steim2 miniSEED records for the DataHub (source id
"net:<ip>"), so the channels are shown, recorded and served again like any other. A block seen
before (the same channel and start: pushed and asked for, or repeated) is used once. A channel
this PC already receives from one of its own sources (an instrument, a Gecko) is not taken from
the network: it would be there twice, and two PCs that send to each other would otherwise send
every channel back and forth.

Ending a link (2.7.0): when the sending PC's user removes this PC from its list, it sends
"SVBYE" (core/peer_find.py) and drop_sender() takes that computer and its channels out of the
lists here. When this PC's user removes a sending computer (Sources > Remove, engine.remove_peer),
its address goes into config["gcf_client"]["blocked"]: what it still sends is not used, and it
is told to stop (it takes this PC out of its list). Its user's next "Send to this PC" asks this
PC's user again; Yes unblocks it.

Threading: everything runs in the engine's asyncio loop.
"""

import asyncio
import collections
import logging
import re
import time

from . import gcf, mseed, netinfo, peer_find
from .gcf_server import HOST_NAME
from .probe import seiszone_status

log = logging.getLogger("seiszone")

REFRESH = 20.0          # s between the requests (GCFSEND:B) to a computer asked for data
ANSWER_WAIT = 10.0      # s without an answer before it shows "no answer"
SILENT = 60.0           # s without data before a computer no longer counts as sending
OWN_LIVE = 120.0        # s: a channel of this PC's own sources counts as live this long
SEEN_MAX = 50000        # (channel, start) of the blocks used, to drop repeats
CONTROL_LINES = 200
RECLEN = 512
SOURCE_PREFIX = "net:"  # hub source id of the data from one computer: "net:192.168.0.199"
HOSTS = {HOST_NAME, "SeisZone"}
SID_RE = re.compile(r"^[^./\s]{0,2}\.[^./\s]{1,5}\.[^./\s]{0,2}\.[^./\s]{1,3}$")

# states of a computer this PC asks for data (shown in the Receive tab)
ASKING, ANSWERED, RECEIVING, REFUSED, NO_ANSWER, NO_DATA, SEND_OFF = (
    "asking", "answered - waiting for data", "receiving", "refused", "no answer", "answered, but sends no data",
    "SeismoVerse there, but its Send is OFF")
CHECK_EVERY = 15.0      # s between the "who is there?" questions to a computer that does not send


def seed_name(name):
    """The SEED name a SeismoVerse server put into a datagram's source name, else None."""
    parts = str(name or "").split("/")
    if len(parts) == 3 and parts[2] in HOSTS and SID_RE.match(parts[1]):
        return parts[1]
    return None


def default_name(b):
    """The SEED name of a block from another GCF sender: network XX, station = its system id."""
    loc, cha = gcf.default_seed_name(b.stream_id, b.rate)
    return f"XX.{b.system_id[:5]}.{loc}.{cha}"


class GcfReceiver(asyncio.DatagramProtocol):
    """The receiving UDP endpoint (its own, or the GCF server's, shared)."""

    def __init__(self, hub):
        self.hub = hub
        self.transport = None
        self.server = None           # GcfServer whose socket is shared (None: own socket)
        self.port = None
        self.asked = {}              # (ip, port) -> what this PC asks it and what it answered
        self.senders = {}            # ip -> what has come from it
        self.control = []
        self.blocks = 0
        self.duplicates = 0
        self._seqs = {}              # SEED name -> next miniSEED sequence number
        self._seen = collections.OrderedDict()
        self._names = {}             # (ip, system id, stream id) -> SEED name, from status blocks
        self._fed = {}               # SEED name -> wall time this receiver last gave the hub a record
        self._noted = set()
        self._task = None
        self.about = None            # fn(ip) -> dict: what this PC answers to "SVFIND" (engine)
        self.on_bye = None           # fn(addr, info): another PC ends a link (engine)
        self.blocked = set()         # addresses whose data are not used (removed by this PC's user)
        self.refused = 0             # blocks of those addresses not used
        self.find_port = peer_find.FIND_PORT

    # ------------------------------------------------------------------ life cycle
    async def open(self, bind, port):
        """Listen on a port of its own. Returns the port."""
        loop = asyncio.get_running_loop()
        sock = netinfo.udp_socket(bind, port)      # never deaf after asking a computer whose port is closed
        self.transport, _p = await loop.create_datagram_endpoint(lambda: self, sock=sock)
        self.port = self.transport.get_extra_info("sockname")[1]
        self._start()
        return self.port

    def attach(self, server, port):
        """Share the socket of this PC's GCF server (it uses the same port)."""
        self.server = server
        self.transport = server.transport
        self.port = port
        server.receiver = self
        self._start()

    def _start(self):
        self._task = asyncio.ensure_future(self._housekeeping())
        self._note(f"Receiving on UDP port {self.port}" + (" (the same port as Send)" if self.server else ""))
        log.info("GCF receiver on UDP port %s%s", self.port, " (shared with the GCF server)" if self.server else "")

    async def close(self, farewell=True):
        """Stop. farewell: tell the computers asked for data to stop sending (GCFSTOP), not when
        the engine opens a new receiver at once (it asks them again)."""
        if self._task is not None:
            self._task.cancel()
            self._task = None
        if farewell:
            for addr in list(self.asked):
                self._stop(addr)
        transport, own = self.transport, self.server is None
        if self.server is not None and self.server.receiver is self:
            self.server.receiver = None
        self.server = None
        self.transport = None
        if transport is not None and own:
            end = time.monotonic() + 0.5     # let the GCFSTOPs leave before the socket closes
            while transport.get_write_buffer_size() and time.monotonic() < end:
                await asyncio.sleep(0.01)
            transport.close()
            await asyncio.sleep(0)       # the socket closes in the next loop turn: the port is free after this

    # ------------------------------------------------------------------ computers asked for data
    def set_servers(self, addrs):
        """The computers to ask for data: [(ip, port)]. New ones are asked at once; those no
        longer listed are told to stop."""
        want = []
        for ip, port in addrs or []:
            addr = (str(ip), int(port))
            if addr not in want:
                want.append(addr)
        for addr in list(self.asked):
            if addr not in want:
                self._stop(addr)
                del self.asked[addr]
                self._note(f"Stopped asking {addr[0]}:{addr[1]} (removed)")
        now = time.time()
        for addr in want:
            if addr not in self.asked:
                self.asked[addr] = {"since": now, "asked": 0.0, "answer": 0.0, "refused": False,
                                    "last": 0.0, "blocks": 0}
                self._note(f"Asking {addr[0]}:{addr[1]} for its data (GCFPING, GCFSEND:B)")
                log.info("GCF receiver: asking %s:%d for its data", addr[0], addr[1])
                self._ask(addr, now)

    def _ask(self, addr, now):
        a = self.asked[addr]
        if not a["answer"] or a["refused"]:
            self._send(b"GCFPING", addr)
        self._send(b"GCFSEND:B", addr)
        a["asked"] = now

    def _stop(self, addr):
        for _ in range(2):
            self._send(b"GCFSTOP", addr)

    def _send(self, data, addr):
        if self.transport is not None:
            try:
                self.transport.sendto(data, addr)
            except OSError as e:
                log.debug("GCF receiver: sending to %s failed: %s", addr, e)

    def _note(self, text):
        self.control.append(f"{time.strftime('%d-%m-%Y %H:%M:%S')}  {text}")
        del self.control[:-CONTROL_LINES]

    def _note_once(self, key, text, level=logging.INFO):
        if key not in self._noted:
            self._noted.add(key)
            self._note(text)
            log.log(level, "GCF receiver: %s", text)

    # ------------------------------------------------------------------ datagrams
    def datagram_received(self, data, addr):
        data = bytes(data)
        now = time.time()
        if peer_find.is_find(data):          # who is here? (only reaches it when it has the port alone)
            try:
                info = peer_find.ask_about(self.about, addr[0])
            except Exception:  # noqa: BLE001
                info = {}
            info.setdefault("send", False)
            info.setdefault("receive", True)
            self._send(peer_find.here_packet(info), addr)
            return
        info = peer_find.parse_here(data)
        if info is not None:
            self.here(addr, info, now)
            return
        bye = peer_find.parse_bye(data)
        if bye is not None:
            if self.on_bye is not None:
                self.on_bye(addr, bye)
            return
        if len(data) <= 64 and data[:3].upper() == b"GCF":
            self._text(data[:64].strip(b" \t\r\n\0").upper(), addr, now)
            return
        b = gcf.parse_datagram(data)
        if b is None:
            self._note_once(("junk", addr[0]), f"{addr[0]}:{addr[1]} sends something that is not GCF data - ignored",
                            logging.DEBUG)
            return
        ip = addr[0]
        if ip in self.blocked:
            self.refused += 1
            self._note_once(("blocked", ip), f"Data from {ip} not used: it was removed on this PC "
                                             "(it is told to stop sending)")
            return
        s = self.senders.get(ip)
        if s is None:
            s = self.senders[ip] = {"port": addr[1], "first": now, "last": 0.0, "blocks": 0, "duplicates": 0,
                                    "skipped": 0, "stations": {}, "channels": set(), "software": ""}
            self._note(f"Data from {ip}:{addr[1]}")
            log.info("GCF receiver: data from %s:%d", ip, addr[1])
        s["port"], s["last"] = addr[1], now
        a = self.asked.get(addr)
        if a is not None:
            a["last"] = now
            a["blocks"] += 1
        if b.is_status:
            self._status(ip, b, s)
            return
        trailer = gcf.scream_trailer(data, b.size)
        sid = (seed_name(trailer[2] if trailer else "") or self._names.get((ip, b.system_id, b.stream_id))
               or default_name(b))
        key = (sid, round(b.start, 4))
        if key in self._seen:
            self.duplicates += 1
            s["duplicates"] += 1
            return
        self._seen[key] = True
        if len(self._seen) > SEEN_MAX:
            self._seen.popitem(last=False)
        if self._is_own(sid, now):
            s["skipped"] += 1
            self._note_once(("own", sid), f"{sid} from {ip} not used: this PC receives it from its own source")
            return
        try:
            self._feed(ip, sid, b)
        except Exception as e:  # noqa: BLE001 - one odd block never stops the receiver
            self._note_once(("bad", sid), f"{sid} from {ip} could not be used: {type(e).__name__}: {e}",
                            logging.WARNING)
            return
        s["blocks"] += 1
        s["channels"].add(sid)
        s["stations"].setdefault(".".join(sid.split(".")[:2]), "")
        self.blocks += 1

    def drop_sender(self, ip, why=""):
        """Forget a computer that sent here, with its channels (they leave the channel list).
        Returns the channel ids that were forgotten."""
        had = self.senders.pop(ip, None)
        for key in [k for k in self._names if k[0] == ip]:
            del self._names[key]
        self._noted.discard(("junk", ip))
        sids = self.hub.forget_source(SOURCE_PREFIX + ip)
        if had is not None or sids:
            self._note(f"{ip} removed{': ' + why if why else ''} ({len(sids)} channels)")
            log.info("GCF receiver: %s removed%s (%d channels)", ip, f" - {why}" if why else "", len(sids))
        return sids

    def set_blocked(self, ips):
        self.blocked = {str(x) for x in ips or []}
        for key in [k for k in self._noted if k[0] == "blocked" and k[1] not in self.blocked]:
            self._noted.discard(key)

    def here(self, addr, info, now=None):
        """The answer to "who is there?" from a computer this PC asks for data: its name, and
        whether its Send is on (if not, it is asked to switch it on; its user answers there)."""
        now = time.time() if now is None else now
        for key, a in self.asked.items():
            if key[0] != addr[0]:
                continue
            first = a.get("peer") is None
            a["peer"] = (now, info)
            if first:
                self._note(f"{key[0]} is SeismoVerse on {info.get('name') or 'another PC'}"
                           + ("" if info.get("send") else ": its Send is off"))
            if not info.get("send") and now - a.get("invited", 0.0) >= peer_find.INVITE_EVERY:
                a["invited"] = now
                self._send(peer_find.invite_packet("send", self._about(), key[1]), (key[0], self.find_port))
                self._note(f"Asked SeismoVerse on {info.get('name') or key[0]} to switch its Send on: its user "
                           "answers there")

    def _about(self):
        try:
            info = dict(self.about() if self.about else {})
        except Exception:  # noqa: BLE001
            info = {}
        info.setdefault("receive", True)
        return info

    def _text(self, cmd, addr, now):
        """A text datagram: an answer of a computer asked for data, or a request to this PC."""
        a = self.asked.get(addr)
        if cmd.startswith(b"GCFACKN"):
            if a is not None:
                if not a["answer"] or a["refused"]:
                    self._note(f"{addr[0]}:{addr[1]} answered (GCFACKN)")
                a["answer"], a["refused"] = now, False
        elif cmd.startswith(b"GCFNOSV"):
            if a is not None:
                if not a["refused"]:
                    self._note(f"{addr[0]}:{addr[1]} refused (GCFNOSV): its Send is off or it has too many computers")
                    log.warning("GCF receiver: %s:%d refused to send (GCFNOSV)", addr[0], addr[1])
                a["refused"] = True
            elif addr[0] in self.senders:
                self._note(f"{addr[0]}:{addr[1]} stopped sending (its Send was switched off)")
        elif cmd.startswith((b"GCFSEND", b"GCFPING")) and self.server is None:
            if cmd.startswith(b"GCFSEND"):
                self._send(gcf.NOSV, addr)       # this PC does not send: say so at once
            self._note_once(("asks", addr), f"{addr[0]}:{addr[1]} asks this PC for data, but Send (the GCF "
                                            "server) is off here")

    def _status(self, ip, b, s):
        text = b.status_text or ""
        sz = seiszone_status([text])
        if not sz:
            log.debug("GCF receiver: status of %s %s from %s: %s", b.system_id, b.stream_id, ip, text[:300])
            return
        s["software"] = " ".join(text.split()[:2])
        for station, site in sz["sites"].items():
            s["stations"][station] = site
            self._name_station(ip, station, site)
        for system, streams in sz["names"].items():
            for stream, sid in streams.items():
                self._names[(ip, system, stream)] = sid

    def _is_own(self, sid, now):
        """True while the channel comes from one of this PC's own sources (not the network)."""
        st = self.hub.stats.get(sid)
        if not st:
            return False
        src = str(st.get("source") or "")
        if not src or src.startswith(SOURCE_PREFIX):
            return False
        last = float(st.get("last_arrival") or 0.0)
        return now - last < OWN_LIVE and last > self._fed.get(sid, 0.0) + 1.0

    def _feed(self, ip, sid, b):
        net, sta, loc, cha = sid.split(".")
        rfac, rmul = mseed.seed_rate(b.rate)
        data, self._seqs[sid] = mseed.encode_segment(net, sta, loc, cha, rfac, rmul, b.start, b.samples,
                                                     seq_start=self._seqs.get(sid, 1), reclen=RECLEN)
        for i in range(0, len(data), RECLEN):
            self.hub.add_record(mseed.parse_record(data, i, check=False)[0], SOURCE_PREFIX + ip)
        self._fed[sid] = time.time()
        station = f"{net}.{sta}"
        if not self.hub.descriptions.get(station):        # its name came before its data
            self._name_station(ip, station, (self.senders.get(ip) or {}).get("stations", {}).get(station))

    def _name_station(self, ip, station, site):
        """A station name from a computer's status block, only for a station whose data come from
        that computer (it never names another source's station) and that has no name yet."""
        if not site or self.hub.descriptions.get(station):
            return
        if any(st.get("source") == SOURCE_PREFIX + ip and f"{st['net']}.{st['sta']}" == station
               for st in self.hub.stats_snapshot().values()):
            self.hub.descriptions[station] = site

    def error_received(self, exc):
        # Windows reports an ICMP "port unreachable" (nobody listens there) on the next receive
        log.debug("GCF receiver: %s", exc)

    # ------------------------------------------------------------------ housekeeping and status
    async def _housekeeping(self):
        while True:
            await asyncio.sleep(1.0)
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("GCF receiver housekeeping failed")

    def tick(self, now=None):
        now = time.time() if now is None else now
        for addr, a in list(self.asked.items()):
            if now - a["asked"] >= REFRESH:
                self._ask(addr, now)
            state = self.asked_state(a, now)
            if (state != RECEIVING or a.get("peer") is None) and now - a.get("checked", 0.0) >= CHECK_EVERY:
                a["checked"] = now                 # who is there? (answered also with Send off)
                self._send(peer_find.FIND, (addr[0], self.find_port))
            if state != a.get("state"):
                if state == NO_ANSWER:
                    self._note(f"{addr[0]}:{addr[1]} does not answer: is SeismoVerse running there with Send "
                               "switched on, on this port?")
                elif state == NO_DATA:
                    self._note(f"{addr[0]}:{addr[1]} answers but sends no data: it has no channels, or its "
                               "\"Channels up to\" is 0")
                a["state"] = state

    @staticmethod
    def asked_state(a, now):
        if a["last"] and now - a["last"] < SILENT:
            return RECEIVING
        peer = a.get("peer")
        if peer and now - peer[0] < 2 * SILENT and not peer[1].get("send"):
            return SEND_OFF
        if a["refused"]:
            return REFUSED
        if a["answer"]:
            return NO_DATA if now - a["since"] > SILENT else ANSWERED
        return NO_ANSWER if now - a["since"] > ANSWER_WAIT else ASKING

    def status(self, now=None):
        now = time.time() if now is None else now
        asked_ips = {ip for ip, _p in self.asked}
        return {
            "port": self.port, "shared": self.server is not None, "blocks": self.blocks,
            "duplicates": self.duplicates, "control": list(self.control),
            "blocked": sorted(self.blocked), "refused": self.refused,
            "asked": [{"address": f"{ip}:{port}", "state": self.asked_state(a, now), "blocks": a["blocks"],
                       "last": a["last"], "answer": a["answer"], "since": a["since"],
                       "name": str((a.get("peer") or (0, {}))[1].get("name") or "")}
                      for (ip, port), a in list(self.asked.items())],
            "senders": [{"address": f"{ip}:{s['port']}", "ip": ip, "asked": ip in asked_ips,
                         "first": s["first"], "last": s["last"], "sending": now - s["last"] < SILENT,
                         "blocks": s["blocks"], "duplicates": s["duplicates"], "skipped": s["skipped"],
                         "stations": dict(s["stations"]), "channels": len(s["channels"]),
                         "software": s["software"], "source": SOURCE_PREFIX + ip}
                        for ip, s in list(self.senders.items())],
        }
