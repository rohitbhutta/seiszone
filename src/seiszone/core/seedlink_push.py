"""SeedLink over TCP to a computer that did not ask (2.7.0): the SeedLink half of "Send to a
computer" in the Data server window, the receiving half of it, and how either PC ends it.

Sending PC - PushSender, one per address in config["seedlink_server"]["clients"]:

    connect to ip:port (the other SeismoVerse's SeedLink server port, usually 18000)
    -> "SVPUSH {"app": "SeismoVerse", "name", "version", "stations", "channels"}"
    <- "SVOK {...}"    the other PC takes the data: from now on the connection is served by
                       SeedLinkServer.handle() like any SeedLink client (the receiver says HELLO,
                       DATA <next packet> ... and gets what it missed after an outage)
    <- "SVWAIT {...}"  its user is asked "Receive it?": asked again every WAIT_RETRY s
    <- "SVNO {"why": "removed"}"   its user removed this PC lately: taken out of the list here
    <- "SVNO {"why": "declined" | "off"}"   its user said No: tried again every DECLINED_RETRY s
    anything else      not SeismoVerse 2.7.0 or newer: tried again every OTHER_RETRY s

Only the receiver's port has to be reachable: the sending PC opens the connection, so a sender
behind a router (a home or office network, a 4G modem) sends to a receiver it can reach - the
other way round from a SeedLink client, which needs the sender's port. Removing the computer on
the sending PC ends the connection with "SVBYE" in the data stream and an SVBYE datagram to its
find port (core/peer_find.py): the receiver drops this PC and its channels.

Receiving PC - PushedLink (engine._on_push): with "Receive SeedLink" on (config["seedlink_in"]
["enabled"], or the user's Yes to the question) the connection becomes a SeedLink link in
uni-station mode (every channel), hub source id "slin:<ip>". Its resume position is kept in the
State like any SeedLink source, so after an outage it asks for what it missed ("DATA <next>");
the first time it starts with live data. Station names (2.7.0, the user: "the description is
not showing after a SeedLink connection"): it asks "INFO STATIONS" on the same connection at
the start, when a station without a name appears (at most every INFO_RETRY s) and every
INFO_EVERY s, and gives the hub the descriptions of the stations that have none yet. Removing it there (Sources > Remove) ends the
connection, keeps the address out for peer_find.DECLINE_KEEP s ("SVNO removed": the sender takes
it out of its list) and tells the sender (SVBYE).
"""

import asyncio
import html
import json
import logging
import re
import time

from . import peer_find
from .links import CONNECTING, STOPPED
from .seedlink_client import MASK, SeedLinkClient, SeedLinkError

log = logging.getLogger("seiszone")

PUSH = "SVPUSH"
OK, WAIT, NO = "SVOK", "SVWAIT", "SVNO"
BYE_LINE = b"SVBYE\r\n"
SOURCE_PREFIX = "slin:"          # hub source id of the data a computer sends here by SeedLink
CONNECT_TIMEOUT = 10.0
ANSWER_TIMEOUT = 20.0
REFUSED_RETRY = 15.0             # s: nothing listens there (SeismoVerse not running, SeedLink server off)
OWN_LIVE = 120.0                 # s: a channel this PC receives from its own source is not taken from here
INFO_EVERY = 600.0               # s between the questions for the sender's station names
INFO_QUICK = 3.0                 # s: a station the last answer did not list asks again at most this often
INFO_MAX = 2_000_000             # bytes of one INFO answer at most
DESC_MAX = 80                    # characters of a station name kept
_TAG_RE = re.compile(r"<station\b([^>]*)>")
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_DESC_BAD = re.compile(r"[\x00-\x1f\x7f<>]")


def station_names(xml_text):
    """{"NET.STA": description or ""} from the XML of INFO STATIONS (attributes read one by one,
    no XML parser: the text comes from the network); "" for a station the sender has no name for."""
    out = {}
    for m in _TAG_RE.finditer(xml_text or ""):
        attrs = {k: html.unescape(v) for k, v in _ATTR_RE.findall(m.group(1))}
        net, sta = attrs.get("network", "").strip(), attrs.get("name", "").strip()
        desc = _DESC_BAD.sub("", attrs.get("description", "")).strip()[:DESC_MAX]
        if net and sta and len(net) <= 2 and len(sta) <= 5:
            out[f"{net}.{sta}"] = desc if desc != sta else ""
    return out
WAIT_RETRY = 10.0                # s: its user is asked
DECLINED_RETRY = 60.0            # s: its user said No (it answers "declined" for 30 minutes)
OTHER_RETRY = 30.0               # s: no answer, not SeismoVerse
LOST_RETRY = 5.0                 # s: the connection was lost while sending

# states of a computer this PC sends to (the Data server window shows them)
SENDING = "sending"
WAITING = "waiting for its user's Yes"
DECLINED = "its user said No"
REMOVED = "removed by the other PC"
NO_ANSWER = "no answer"
NOT_SEISMOVERSE = "not SeismoVerse"
LOST = "connection lost"


def _json(info):
    return json.dumps(info or {}, separators=(",", ":"))


def push_line(about):
    a = dict(about or {})
    info = {"app": "SeismoVerse", "name": str(a.get("name") or ""), "version": str(a.get("version") or ""),
            "id": str(a.get("id") or ""), "channels": int(a.get("channels") or 0)}
    return f"{PUSH} {_json(info)}\n".encode("utf-8")      # LF only: nothing is left after the line


def parse_push(line):
    """The dict of an "SVPUSH {...}" line (names cleaned), or None."""
    text = line.decode("utf-8", "replace") if isinstance(line, (bytes, bytearray)) else str(line)
    text = text.strip()
    if not text.upper().startswith(PUSH):
        return None
    try:
        info = json.loads(text[len(PUSH):].strip() or "{}")
    except ValueError:
        return None
    if not isinstance(info, dict) or info.get("app") != "SeismoVerse":
        return None
    info["name"] = peer_find.clean_name(info.get("name"))
    info["version"] = peer_find.clean_name(info.get("version"))[:16]
    info["id"] = peer_find.clean_id(info.get("id"))
    return info


def answer_line(word, info=None):
    a = dict(info or {})
    a["app"] = "SeismoVerse"
    for key in ("name", "version"):
        if key in a:
            a[key] = str(a[key] or "")
    keep = {k: a[k] for k in ("app", "name", "version", "why") if k in a}
    return f"{word} {_json(keep)}\r\n".encode("utf-8")


def parse_answer(line):
    """("SVOK" | "SVWAIT" | "SVNO" | "", info dict) of the receiver's answer line."""
    text = line.decode("utf-8", "replace").strip() if isinstance(line, (bytes, bytearray)) else str(line).strip()
    word, _, rest = text.partition(" ")
    word = word.upper()
    if word not in (OK, WAIT, NO):
        return "", {"text": text[:60]}
    info = {}
    if rest.strip().startswith("{"):
        try:
            info = json.loads(rest)
        except ValueError:
            info = {}
    elif rest.strip():
        info = {"why": rest.strip().split()[0].lower()}
    if not isinstance(info, dict):
        info = {}
    info["name"] = peer_find.clean_name(info.get("name"))
    info["why"] = str(info.get("why") or "").lower()[:20]
    return word, info


class PushSender:
    """Sends every channel to one computer over a TCP connection this PC opens (see the module
    text). Runs as a task in the engine loop until stop()."""

    def __init__(self, ip, port, server, about, on_removed=None):
        self.ip, self.port = str(ip), int(port)
        self.server = server            # SeedLinkServer that serves the connection
        self.about = about              # fn(ip) -> what this PC says about itself
        self.on_removed = on_removed    # fn(ip, port): the other PC removed this PC: out of the list
        self.state = CONNECTING
        self.detail = ""
        self.name = ""                  # the other PC's computer name (its answer)
        self.since = 0.0                # time the current connection began to send
        self.packets = 0                # packets of the connections that ended
        self.connections = 0
        self.info = None                # SeedLinkServer counters of the current connection
        self.bye = False                # removed by this PC's user: the receiver is told
        self.task = None
        self._stop = asyncio.Event()

    @property
    def address(self):
        return f"{self.ip}:{self.port}"

    def start(self):
        self.task = asyncio.ensure_future(self.run())
        return self.task

    async def stop(self, bye=False, timeout=3.0):
        """End it; bye: this PC's user removed the computer (it drops this PC and its channels).
        Not sending at the moment (connecting, asking, waiting to try again): ended at once."""
        self.bye = bye
        self._stop.set()
        task = self.task
        if task is None or task.done():
            return
        if self.info is None:
            task.cancel()                # a connection or an answer may take many seconds
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout)
        except TimeoutError:
            task.cancel()
        except asyncio.CancelledError:
            cur = asyncio.current_task()
            if cur is not None and cur.cancelling():
                raise                    # the caller itself is cancelled
        if self.state not in (REMOVED, STOPPED):
            self._set(STOPPED)

    def _set(self, state, detail=""):
        if (state, detail) != (self.state, self.detail) and state in (REMOVED, NOT_SEISMOVERSE, DECLINED):
            log.info("SeedLink to %s: %s%s", self.address, state, f" - {detail}" if detail else "")
        self.state, self.detail = state, detail

    def _about(self):
        try:
            return peer_find.ask_about(self.about, self.ip)
        except Exception:  # noqa: BLE001 - only the name is needed
            return {}

    async def run(self):
        while not self._stop.is_set():
            try:
                delay = await self._once()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - one computer never stops the engine
                log.exception("SeedLink to %s failed", self.address)
                self._set(NO_ANSWER, f"internal error: {e}")
                delay = OTHER_RETRY
            if self._stop.is_set() or delay is None:
                break
            try:
                await asyncio.wait_for(self._stop.wait(), delay)
            except TimeoutError:
                pass
        if self.state != REMOVED:
            self._set(STOPPED)

    async def _once(self):
        """One connection. Returns the seconds to wait before the next, or None: finished."""
        self._set(CONNECTING, "" if not self.connections else self.detail)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.ip, self.port), CONNECT_TIMEOUT)
        except TimeoutError:
            self._set(NO_ANSWER, f"no answer from {self.address} within {CONNECT_TIMEOUT:.0f} s (wrong address, "
                                 "or a firewall / router in between)")
            return OTHER_RETRY
        except OSError as e:
            refused = isinstance(e, ConnectionRefusedError) or getattr(e, "winerror", None) == 10061
            self._set(NO_ANSWER, f"nothing listens on TCP port {self.port} at {self.ip}: is SeismoVerse running "
                                 "there with its SeedLink server on?" if refused else (str(e) or type(e).__name__))
            return REFUSED_RETRY
        serving = False
        try:
            writer.write(push_line(self._about()))
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), ANSWER_TIMEOUT)
            word, info = parse_answer(line)
            self.name = info.get("name") or self.name
            who = f"SeismoVerse on {self.name}" if self.name else "the other PC"
            if word == OK:
                serving = True
                return await self._serve(reader, writer)
            if word == WAIT:
                self._set(WAITING, f"{who} is asked to receive the data: its user clicks Yes there")
                return WAIT_RETRY
            if word == NO and info.get("why") == "busy":
                self._set(DECLINED, f"{who} takes no more computers from this address now; asked again later")
                return DECLINED_RETRY
            if word == NO and info.get("why") == "removed":
                self._set(REMOVED, f"{who} removed this PC (its Sources > Remove): taken out of this list")
                if self.on_removed is not None:
                    self.on_removed(self.ip, self.port)
                return None
            if word == NO:
                self._set(DECLINED, f"{who} does not take the data (its user said No, or switched Receive "
                                    "SeedLink off); asked again later")
                return DECLINED_RETRY
            text = (line or b"").decode("latin-1", "replace").strip()[:50]
            self._set(NOT_SEISMOVERSE, f"{self.address} answers, but it is not SeismoVerse 2.7.0 or newer"
                                       + (f" (it said {text!r})" if text else "")
                                       + ": another SeedLink server cannot take data sent to it - there, add "
                                         "this PC as a SeedLink source instead")
            return OTHER_RETRY
        except TimeoutError:
            self._set(NOT_SEISMOVERSE, f"{self.address} took the connection but did not answer: not SeismoVerse "
                                       "2.7.0 or newer?")
            return OTHER_RETRY
        except (OSError, ConnectionError, ValueError) as e:
            self._set(NO_ANSWER, str(e) or type(e).__name__)
            return REFUSED_RETRY
        finally:
            if not serving:
                try:
                    writer.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _serve(self, reader, writer):
        self.connections += 1
        self.since = time.time()
        self._set(SENDING, f"to SeismoVerse on {self.name}" if self.name else "")
        info = {"skip_ip": self.ip}      # never what came from that PC itself (two PCs sending to each other)
        self.info = info
        log.info("SeedLink to %s: sending (connection %d)", self.address, self.connections)
        serve = asyncio.ensure_future(self.server.handle(reader, writer, info))
        stop_t = asyncio.ensure_future(self._stop.wait())
        try:
            await asyncio.wait({serve, stop_t}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop_t.cancel()
            if not serve.done():
                if self.bye:
                    try:
                        writer.write(BYE_LINE)
                        await asyncio.wait_for(writer.drain(), 2.0)
                    except Exception:  # noqa: BLE001 - the datagram tells it too
                        pass
                serve.cancel()
                try:
                    await serve
                except BaseException:  # noqa: BLE001 - its own end
                    pass
            self.packets += int(info.get("packets") or 0)
            self.info = None
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
        if self._stop.is_set():
            return None
        self._set(LOST, f"the connection ended ({info.get('ended') or 'closed by the other PC'}); "
                        f"again in {LOST_RETRY:.0f} s")
        log.info("SeedLink to %s: %s", self.address, self.detail)
        return LOST_RETRY

    def status(self):
        cur = self.info
        return {"address": self.address, "ip": self.ip, "port": self.port, "state": self.state,
                "detail": self.detail, "name": self.name, "sending": cur is not None,
                "since": self.since if cur is not None else 0.0,
                "packets": self.packets + (int(cur.get("packets") or 0) if cur else 0),
                "stations": str(cur.get("stations") or "") if cur else "", "connections": self.connections}


class SenderBye(SeedLinkError):
    """The sending PC removed this PC (SVBYE in the data stream)."""


class PushedLink(SeedLinkClient):
    """The data another SeismoVerse sends to this PC over a connection it opened: a SeedLink link
    on that connection (uni-station: every channel). run() ends with the connection."""

    kind = "seedlink-in"

    def __init__(self, ip, port, name, hub, state, reader, writer, key=None):
        self.key = key or ip                  # "ip#id": one SeismoVerse (two may share an address)
        src = {"id": SOURCE_PREFIX + self.key, "kind": "seedlink", "host": ip, "port": int(port or 0),
               "name": name or ip, "stations": []}
        super().__init__(src, hub, state)
        self.ip = ip
        self._rw = (reader, writer)
        self.stop_event = asyncio.Event()
        self.bye_from_sender = False
        self.ended = 0.0
        self.end_reason = ""
        self.not_used = 0                     # records of this PC's own channels left out
        self._writer = None
        self._info = bytearray()              # INFO packets of the answer being read
        self._info_asked = 0.0
        self._listed = set()                  # stations of the sender's last answer (named or not)
        self._offered = {}                    # station -> name in that answer (used once its data come here)
        self._ask_later = False               # a second question is planned
        self.names = 0                        # station names taken from the sender

    async def run(self, stop=None):
        stop = stop or self.stop_event
        reader, writer = self._rw
        self.since = time.time()
        self.set_state(CONNECTING)
        session = asyncio.ensure_future(self._serve(reader, writer))
        stop_t = asyncio.ensure_future(stop.wait())
        reason = "stopped"
        try:
            await asyncio.wait({session, stop_t}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop_t.cancel()
            if not session.done():
                session.cancel()
                try:
                    await session
                except BaseException:  # noqa: BLE001 - its own end
                    pass
            elif session.exception() is not None:
                err = session.exception()
                reason = str(err) or type(err).__name__
            else:
                reason = "closed"
            try:
                writer.write(b"BYE\r\n")
                writer.close()
            except Exception:  # noqa: BLE001
                pass
            self.ended = time.time()
            self.end_reason = reason
            self.set_state(STOPPED, reason)
            self._flush_state()
        log.info("SeedLink from %s (%s): ended (%s, %d records)", self.ip, self.name, reason, self.packets)

    async def _serve(self, reader, writer):
        await self._negotiate(reader, writer)
        self._writer = writer
        self._ask_names()                     # the station names (descriptions) of the sender
        await self._receive(reader, writer)

    def _ask_names(self):
        if self._writer is None:
            return
        self._info_asked = time.time()
        self._info.clear()
        try:
            self._writer.write(b"INFO STATIONS\r\n")
        except Exception:  # noqa: BLE001 - the connection is ending
            pass

    def _asked_later(self):
        self._ask_later = False
        if not self.ended and time.time() - self._info_asked >= INFO_QUICK:
            self._ask_names()

    def _info_packet(self, head, record):
        if len(record) < 48:
            return
        n = int.from_bytes(record[30:32], "big")
        off = int.from_bytes(record[44:46], "big")
        self._info += record[off:off + n].rstrip(b"\x00")
        if len(self._info) > INFO_MAX:
            self._info.clear()
            return
        if head[4:6] == b" *":
            return                            # more packets of this answer follow
        text, self._info = bytes(self._info).decode("utf-8", "replace"), bytearray()
        got = 0
        names = station_names(text)
        if names or "<station" not in text:   # (an INFO ID keep-alive answer lists no station)
            self._listed |= set(names)
        self._offered.update({k: v for k, v in names.items() if v})
        for station in list(self._offered):   # only stations whose data come over this link (_name)
            got += self._name(station)
        if got:
            self.names += got
            log.info("SeedLink from %s: %d station name(s) from %s", self.ip, got, self.name)

    def _name(self, station):
        """Give a station the sender's name for it, if it has none yet and its data come over this
        link and none from this PC's own sources (hub.may_name). 1 when named."""
        desc = self._offered.get(station)
        if desc and not self.hub.descriptions.get(station) and self.hub.may_name(station, self.id):
            self.hub.descriptions[station] = desc
            return 1
        return 0

    def feed(self, rec):
        """A channel this PC receives from one of its own sources (an instrument, a Gecko) is not
        taken from another computer: its data could not replace this PC's own. A station the
        sender's last list did not have asks for the names again (new there)."""
        now = time.time()
        new = rec.station not in self._listed and not self.hub.descriptions.get(rec.station)
        if (new and now - self._info_asked >= INFO_QUICK) or now - self._info_asked >= INFO_EVERY:
            self._ask_names()
        elif new and not self._ask_later:     # asked a moment ago: once more shortly (a burst of records)
            self._ask_later = True
            asyncio.get_running_loop().call_later(INFO_QUICK, self._asked_later)
        st = self.hub.stats.get(rec.sid)
        if st:
            src = str(st.get("source") or "")
            if (src and not src.startswith(("slin:", "net:")) and
                    time.time() - float(st.get("last_arrival") or 0.0) < OWN_LIVE):
                self.not_used += 1
                if self.not_used == 1:
                    log.info("SeedLink from %s: %s not used - this PC receives it from its own source",
                             self.ip, rec.sid)
                return False
        new = super().feed(rec)
        if new and rec.station in self._offered and not self.hub.descriptions.get(rec.station):
            self.names += self._name(rec.station)      # its name came before its data
        return new

    def _data_commands(self, key):
        """Resume after the last record received from this computer; the first time live data."""
        store = self.state_store
        seq = store.get_seq(self.id, key) if store is not None else None
        if seq is None:
            return ["DATA"]
        cmd = f"DATA {(int(seq) + 1) & MASK:06X}"
        t = store.get_seq_time(self.id, key)
        if t is None:
            return [cmd, "DATA"]
        stamp = time.strftime("%Y,%m,%d,%H,%M,%S", time.gmtime(int(t)))
        return [f"{cmd} {stamp}", cmd, "DATA"]

    def _sender_bye(self):
        self.bye_from_sender = True
        raise SenderBye("the other PC stopped sending to this PC (removed there)")

    def status(self):
        st = super().status()
        st.update({"ip": self.ip, "key": self.key, "name": self.name, "connected": not self.ended,
                   "ended": self.ended, "end_reason": self.end_reason, "source": self.id})
        return st
