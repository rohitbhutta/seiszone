"""Finding the SeismoVerse PCs on the network ("Find SeismoVerse PCs" in the Data server window),
the answer that tells a PC who is at an address it sends to, and the request to switch Receive
(or Send) on there.

Every running SeismoVerse listens on UDP FIND_PORT (15670, config["find"]; never the GCF port
1567, which the earlier viewer may use on the same PC) - also with Send and Receive off:

    finder -> FIND_PORT (broadcast, or one address)   SVFIND
    PeerListener -> finder   SVHERE {"app": "SeismoVerse", "version", "name" (computer name),
        "send", "receive", "send_port", "receive_port", "stations", "channels"}
    a PC that sends to it, or asks it for data -> FIND_PORT
        SVINVITE {"want": "receive" | "send", "name", "version", "port"}
        -> this PC's user is asked "switch Receive (Send) on?" (engine.invites, main window);
        nothing is switched on without the user's Yes, and a No is kept for DECLINE_KEEP s.

The answer goes to the address and port the question came from: "Find" uses a port of its own
(find); a GCF server checking the computers it sends to, and a GCF receiver checking the
computers it asks, use their own socket (core/gcf_server.py, core/gcf_receiver.py), so the
window says what is at that address: SeismoVerse that receives, one whose Receive is off, or
nothing (a wrong address such as the router - the user's case on 2026-12-06).

    a PC that stops a link -> the other PC's find port (and the GCF port of a GCF link)
        SVBYE {"role": "sender" | "receiver", "what": "gcf" | "seedlink", "name", "version", "port"}
        role "sender": the sending PC's user removed this PC from its list - the receiving PC drops
        that computer and its channels; role "receiver": the receiving PC's user removed the sending
        PC (Sources > Remove) - the sending PC takes it out of its "Send to a computer" list
        (2.7.0: removing a link on either PC ends it on both).

The answer to SVFIND is made for the PC that asks (about(ip)): a PC whose data this PC has
removed is told "receive": false, so it asks this PC's user again instead of sending to nothing.

The GCF server and receiver answer SVFIND on the GCF port too (older finders, 2.6.0 betas).
Broadcasts reach the computers of the same network only (a router does not pass them); a PC
behind a router can still be typed by its address.
"""

import asyncio
import json
import logging
import re
import socket
import time

from . import netinfo

log = logging.getLogger("seiszone")

FIND = b"SVFIND"
HERE = b"SVHERE "
INVITE = b"SVINVITE "
BYE = b"SVBYE "
ROLES = ("sender", "receiver")
WHATS = ("gcf", "seedlink")
WANTS = ("receive", "send", "seedlink")
FIND_PORT = 15670          # every SeismoVerse answers here (config["find"]["port"])
FIND_SECONDS = 2.0
MAX_STATIONS = 40          # stations listed in an answer (a datagram stays small)
INVITE_EVERY = 600.0       # s: a PC is asked to switch something on at most this often
DECLINE_KEEP = 1800.0      # s: after the user's No, the same request from that PC is not shown again


NAME_MAX = 64
_NAME_BAD = re.compile(r"[^\w .\-]")
_ID_OK = re.compile(r"^[0-9a-f]{4,32}$")


def clean_id(text):
    """A SeismoVerse's install id from the network (hex), or "" when it is not one."""
    text = str(text or "").strip().lower()
    return text if _ID_OK.match(text) else ""


def clean_name(text):
    """A computer / station name from the network, safe to show: letters, digits, space, "." "-"
    "_" only, at most NAME_MAX characters (another computer could send markup or control
    characters that would change what a question or a label says)."""
    return _NAME_BAD.sub("", str(text or ""))[:NAME_MAX].strip()


def here_packet(about):
    """The answer datagram for `about` (a dict, see the module text)."""
    info = dict(about or {})
    info["app"] = "SeismoVerse"
    stations = list(info.get("stations") or [])
    if len(stations) > MAX_STATIONS:
        info["stations"] = stations[:MAX_STATIONS] + [f"+{len(stations) - MAX_STATIONS} more"]
    return HERE + json.dumps(info, separators=(",", ":")).encode("utf-8")


def parse_here(data):
    """The dict of an answer datagram, or None."""
    data = bytes(data)
    if not data.startswith(HERE):
        return None
    try:
        info = json.loads(data[len(HERE):].decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(info, dict) or info.get("app") != "SeismoVerse":
        return None
    info["name"] = clean_name(info.get("name"))
    info["version"] = clean_name(info.get("version"))[:16]
    info["stations"] = [clean_name(x) for x in (info.get("stations") or [])
                        if isinstance(x, (str, int, float))][:MAX_STATIONS + 1]
    return info


def is_find(data):
    return bytes(data[:len(FIND)]) == FIND and len(data) <= 64


def invite_packet(want, about, port):
    """Ask another SeismoVerse to switch Receive (want "receive": this PC sends to it on `port`)
    or Send (want "send": this PC asks it for data on `port`) on."""
    a = dict(about or {})
    info = {"app": "SeismoVerse", "want": want, "name": str(a.get("name") or ""),
            "version": str(a.get("version") or ""), "port": int(port)}
    return INVITE + json.dumps(info, separators=(",", ":")).encode("utf-8")


def parse_invite(data):
    data = bytes(data)
    if not data.startswith(INVITE):
        return None
    try:
        info = json.loads(data[len(INVITE):].decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(info, dict) or info.get("app") != "SeismoVerse" or info.get("want") not in WANTS:
        return None
    info["name"] = clean_name(info.get("name"))
    info["version"] = clean_name(info.get("version"))[:16]
    try:
        info["port"] = int(info.get("port") or 1567)
    except (TypeError, ValueError):
        return None
    if not 1 <= info["port"] <= 65535:
        return None
    return info


def bye_packet(role, what, about=None, port=0):
    """This PC ends a link: role "sender" (it stops sending to the other PC) or "receiver" (it
    no longer takes the other PC's data); what: "gcf" or "seedlink"."""
    a = dict(about or {})
    info = {"app": "SeismoVerse", "role": role, "what": what, "name": str(a.get("name") or ""),
            "version": str(a.get("version") or ""), "id": str(a.get("id") or ""), "port": int(port or 0)}
    return BYE + json.dumps(info, separators=(",", ":")).encode("utf-8")


def parse_bye(data):
    data = bytes(data)
    if not data.startswith(BYE) or len(data) > 1024:
        return None
    try:
        info = json.loads(data[len(BYE):].decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    if (not isinstance(info, dict) or info.get("app") != "SeismoVerse" or info.get("role") not in ROLES
            or info.get("what") not in WHATS):
        return None
    info["name"] = clean_name(info.get("name"))
    info["version"] = clean_name(info.get("version"))[:16]
    info["id"] = clean_id(info.get("id"))
    try:
        info["port"] = int(info.get("port") or 0)
    except (TypeError, ValueError):
        info["port"] = 0
    return info


def ask_about(about, ip):
    """about(ip) - what this PC answers to the PC at ip - or about() for an older callback."""
    if about is None:
        return {}
    try:
        return dict(about(ip))
    except TypeError:
        return dict(about())


class PeerListener(asyncio.DatagramProtocol):
    """FIND_PORT of a running SeismoVerse: answers SVFIND with about(ip), hands SVINVITE to
    on_invite(addr, info) and SVBYE to on_bye(addr, info). Nothing else is done with what
    arrives here."""

    def __init__(self, about, on_invite=None, on_bye=None):
        self.about = about
        self.on_invite = on_invite
        self.on_bye = on_bye
        self.transport = None
        self.asked = 0

    async def open(self, bind, port):
        loop = asyncio.get_running_loop()
        self.transport, _p = await loop.create_datagram_endpoint(lambda: self, sock=netinfo.udp_socket(bind, port))
        return self.transport.get_extra_info("sockname")[1]

    def close(self):
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def datagram_received(self, data, addr):
        if is_find(data):
            self.asked += 1
            try:
                info = ask_about(self.about, addr[0])
            except Exception:  # noqa: BLE001 - an answer never breaks the engine
                log.exception("the answer to SVFIND could not be made")
                return
            if self.transport is not None:
                try:
                    self.transport.sendto(here_packet(info), addr)
                except OSError as e:
                    log.debug("find answer to %s: %s", addr, e)
            return
        info = parse_invite(data)
        if info is not None and self.on_invite is not None:
            try:
                self.on_invite(addr, info)
            except Exception:  # noqa: BLE001
                log.exception("a request from %s could not be handled", addr[0])
            return
        info = parse_bye(data)
        if info is not None and self.on_bye is not None:
            try:
                self.on_bye(addr, info)
            except Exception:  # noqa: BLE001
                log.exception("the end of a link from %s could not be handled", addr[0])

    def error_received(self, exc):
        log.debug("find port: %s", exc)


def find(port=FIND_PORT, timeout=FIND_SECONDS, targets=None, broadcast=True, bind="0.0.0.0", own=None):
    """Ask every SeismoVerse on this PC's networks (broadcast) and at `targets` (["ip"] or
    [(ip, port)]). Returns [{"ip", "port", "name", "version", "send", "receive", "send_port",
    "receive_port", "stations", "channels"}], sorted by address; this PC's own answer is left out
    (own: its addresses, looked up when None)."""
    own = set(netinfo.local_addresses() if own is None else own)
    dests = []
    if broadcast:
        dests += [(b, port) for b in netinfo.broadcasts()]
    for t in targets or []:
        dests.append((t, port) if isinstance(t, str) else (str(t[0]), int(t[1])))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found = {}
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind((bind, 0))
        s.settimeout(0.2)
        for _ in range(2):                    # UDP may lose one question
            for d in dests:
                try:
                    s.sendto(FIND, d)
                except OSError as e:          # a network that is down, a broadcast refused
                    log.debug("find: %s: %s", d, e)
            end = time.monotonic() + timeout / 2
            while time.monotonic() < end:
                try:
                    data, addr = s.recvfrom(65536)
                except socket.timeout:
                    continue
                except OSError:               # Windows: ICMP "port unreachable" of a target
                    continue
                info = parse_here(data)
                if info is None or addr[0] in own and addr[0] not in [str(t if isinstance(t, str) else t[0])
                                                                      for t in targets or []]:
                    continue
                found[addr] = {"ip": addr[0], "port": addr[1], "name": info["name"],
                               "version": info["version"], "send": bool(info.get("send")),
                               "receive": bool(info.get("receive")),
                               "send_port": _port(info.get("send_port")),
                               "receive_port": _port(info.get("receive_port")),
                               "seedlink_in": bool(info.get("seedlink_in")),
                               "seedlink_port": _port(info.get("seedlink_port"), 18000),
                               "stations": list(info["stations"]),
                               "channels": int(info.get("channels") or 0)}
    finally:
        s.close()
    return [found[k] for k in sorted(found, key=lambda a: (tuple(int(x) for x in a[0].split(".")), a[1]))]


def _port(v, default=1567):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return v if 1 <= v <= 65535 else default
