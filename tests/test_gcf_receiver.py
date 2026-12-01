"""Two SeismoVerse PCs connected through the Data server (2.5.0): one sends with its GCF server
(core/gcf_server.py), the other receives with its GCF receiver (core/gcf_receiver.py) - pushed
to it ("Send to a computer") or asked for ("Ask a computer for its data"), with the channels'
own names. Loopback only, random ports."""

import asyncio
import socket
import time

import numpy as np

from seiszone.config import Config, State
from seiszone.core import gcf, gcf_receiver, mseed
from seiszone.core.gcf_receiver import GcfReceiver, seed_name
from seiszone.core.gcf_server import GcfServer, source_name
from seiszone.core.hub import DataHub

T0 = 1794326400.0            # 2026-11-10 16:00:00 UTC
SID = "KA.KAND.0J.HNZ"
SID2 = "KA.KAND.0J.HNN"


def records(sid, start, n, rate=100.0, seed=0, amp=3000):
    net, sta, loc, cha = sid.split(".")
    y = np.cumsum(np.random.default_rng(seed).normal(0, amp, n)).astype(np.int32)
    return mseed.encode_records(net, sta, loc, cha, rate, start, y), y


async def _until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.05)
    return check()


def _feed(hub, sid, start, n, seed):
    recs, y = records(sid, start, n, seed=seed)
    for r in recs:
        hub.add_record(r, "seedlink-1")
    return y


def test_names_travel_in_every_datagram():
    assert source_name(SID, ("KAND", "HN0JZ0")) == "KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse"
    assert seed_name("KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse") == SID
    assert seed_name("SMR03-HHXXZ0/SS.SMR03..HHZ/SeismoVerse") == "SS.SMR03..HHZ"
    assert seed_name("A46D-ACC/Ainstrument/FMUS-A46D") is None          # an instrument's own name
    assert seed_name("KAND-HN0J/KA.KAND/SeismoVerse") is None           # NET.STA only
    # a name too long for the trailer keeps NET.STA (the receiver then uses the status blocks)
    long = source_name("ABCDEFGH.ABCDEFGHIJ.ABCDEFGH.ABCDEFGH", ("ABCDEF", "ABCDEF"))
    assert len(long) <= 47 and seed_name(long) is None


def test_pushed_data_keep_their_names_and_samples(tmp_path):
    """PC 1 has PC 2 in "Send to a computer"; PC 2 receives without asking: the same channel
    names, the same samples, the site name from the status block."""
    async def main():
        hub1, hub2 = DataHub(), DataHub()
        hub1.descriptions["KA.KAND"] = "KANGSABATI DOWN"
        srv = GcfServer(hub1, State(str(tmp_path / "s.json")), seedlink_port=18000)
        await srv.open("127.0.0.1", 0)
        rx = GcfReceiver(hub2)
        rport = await rx.open("127.0.0.1", 0)
        srv.set_fixed([("127.0.0.1", rport)])
        y = _feed(hub1, SID, T0 + 0.37, 3000, 5)
        y2 = _feed(hub1, SID2, T0 + 0.37, 3000, 6)
        srv.tick(now=time.time() + 1)                  # the status block
        assert await _until(lambda: hub2.stats.get(SID, {}).get("last_end", 0) >= T0 + 28
                            and hub2.stats.get(SID2, {}).get("last_end", 0) >= T0 + 28
                            and "KA.KAND" in hub2.descriptions)
        st = rx.status()
        await rx.close()
        srv.close()
        return hub2, y, y2, st

    hub2, y, y2, st = asyncio.run(main())
    assert set(hub2.stream_ids()) == {SID, SID2}            # the names of PC 1, not XX.KAND...
    for sid, want in ((SID, y), (SID2, y2)):
        segs = hub2.window(sid, T0, T0 + 40)
        assert len(segs) == 1
        start, rate, got = segs[0]
        assert start == T0 + 1 and rate == 100.0           # the first whole second
        assert np.array_equal(got, want[63:63 + len(got)]) and len(got) >= 2700
        assert hub2.stats[sid]["source"] == "net:127.0.0.1"
    assert hub2.descriptions["KA.KAND"] == "KANGSABATI DOWN"
    (sender,) = st["senders"]
    assert sender["ip"] == "127.0.0.1" and not sender["asked"] and sender["sending"]
    assert sender["stations"] == {"KA.KAND": "KANGSABATI DOWN"} and sender["channels"] == 2
    assert sender["software"].startswith("SeismoVerse ")
    assert any("Data from 127.0.0.1" in line for line in st["control"])


def test_asked_for_and_stopped(tmp_path):
    """PC 2 asks PC 1 (GCFPING + GCFSEND:B from its receiving port): PC 1 lists it as a computer
    that pulls, the data come, the state says so; removed, PC 2 sends GCFSTOP and PC 1 stops."""
    async def main():
        hub1, hub2 = DataHub(), DataHub()
        srv = GcfServer(hub1, State(str(tmp_path / "s.json")))
        sport = await srv.open("127.0.0.1", 0)
        rx = GcfReceiver(hub2)
        rport = await rx.open("127.0.0.1", 0)
        rx.set_servers([("127.0.0.1", sport)])
        assert rx.status()["asked"][0]["state"] == gcf_receiver.ASKING
        assert await _until(lambda: ("127.0.0.1", rport) in srv.clients)
        assert not srv.clients[("127.0.0.1", rport)].get("fixed")       # it asked by itself
        assert await _until(lambda: rx.asked[("127.0.0.1", sport)]["answer"] > 0)
        assert rx.status()["asked"][0]["state"] == gcf_receiver.ANSWERED
        y = _feed(hub1, SID, T0, 1000, 7)
        assert await _until(lambda: hub2.stats.get(SID, {}).get("last_end", 0) >= T0 + 8)
        asked = rx.status()["asked"][0]
        assert asked["state"] == gcf_receiver.RECEIVING and asked["blocks"] > 0
        assert rx.status()["senders"][0]["asked"]
        rx.set_servers([])
        assert await _until(lambda: not srv.clients)
        assert "Removed client" in srv.control[-1] and "GCFSTOP" in srv.control[-1]
        await rx.close()
        srv.close()
        return hub2, y

    hub2, y = asyncio.run(main())
    (start, _rate, got), = hub2.window(SID, T0, T0 + 20)
    assert start == T0 and np.array_equal(got, y[:len(got)]) and len(got) >= 800


def test_states_of_a_computer_asked_for_data():
    a = {"since": 100.0, "asked": 100.0, "answer": 0.0, "refused": False, "last": 0.0, "blocks": 0}
    state = GcfReceiver.asked_state
    assert state(a, 105) == gcf_receiver.ASKING
    assert state(a, 100 + gcf_receiver.ANSWER_WAIT + 1) == gcf_receiver.NO_ANSWER
    a["answer"] = 103.0
    assert state(a, 110) == gcf_receiver.ANSWERED
    assert state(a, 100 + gcf_receiver.SILENT + 1) == gcf_receiver.NO_DATA
    a["last"] = 200.0
    assert state(a, 210) == gcf_receiver.RECEIVING
    a["refused"] = True
    assert state(a, 200 + gcf_receiver.SILENT + 1) == gcf_receiver.REFUSED


def test_one_port_for_send_and_receive(tmp_path):
    """PC 2 sends AND receives on one port (as the earlier viewer does): its server still
    answers requests, and the data and answers of PC 1 reach its receiver."""
    async def main():
        hub1, hub2 = DataHub(), DataHub()
        srv1 = GcfServer(hub1, State(str(tmp_path / "s1.json")))
        port1 = await srv1.open("127.0.0.1", 0)
        srv2 = GcfServer(hub2, State(str(tmp_path / "s2.json")))
        port2 = await srv2.open("127.0.0.1", 0)
        rx = GcfReceiver(hub2)
        rx.attach(srv2, port2)
        assert srv2.receiver is rx and rx.status()["shared"]
        rx.set_servers([("127.0.0.1", port1)])            # asked from the shared port
        assert await _until(lambda: ("127.0.0.1", port2) in srv1.clients)
        _feed(hub1, SID, T0, 1000, 8)
        assert await _until(lambda: hub2.stats.get(SID, {}).get("last_end", 0) >= T0 + 8)
        # a third computer asks PC 2: its server answers
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.setblocking(False)
        loop = asyncio.get_running_loop()
        s.sendto(b"GCFPING\0", ("127.0.0.1", port2))
        reply = await asyncio.wait_for(loop.sock_recv(s, 100), 3)
        s.close()
        await rx.close()
        assert srv2.receiver is None and srv2.transport is not None   # the server keeps its port
        srv1.close()
        srv2.close()
        return reply

    assert asyncio.run(main()) == gcf.ACKN


def test_own_channels_are_not_taken_from_the_network(tmp_path):
    """A channel this PC receives from its own source stays from that source: the network copy
    is not used (no data twice, no channels sent back and forth between two PCs)."""
    async def main():
        hub1, hub2 = DataHub(), DataHub()
        srv = GcfServer(hub1, State(str(tmp_path / "s.json")))
        await srv.open("127.0.0.1", 0)
        rx = GcfReceiver(hub2)
        rport = await rx.open("127.0.0.1", 0)
        _feed(hub2, SID, time.time() - 30, 500, 1)           # PC 2's own instrument, live
        srv.set_fixed([("127.0.0.1", rport)])
        _feed(hub1, SID, T0, 1000, 2)
        _feed(hub1, SID2, T0, 1000, 3)
        assert await _until(lambda: hub2.stats.get(SID2, {}).get("last_end", 0) >= T0 + 8)
        st = rx.status()
        await rx.close()
        srv.close()
        return hub2, st

    hub2, st = asyncio.run(main())
    assert hub2.stats[SID]["source"] == "seedlink-1" and hub2.stats[SID]["first"] > T0 + 1000
    assert hub2.stats[SID2]["source"] == "net:127.0.0.1"
    assert st["senders"][0]["skipped"] > 0
    assert any("from its own source" in line for line in st["control"])


def test_data_while_not_receiving_and_requests_while_not_sending(tmp_path):
    """Data sent to a PC that does not receive are noted on its Send side (why nothing shows);
    a PC that only receives answers a request for data with GCFNOSV."""
    async def main():
        srv = GcfServer(DataHub(), State(str(tmp_path / "s.json")))
        sport = await srv.open("127.0.0.1", 0)
        rx = GcfReceiver(DataHub())
        rport = await rx.open("127.0.0.1", 0)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.setblocking(False)
        loop = asyncio.get_running_loop()
        block = gcf.scream_packet(gcf.encode_block("KAND", "HN0JZ0", T0, 100, list(range(200))), 1,
                                  source_name(SID, ("KAND", "HN0JZ0")))
        s.sendto(block, ("127.0.0.1", sport))
        s.sendto(b"GCFSEND:B\0", ("127.0.0.1", rport))
        reply = await asyncio.wait_for(loop.sock_recv(s, 100), 3)
        await asyncio.sleep(0.2)
        s.close()
        notes = list(srv.control), list(rx.control)
        await rx.close()
        srv.close()
        return reply, notes

    reply, (server_notes, rx_notes) = asyncio.run(main())
    assert reply == gcf.NOSV
    assert any("does not receive" in line for line in server_notes)
    assert any("Send (the GCF server) is off here" in line for line in rx_notes)


def _engine(tmp_path, name, gcf_server=None, gcf_client=None):
    from seiszone.core.engine import Engine
    cfg = Config(str(tmp_path / f"{name}.json"))
    cfg.update_section("seedlink_server", {"enabled": False})
    cfg.update_section("gecko", {"enabled": False})
    cfg.update_section("gcf_server", dict({"enabled": False, "bind": "127.0.0.1", "port": 0, "clients": []},
                                          **(gcf_server or {})))
    cfg.update_section("gcf_client", dict({"enabled": False, "bind": "127.0.0.1", "port": 0, "servers": []},
                                          **(gcf_client or {})))
    eng = Engine(cfg, State(str(tmp_path / f"{name}-state.json")))
    return cfg, eng


def _wait(check, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return check()


def test_two_seismoverse_engines(tmp_path):
    """Two engines as on two PCs: PC 2 asks PC 1, then PC 1 also pushes to PC 2 (used once);
    PC 2's receiving switched off tells PC 1 to stop; on one port PC 2 sends and receives."""
    cfg1, eng1 = _engine(tmp_path, "pc1", gcf_server={"enabled": True})
    eng1.start()
    try:
        assert _wait(lambda: eng1.status()["gcf_server"]["listening"])
        port1 = eng1.status()["gcf_server"]["port"]
        cfg2, eng2 = _engine(tmp_path, "pc2", gcf_client={"enabled": True, "servers": [f"127.0.0.1:{port1}"]})
        eng2.start()
        try:
            st2 = eng2.status()["gcf_client"]
            assert st2["listening"] and not st2["shared"] and st2["servers"] == [f"127.0.0.1:{port1}"]
            port2 = st2["port"]
            assert _wait(lambda: [p["address"] for p in eng1.status()["gcf_server"]["peers"]] == [f"127.0.0.1:{port2}"])
            recs, y = records(SID, T0, 2000, seed=9)
            for r in recs:
                eng1.call_soon(eng1.hub.add_record, r, "seedlink-1")
            assert _wait(lambda: eng2.hub.stats.get(SID, {}).get("last_end", 0) >= T0 + 18)
            st2 = eng2.status()["gcf_client"]
            assert st2["asked"][0]["state"] == gcf_receiver.RECEIVING
            assert "GCF receiver on UDP" in eng2.status_line()
            # PC 1 also sends to PC 2 by hand: the same blocks come twice, used once
            cfg1.update_section("gcf_server", {"clients": [f"127.0.0.1:{port2}"]})
            eng1.apply_settings().result(10)
            peers = eng1.status()["gcf_server"]["peers"]
            assert [(p["address"], p["fixed"]) for p in peers] == [(f"127.0.0.1:{port2}", True)]
            more, y2 = records(SID, T0 + 20, 1000, seed=10)
            for r in more:
                eng1.call_soon(eng1.hub.add_record, r, "seedlink-1")
            assert _wait(lambda: eng2.hub.stats.get(SID, {}).get("last_end", 0) >= T0 + 28)
            (start, _rate, got), = eng2.hub.window(SID, T0, T0 + 40)
            assert start == T0 and np.array_equal(got, np.concatenate([y, y2])[:len(got)])
            # PC 2 switches receiving off: PC 1 is told to stop (only the hand-added entry stays)
            cfg1.update_section("gcf_server", {"clients": []})
            eng1.apply_settings().result(10)
            cfg2.update_section("gcf_client", {"enabled": False})
            eng2.apply_settings().result(10)
            assert not eng2.status()["gcf_client"]["listening"]
            assert _wait(lambda: eng1.status()["gcf_server"]["peers"] == [])
            # PC 2 sends and receives on one port, like the earlier viewer
            cfg2.update_section("gcf_server", {"enabled": True, "port": 0})
            cfg2.update_section("gcf_client", {"enabled": True, "port": 0})
            eng2.apply_settings().result(10)
            st2 = eng2.status()
            assert st2["gcf_server"]["listening"] and st2["gcf_client"]["listening"]
            assert st2["gcf_client"]["shared"] and st2["gcf_client"]["port"] == st2["gcf_server"]["port"]
            assert _wait(lambda: len(eng1.status()["gcf_server"]["peers"]) == 1)
        finally:
            eng2.stop()
    finally:
        eng1.stop()


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_send_switched_on_and_off_beside_receive_on_one_port(tmp_path):
    """Receive holds the port; Send switched on for the same port takes it over (shared), and
    switched off gives it back to Receive - no "port in use" on the way (the closed socket is
    freed before the port is opened again)."""
    port = _free_udp_port()
    cfg, eng = _engine(tmp_path, "pc", gcf_client={"enabled": True, "port": port})
    eng.start()
    try:
        st = eng.status()
        assert st["gcf_client"]["listening"] and st["gcf_client"]["port"] == port and not st["gcf_client"]["shared"]
        for on in (True, False, True):
            cfg.update_section("gcf_server", {"enabled": on, "port": port})
            eng.apply_settings().result(10)
            st = eng.status()
            assert st["gcf_client"]["error"] == "" and st["gcf_server"]["error"] == ""
            assert st["gcf_client"]["listening"] and st["gcf_client"]["port"] == port
            assert st["gcf_client"]["shared"] is on and st["gcf_server"]["listening"] is on
    finally:
        eng.stop()
