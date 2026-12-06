"""2.7.0: links between SeismoVerse PCs end on both sides, SeedLink is sent to a computer that
did not ask (core/seedlink_push.py), GCF and SeedLink go to different PCs at the same time, and
the Sources panel's Listen / Stop switch each port. Real engines on loopback, random ports; the
find port stays off (the goodbyes that matter also travel on the link itself)."""

import asyncio
import socket
import time

import numpy as np
import pytest

from seiszone.config import Config, State
from seiszone.core import gcf_receiver, mseed, peer_find, seedlink_push
from seiszone.core.engine import Engine
from seiszone.core.gcf_receiver import GcfReceiver
from seiszone.core.hub import DataHub
from seiszone.core.seedlink_client import SeedLinkClient

LO = "127.0.0.1"
SID = "XX.ONE.00.HHZ"


def until(check, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return check()


def make_engine(tmp_path, name, **sections):
    cfg = Config(str(tmp_path / f"{name}.json"))
    cfg.update_section("gecko", {"enabled": False})
    cfg.update_section("seedlink_server", {"enabled": False, "bind": LO, "port": 0, "buffer_days": 0})
    cfg.update_section("gcf_server", {"enabled": False, "bind": LO, "port": 0})
    cfg.update_section("gcf_client", {"enabled": False, "bind": LO, "port": 0})
    cfg.update_section("find", {"enabled": False})
    cfg.update_section("recording", {"folder": str(tmp_path / name / "rec")})
    for section, values in sections.items():
        cfg.update_section(section, values)
    eng = Engine(cfg, State(str(tmp_path / f"{name}-state.json")))
    eng.start()
    return eng


_FED = {}


def feed(eng, seconds=12, sid=SID, rate=100.0, t0=None, seed=1):
    """Records of one channel into the engine's hub, in the engine thread (as a link would);
    each call goes on after the data of the one before (a live channel)."""
    if t0 is None:
        t0 = _FED.get(id(eng)) or time.time() - 120
    _FED[id(eng)] = t0 + seconds
    y = (1000 * np.sin(np.arange(int(seconds * rate)) / 7.0)
         + np.random.default_rng(seed).normal(0, 50, int(seconds * rate))).astype(int)
    net, sta, loc, cha = sid.split(".")
    for rec in mseed.encode_records(net, sta, loc, cha, rate, t0, y.tolist()):
        eng.call_soon(eng.hub.add_record, rec, "src")
    return t0 + seconds


def sources_of(eng):
    return {st.get("source") for st in eng.hub.stats_snapshot().values()}


def apply(eng):
    fut = eng.apply_settings()
    if fut is not None:
        fut.result(10)


@pytest.fixture
def engines():
    made = []
    yield made
    for e in made:
        e.stop()


# ------------------------------------------------------------------------------------------
# GCF over UDP
# ------------------------------------------------------------------------------------------
def gcf_pair(tmp_path, engines):
    pc2 = make_engine(tmp_path, "pc2", gcf_client={"enabled": True, "bind": LO, "port": 0})
    engines.append(pc2)
    rx = pc2.status()["gcf_client"]["port"]
    pc1 = make_engine(tmp_path, "pc1", gcf_server={"enabled": True, "bind": LO, "port": 0,
                                                   "clients": [f"{LO}:{rx}"]})
    engines.append(pc1)
    assert pc1.status()["gcf_server"]["listening"] and pc2.status()["gcf_client"]["listening"]
    return pc1, pc2


def test_removed_on_the_sending_pc_the_receiver_drops_it(tmp_path, engines):
    """The user's report: PC 1 removed PC 2 from Data server > Send, but PC 2 kept the computer
    and its channels (same network). Now PC 1 says goodbye and PC 2 drops both."""
    pc1, pc2 = gcf_pair(tmp_path, engines)
    feed(pc1)
    assert until(lambda: SID in pc2.hub.stats_snapshot())
    assert pc2.hub.stats_snapshot()[SID]["source"] == f"net:{LO}"
    assert until(lambda: [x for x in pc2.status()["gcf_client"]["senders"] if x["ip"] == LO])
    pc1.config.update_section("gcf_server", {"clients": []})
    apply(pc1)
    assert until(lambda: SID not in pc2.hub.stats_snapshot())
    assert until(lambda: not pc2.status()["gcf_client"]["senders"])
    assert any("removed" in line for line in pc2.status()["gcf_client"]["control"])
    # not blocked: added again, its data are taken again
    rx = pc2.status()["gcf_client"]["port"]
    pc1.config.update_section("gcf_server", {"clients": [f"{LO}:{rx}"]})
    apply(pc1)
    feed(pc1, seed=2)
    assert until(lambda: SID in pc2.hub.stats_snapshot())


def test_removed_on_the_receiving_pc_the_sender_takes_it_out(tmp_path, engines):
    """Sources > Remove on PC 2 (a computer that sends to it): its channels go, its data are no
    longer used, and PC 1 takes PC 2 out of its Send list."""
    pc1, pc2 = gcf_pair(tmp_path, engines)
    feed(pc1)
    assert until(lambda: SID in pc2.hub.stats_snapshot())
    assert pc2.remove_peer("gcf", LO)
    assert pc2.config.get("gcf_client")["blocked"] == [LO]
    assert until(lambda: pc1.config.get("gcf_server")["clients"] == [])
    assert until(lambda: not pc1.status()["gcf_server"]["peers"])
    assert until(lambda: SID not in pc2.hub.stats_snapshot())
    # what still comes from there is not used
    rx = pc2.status()["gcf_client"]["port"]
    pc1.config.update_section("gcf_server", {"clients": [f"{LO}:{rx}"]})
    apply(pc1)
    feed(pc1, seed=3)
    assert until(lambda: pc2.status()["gcf_client"]["refused"] > 0)
    assert SID not in pc2.hub.stats_snapshot()
    # it is not asked about it for 30 minutes; after a Yes it is taken again
    assert pc2._invited((LO, 0), {"want": "receive", "name": "PC-1", "version": "", "port": rx}) is None
    assert pc2.status()["invites"] == []
    pc2._declined.clear()
    pc2._invited((LO, 0), {"want": "receive", "name": "PC-1", "version": "", "port": rx})
    (inv,) = pc2.status()["invites"]
    assert pc2.answer_invite(inv["id"], True)
    assert until(lambda: pc2.config.get("gcf_client")["blocked"] == [])
    feed(pc1, seed=4)
    assert until(lambda: SID in pc2.hub.stats_snapshot())


def test_the_about_answer_tells_a_removed_pc_that_receive_is_off(tmp_path, engines):
    pc2 = make_engine(tmp_path, "pc2", gcf_client={"enabled": True, "bind": LO, "port": 0, "blocked": ["10.0.0.9"]},
                      seedlink_in={"enabled": True, "blocked": ["10.0.0.9"]},
                      seedlink_server={"enabled": True, "bind": LO, "port": 0})
    engines.append(pc2)
    assert pc2._about("10.0.0.8")["receive"] and pc2._about("10.0.0.8")["seedlink_in"]
    assert not pc2._about("10.0.0.9")["receive"] and not pc2._about("10.0.0.9")["seedlink_in"]
    assert pc2._about()["seedlink_port"] == pc2.status()["server"]["port"]


# ------------------------------------------------------------------------------------------
# SeedLink over TCP, sent to a computer
# ------------------------------------------------------------------------------------------
def seedlink_pair(tmp_path, engines, receive=True, **pc1_sections):
    # receive: Receive SeedLink on and every SeismoVerse at this address approved (as after a Yes)
    pc3 = make_engine(tmp_path, "pc3", seedlink_server={"enabled": True, "bind": LO, "port": 0},
                      seedlink_in={"enabled": receive, "allowed": [LO] if receive else [], "blocked": []})
    engines.append(pc3)
    port = pc3.status()["server"]["port"]
    sections = {"seedlink_server": {"enabled": False, "bind": LO, "port": 0, "clients": [f"{LO}:{port}"]}}
    sections.update(pc1_sections)
    pc1 = make_engine(tmp_path, "pc1", **sections)
    engines.append(pc1)
    return pc1, pc3, port


def push_state(pc1):
    p = pc1.status()["seedlink_push"]
    return p[0]["state"] if p else None


def test_seedlink_is_sent_to_a_computer_and_removing_it_tells_it(tmp_path, engines):
    pc1, pc3, port = seedlink_pair(tmp_path, engines)
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    assert until(lambda: [x for x in pc3.status()["seedlink_in"]["senders"] if x["connected"]])
    time.sleep(0.3)                     # the receiver asks for live data (DATA) first
    feed(pc1)
    assert until(lambda: SID in pc3.hub.stats_snapshot())
    assert pc3.hub.stats_snapshot()[SID]["source"] == f"slin:{LO}#{pc1.install_id}"
    st = pc3.status()["seedlink_in"]
    assert st["senders"][0]["key"] == f"{LO}#{pc1.install_id}"
    assert st["listening"] and st["senders"][0]["channels"] == 1 and st["senders"][0]["stations"] == ["XX.ONE"]
    assert until(lambda: pc1.status()["seedlink_push"][0]["packets"] > 0)
    assert not pc3.status()["server"]["peers"]          # a computer that sends here is not a "client"
    # PC 1 removes it: PC 3 drops PC 1 and its channels at once (SVBYE on the connection)
    pc1.config.update_section("seedlink_server", {"clients": []})
    apply(pc1)
    assert until(lambda: SID not in pc3.hub.stats_snapshot())
    assert until(lambda: not pc3.status()["seedlink_in"]["senders"])
    assert pc1.status()["seedlink_push"] == []


def test_seedlink_removed_on_the_receiving_pc_the_sender_takes_it_out(tmp_path, engines, monkeypatch):
    monkeypatch.setattr(seedlink_push, "LOST_RETRY", 0.3)
    pc1, pc3, port = seedlink_pair(tmp_path, engines)
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    time.sleep(0.3)
    feed(pc1)
    assert until(lambda: SID in pc3.hub.stats_snapshot())
    assert pc3.remove_peer("seedlink", LO)
    assert pc3.config.get("seedlink_in")["blocked"] == [LO]
    assert until(lambda: SID not in pc3.hub.stats_snapshot())
    # PC 1 is told on its next try ("SVNO removed") and takes PC 3 out of its list
    assert until(lambda: pc1.config.get("seedlink_server")["clients"] == [], timeout=15)
    assert until(lambda: pc1.status()["seedlink_push"] == [])
    assert pc3.status()["invites"] == []             # no question about it right after the removal


def test_seedlink_to_a_pc_whose_receive_is_off_asks_its_user(tmp_path, engines, monkeypatch):
    monkeypatch.setattr(seedlink_push, "WAIT_RETRY", 0.3)
    pc1, pc3, port = seedlink_pair(tmp_path, engines, receive=False)
    assert until(lambda: push_state(pc1) == seedlink_push.WAITING)
    assert until(lambda: pc3.status()["invites"])
    (inv,) = pc3.status()["invites"]
    assert inv["want"] == "seedlink" and inv["ip"] == LO and inv["port"] == port
    assert pc3.answer_invite(inv["id"], True)
    assert pc3.config.get("seedlink_in")["enabled"] is True
    assert pc3.config.get("seedlink_in")["allowed"] == [f"{LO}#{pc1.install_id}"]     # this sender only
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    time.sleep(0.3)
    feed(pc1)
    assert until(lambda: SID in pc3.hub.stats_snapshot())
    # Stop (Sources panel): the link ends; the sender is not asked about again for a while
    pc3.set_listening("seedlink_in", False).result(10)
    assert until(lambda: push_state(pc1) in (seedlink_push.DECLINED, seedlink_push.LOST, seedlink_push.CONNECTING))
    assert until(lambda: not [x for x in pc3.status()["seedlink_in"]["senders"] if x["connected"]])
    assert until(lambda: push_state(pc1) == seedlink_push.DECLINED, timeout=15)
    assert pc3.status()["invites"] == []


def test_seedlink_receive_on_still_asks_about_each_new_sender(tmp_path, engines, monkeypatch):
    """Security review of 2.7.0: with Receive SeedLink on, a sender the user never said Yes to is
    still asked about (port 18000 may be reachable from the internet); its data never replace a
    channel of this PC's own sources; a forged goodbye datagram changes no list."""
    monkeypatch.setattr(seedlink_push, "WAIT_RETRY", 0.3)
    pc3 = make_engine(tmp_path, "pc3", seedlink_server={"enabled": True, "bind": LO, "port": 0},
                      seedlink_in={"enabled": True, "allowed": [], "blocked": []})
    engines.append(pc3)
    port = pc3.status()["server"]["port"]
    pc1 = make_engine(tmp_path, "pc1", seedlink_server={"enabled": False, "bind": LO, "port": 0,
                                                        "clients": [f"{LO}:{port}"]})
    engines.append(pc1)
    assert until(lambda: push_state(pc1) == seedlink_push.WAITING)
    assert until(lambda: pc3.status()["invites"])
    assert not pc3.status()["seedlink_in"]["senders"] and SID not in pc3.hub.stats_snapshot()
    (inv,) = pc3.status()["invites"]
    assert inv["key"] == f"{LO}#{pc1.install_id}"
    assert pc3.answer_invite(inv["id"], True)
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    # a channel PC 3 has from its own instrument is not taken from PC 1
    feed(pc3, sid="XX.OWN.00.HHZ")
    assert until(lambda: "XX.OWN.00.HHZ" in pc3.hub.stats_snapshot())
    time.sleep(0.3)
    feed(pc1, sid="XX.OWN.00.HHZ", t0=time.time() - 30, seed=9)
    feed(pc1)
    assert until(lambda: SID in pc3.hub.stats_snapshot())
    assert pc3.hub.stats_snapshot()["XX.OWN.00.HHZ"]["source"] == "src"
    assert until(lambda: pc3._pushed[f"{LO}#{pc1.install_id}"].not_used > 0)
    # forged goodbye datagrams: the connected link stays, PC 1's list stays
    pc3.call_soon(pc3._on_bye, (LO, 9), {"role": "sender", "what": "seedlink", "name": "x", "id": pc1.install_id})
    pc1.call_soon(pc1._on_bye, (LO, 9), {"role": "receiver", "what": "seedlink", "name": "x", "id": ""})
    time.sleep(0.5)
    assert pc1.config.get("seedlink_server")["clients"] == [f"{LO}:{port}"]
    assert [x["connected"] for x in pc3.status()["seedlink_in"]["senders"]] == [True]
    assert push_state(pc1) == seedlink_push.SENDING


def test_seedlink_to_a_program_that_is_not_seismoverse(tmp_path, engines):
    """A plain SeedLink server (or anything else) at that address: said so, never crashes."""
    async def plain(reader, writer):
        await reader.readline()
        writer.write(b"ERROR\r\n")
        await writer.drain()
        writer.close()

    holder = {}

    def serve():
        loop = asyncio.new_event_loop()
        holder["loop"] = loop
        srv = loop.run_until_complete(asyncio.start_server(plain, LO, 0))
        holder["port"] = srv.sockets[0].getsockname()[1]
        loop.run_forever()

    import threading
    threading.Thread(target=serve, daemon=True).start()
    assert until(lambda: "port" in holder)
    pc1 = make_engine(tmp_path, "pc1", seedlink_server={"enabled": False, "bind": LO, "port": 0,
                                                        "clients": [f"{LO}:{holder['port']}"]})
    engines.append(pc1)
    assert until(lambda: push_state(pc1) == seedlink_push.NOT_SEISMOVERSE)
    assert "not SeismoVerse 2.7.0" in pc1.status()["seedlink_push"][0]["detail"]
    holder["loop"].call_soon_threadsafe(holder["loop"].stop)


def test_gcf_to_one_pc_and_seedlink_to_another_at_the_same_time(tmp_path, engines):
    """The user's point 7: PC 1 sends GCF over UDP to PC 2 and SeedLink over TCP to PC 3."""
    pc2 = make_engine(tmp_path, "pc2", gcf_client={"enabled": True, "bind": LO, "port": 0})
    engines.append(pc2)
    rx = pc2.status()["gcf_client"]["port"]
    pc1, pc3, port = seedlink_pair(tmp_path, engines, gcf_server={"enabled": True, "bind": LO, "port": 0,
                                                                  "clients": [f"{LO}:{rx}"]})
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    time.sleep(0.3)
    feed(pc1, seconds=20)
    assert until(lambda: SID in pc2.hub.stats_snapshot() and SID in pc3.hub.stats_snapshot())
    assert pc2.hub.stats_snapshot()[SID]["source"] == f"net:{LO}"
    assert pc3.hub.stats_snapshot()[SID]["source"] == f"slin:{LO}#{pc1.install_id}"
    line = pc1.status_line()
    assert "SeedLink to 1/1 computer(s)" in line and "GCF server on UDP" in line


def test_two_seismoverse_pcs_behind_one_address_are_two_links(tmp_path, engines):
    """Review of 2.7.0: two PCs of one office (one public address) send to one receiver: two links
    side by side, each with its own channels and resume position - not one link taking turns."""
    pc3 = make_engine(tmp_path, "pc3", seedlink_server={"enabled": True, "bind": LO, "port": 0},
                      seedlink_in={"enabled": True, "allowed": [LO], "blocked": []})
    engines.append(pc3)
    port = pc3.status()["server"]["port"]
    a = make_engine(tmp_path, "pca", seedlink_server={"enabled": False, "bind": LO, "port": 0,
                                                      "clients": [f"{LO}:{port}"]})
    b = make_engine(tmp_path, "pcb", seedlink_server={"enabled": False, "bind": LO, "port": 0,
                                                      "clients": [f"{LO}:{port}"]})
    engines += [a, b]
    assert a.install_id != b.install_id
    assert until(lambda: push_state(a) == push_state(b) == seedlink_push.SENDING)
    time.sleep(0.4)
    feed(a, sid="XX.AAA.00.HHZ")
    feed(b, sid="XX.BBB.00.HHZ")
    assert until(lambda: {"XX.AAA.00.HHZ", "XX.BBB.00.HHZ"} <= set(pc3.hub.stats_snapshot()))
    snap = pc3.hub.stats_snapshot()
    assert snap["XX.AAA.00.HHZ"]["source"] == f"slin:{LO}#{a.install_id}"
    assert snap["XX.BBB.00.HHZ"]["source"] == f"slin:{LO}#{b.install_id}"
    time.sleep(1.0)
    assert push_state(a) == push_state(b) == seedlink_push.SENDING
    assert [p["connections"] for p in a.status()["seedlink_push"] + b.status()["seedlink_push"]] == [1, 1]
    assert len([x for x in pc3.status()["seedlink_in"]["senders"] if x["connected"]]) == 2
    # removing one of them leaves the other
    pc3.remove_peer("seedlink", f"{LO}#{a.install_id}")
    assert until(lambda: "XX.AAA.00.HHZ" not in pc3.hub.stats_snapshot())
    assert "XX.BBB.00.HHZ" in pc3.hub.stats_snapshot()
    assert [x["key"] for x in pc3.status()["seedlink_in"]["senders"]] == [f"{LO}#{b.install_id}"]


def test_a_computer_that_does_not_answer_never_holds_up_a_removal(tmp_path, engines):
    """Review of 2.7.0: removing (or closing with) a computer that takes the connection but never
    answers is done at once, not after the connection and answer time-outs."""
    import threading
    holder = {}

    def serve():
        s = socket.socket()
        s.bind((LO, 0))
        s.listen(4)
        holder["port"] = s.getsockname()[1]
        holder["sock"] = s
        conns = []
        while True:
            try:
                conns.append(s.accept()[0])        # taken, never answered
            except OSError:
                return
    threading.Thread(target=serve, daemon=True).start()
    assert until(lambda: "port" in holder)
    pc1 = make_engine(tmp_path, "pc1", seedlink_server={"enabled": False, "bind": LO, "port": 0,
                                                        "clients": [f"{LO}:{holder['port']}"]})
    engines.append(pc1)
    assert until(lambda: push_state(pc1) == seedlink_push.CONNECTING)
    time.sleep(0.5)                                  # it waits for the answer now
    pc1.config.update_section("seedlink_server", {"clients": []})
    t0 = time.monotonic()
    apply(pc1)
    assert time.monotonic() - t0 < 2.0
    assert pc1.status()["seedlink_push"] == []
    holder["sock"].close()


def test_station_names_come_over_gcf_and_seedlink(tmp_path, engines):
    """The user (2.7.0 on two PCs): PC 1 shows "Tetar Dam Top CH1050", PC 2 showed no description
    after a SeedLink connection. Both links now bring the names: GCF in its status blocks,
    SeedLink by asking INFO STATIONS on the same connection (also for a station that appears
    later)."""
    pc2 = make_engine(tmp_path, "pc2", gcf_client={"enabled": True, "bind": LO, "port": 0})
    engines.append(pc2)
    rx = pc2.status()["gcf_client"]["port"]
    pc1, pc3, port = seedlink_pair(tmp_path, engines, gcf_server={"enabled": True, "bind": LO, "port": 0,
                                                                  "clients": [f"{LO}:{rx}"]})
    pc1.hub.descriptions.update({"XX.ONE": "Tetar Dam Top CH1050", "XX.TWO": "Bhadar Dam"})
    assert until(lambda: push_state(pc1) == seedlink_push.SENDING)
    time.sleep(0.4)
    feed(pc1)
    assert until(lambda: pc3.hub.descriptions.get("XX.ONE") == "Tetar Dam Top CH1050")
    assert until(lambda: pc2.hub.descriptions.get("XX.ONE") == "Tetar Dam Top CH1050")
    # a station that appears later gets its name too
    feed(pc1, sid="XX.TWO.00.HHZ")
    assert until(lambda: pc3.hub.descriptions.get("XX.TWO") == "Bhadar Dam")
    assert until(lambda: pc2.hub.descriptions.get("XX.TWO") == "Bhadar Dam")
    # the sender never names a station whose data it does not send here
    pc1.hub.descriptions["XX.NOT"] = "Spoofed name"
    feed(pc1, sid="XX.ONE.00.HHN")                   # (makes the receiver ask again later)
    time.sleep(seedlink_push.INFO_QUICK + 1)
    assert "XX.NOT" not in pc3.hub.descriptions and "XX.NOT" not in pc2.hub.descriptions
    # a name this PC already has (its own source) is not replaced
    pc3.hub.descriptions["XX.THR"] = "My own name"
    pc1.hub.descriptions["XX.THR"] = "Other name"
    feed(pc1, sid="XX.THR.00.HHZ")
    assert until(lambda: "XX.THR.00.HHZ" in pc3.hub.stats_snapshot())
    time.sleep(seedlink_push.INFO_QUICK + 1)
    assert pc3.hub.descriptions["XX.THR"] == "My own name"


def test_a_sender_names_only_the_stations_it_sends():
    """Security review: the names in the sender's station list are used only for stations whose
    data come over that link (also when the name comes before the data), never for a station of
    another source."""
    from seiszone.core.seedlink_server import build_info_records
    hub = DataHub()
    link = seedlink_push.PushedLink(LO, 1, "PC-1", hub, None, None, None, key=f"{LO}#abc123")
    xml = ('<seedlink><station name="ONE" network="XX" description="Sent here"/>'
           '<station name="OWN" network="XX" description="Spoofed"/></seedlink>')
    own = mseed.encode_records("XX", "OWN", "00", "HHZ", 100.0, time.time() - 30, list(range(500)))
    for r in own:
        hub.add_record(r, "my-instrument")           # this PC's own source
    for pkt in build_info_records(xml):
        link._info_packet(pkt[2:8], pkt[8:])
    assert hub.descriptions == {}                    # nothing of this link yet
    for r in mseed.encode_records("XX", "ONE", "00", "HHZ", 100.0, time.time() - 30, list(range(500))):
        link.feed(r)
    assert hub.descriptions == {"XX.ONE": "Sent here"}
    for pkt in build_info_records(xml):              # asked again: still not the other source's station
        link._info_packet(pkt[2:8], pkt[8:])
    assert "XX.OWN" not in hub.descriptions
    # not either by sending one made-up channel of this PC's own station
    for r in mseed.encode_records("XX", "OWN", "00", "ZZZ", 100.0, time.time() - 30, list(range(500))):
        link.feed(r)
    for pkt in build_info_records(xml):
        link._info_packet(pkt[2:8], pkt[8:])
    assert "XX.OWN" not in hub.descriptions
    # the same rule for GCF status blocks
    rx = GcfReceiver(hub)
    rx._name_station("10.0.0.5", "XX.OWN", "Spoofed")
    assert "XX.OWN" not in hub.descriptions
    assert hub.may_name("XX.ONE", f"slin:{LO}#abc123") and not hub.may_name("XX.OWN", f"slin:{LO}#abc123")


def test_station_names_are_read_safely():
    xml = ('<?xml version="1.0"?><seedlink software="x"><station name="TEDT" network="CI" '
           'description="Tetar Dam Top CH1050" begin_seq="0"/><station name="KAND" network="KA" '
           'description="A &amp; B &lt;b&gt;bold&lt;/b&gt;"/><station name="NONE" network="XX" description="NONE"/>'
           '<station name="TOOLONG" network="XX" description="y"/></seedlink>')
    assert seedlink_push.station_names(xml) == {"CI.TEDT": "Tetar Dam Top CH1050", "KA.KAND": "A & B bbold/b",
                                                "XX.NONE": ""}
    assert seedlink_push.station_names("") == {} and seedlink_push.station_names("<station") == {}


# ------------------------------------------------------------------------------------------
# Listen / Stop
# ------------------------------------------------------------------------------------------
def test_listen_and_stop_each_port(tmp_path, engines):
    eng = make_engine(tmp_path, "pc", gecko={"enabled": True, "bind": LO, "ports": [0]},
                      seedlink_server={"enabled": True, "bind": LO, "port": 0},
                      gcf_client={"enabled": True, "bind": LO, "port": 0})
    engines.append(eng)
    assert eng.status()["gecko"]["listening"] and eng.status()["gcf_client"]["listening"]
    for what, check in (("gecko", lambda s: bool(s["gecko"]["listening"])),
                        ("gcf_in", lambda s: s["gcf_client"]["listening"]),
                        ("seedlink_server", lambda s: s["server"]["listening"]),
                        ("seedlink_in", lambda s: s["seedlink_in"]["listening"])):
        eng.set_listening(what, False).result(10)
        assert until(lambda: not check(eng.status())), what
        eng.set_listening(what, True).result(10)
        assert until(lambda: check(eng.status())), what
    assert eng.config.get("gecko")["enabled"] and eng.config.get("seedlink_in")["enabled"]


# ------------------------------------------------------------------------------------------
# pieces
# ------------------------------------------------------------------------------------------
def test_goodbye_messages_are_checked():
    pkt = peer_find.bye_packet("receiver", "seedlink", {"name": "PC<b>2</b>", "version": "2.7.0"}, 18000)
    info = peer_find.parse_bye(pkt)
    assert info == {"app": "SeismoVerse", "role": "receiver", "what": "seedlink", "name": "PCb2b",
                    "version": "2.7.0", "id": "", "port": 18000}
    assert peer_find.parse_bye(peer_find.bye_packet("sender", "gcf", {"id": "a1b2c3d4e5f6"}))["id"] == "a1b2c3d4e5f6"
    assert peer_find.clean_id("<script>") == "" and peer_find.clean_id("A1B2C3D4") == "a1b2c3d4"
    for bad in (b"SVBYE {", b'SVBYE {"app":"SeismoVerse","role":"boss","what":"gcf"}',
                b'SVBYE {"app":"Other","role":"sender","what":"gcf"}', b"GCFSTOP", b"SVBYE " + b"x" * 2000):
        assert peer_find.parse_bye(bad) is None
    assert seedlink_push.parse_answer(b'SVNO {"why":"removed","name":"PC-3"}\r\n') == \
        ("SVNO", {"why": "removed", "name": "PC-3"})
    assert seedlink_push.parse_answer(b"SVNO off\r\n")[1]["why"] == "off"
    assert seedlink_push.parse_answer(b"ERROR\r\n")[0] == ""
    assert seedlink_push.parse_push(seedlink_push.push_line({"name": "PC 1", "version": "2.7.0"}))["name"] == "PC 1"
    assert seedlink_push.parse_push(b"HELLO") is None


def test_a_blocked_computer_is_not_used_and_a_dropped_one_leaves_the_lists():
    hub = DataHub()
    rx = GcfReceiver(hub)
    rx.transport = type("T", (), {"sendto": lambda *a: None})()
    from seiszone.core import gcf
    rate, t0 = 100.0, time.time() - 60
    data = gcf.scream_packet(gcf.encode_block("KAND", "HN0JZ0", t0, rate, list(range(200))), 1,
                             "KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse")
    rx.datagram_received(data, ("10.0.0.5", 1567))
    assert "KA.KAND.0J.HNZ" in hub.stats_snapshot() and "10.0.0.5" in rx.senders
    assert rx.drop_sender("10.0.0.5", "test") == ["KA.KAND.0J.HNZ"]
    assert not hub.stats_snapshot() and not rx.senders
    rx.set_blocked(["10.0.0.5"])
    rx.datagram_received(data, ("10.0.0.5", 1567))
    assert not hub.stats_snapshot() and rx.refused == 1 and rx.status()["blocked"] == ["10.0.0.5"]
    assert gcf_receiver.SOURCE_PREFIX == "net:"


def test_svbye_in_a_seedlink_stream():
    """Only a link another SeismoVerse opened ends at SVBYE; an ordinary SeedLink connection
    skips it."""
    src = {"id": "s", "kind": "seedlink", "host": "h", "port": 1, "name": "n", "stations": []}
    plain = SeedLinkClient(src, DataHub())
    buf = bytearray(b"SVBYE\r\n")
    plain._consume(buf, None)
    assert buf == bytearray()
    pushed = seedlink_push.PushedLink(LO, 1, "PC-1", DataHub(), None, None, None)
    with pytest.raises(seedlink_push.SenderBye):
        pushed._consume(bytearray(b"SVBYE\r\n"), None)
    assert pushed.bye_from_sender
    part = bytearray(b"SVB")
    pushed._consume(part, None)                      # the rest is on its way: kept
    assert part == bytearray(b"SVB")
    assert socket.gethostname()
