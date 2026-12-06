"""2.6.0: two SeismoVerse PCs that find each other and say what is wrong (the user's case on
2026-12-06: the first PC sent to 192.168.1.1 - its Wi-Fi router - and the second PC's Receive was
off, so nothing arrived and nothing said why). Loopback only, random ports."""

import asyncio
import socket
import time
import types

import numpy as np

from seiszone.config import Config, State
from seiszone.core import gcf, gcf_receiver, gcf_server, mseed, netinfo, peer_find
from seiszone.core.gcf_receiver import GcfReceiver
from seiszone.core.gcf_server import GcfServer
from seiszone.core.hub import DataHub

T0 = 1794326400.0
NETS = [("192.168.1.102", "255.255.255.0"), ("10.8.0.137", "255.255.255.0")]
ROUTERS = ["192.168.1.1"]


async def _until(check, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.05)
    return check()


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_addresses_that_cannot_be_the_other_pc():
    def problem(ip, bc=True):
        return netinfo.address_problem(ip, allow_broadcast=bc, nets=NETS, routers=ROUTERS)
    assert "router" in problem("192.168.1.1")                  # the user's case
    assert "this PC" in problem("192.168.1.102") and "this PC" in problem("10.8.0.137")
    assert "this PC" in problem("127.0.0.1")
    assert "network" in problem("192.168.1.0")
    assert problem("192.168.1.255") is None                    # Send: the whole network is allowed
    assert "every computer" in problem("192.168.1.255", bc=False)
    assert "everybody" in problem("255.255.255.255", bc=False)
    assert problem("192.168.1.103") is None and problem("192.168.0.113") is None
    assert "not an IP address" in problem("pc-2")


def test_this_pcs_addresses_are_read():
    ips = netinfo.local_addresses()
    assert all(not ip.startswith(("127.", "169.254.")) for ip in ips)
    assert netinfo.broadcasts()[0] == "255.255.255.255"
    for ip in netinfo.gateways():
        assert ip not in ips


def test_a_channel_too_large_for_gcf_never_stops_the_others(tmp_path):
    """2.5.0 failed every second on such a channel (log flooded, status blocks never sent)."""
    async def main():
        hub = DataHub()
        srv = GcfServer(hub, State(str(tmp_path / "s.json")))
        await srv.open("127.0.0.1", 0)
        got = []

        class Rx(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                got.append(data)
        loop = asyncio.get_running_loop()
        tr, _p = await loop.create_datagram_endpoint(Rx, local_addr=("127.0.0.1", 0))
        srv.set_fixed([tr.get_extra_info("sockname")[:2]])
        big = np.array([0, 2 ** 31 + 5] * 150, dtype=np.int64)                 # steps beyond 32 bits
        bad = types.SimpleNamespace(sid="XX.BAD..HHZ", rate=100.0, start=T0, end=T0 + 3, samples=big)
        y = np.arange(300, dtype=np.int64)
        good = types.SimpleNamespace(sid="XX.GOOD..HHZ", rate=100.0, start=T0, end=T0 + 3, samples=y)
        srv.on_record(bad)
        srv.on_record(good)
        srv.tick(now=time.time() + gcf_server.PIECE_IDLE + 1)                  # no exception, status sent
        await asyncio.sleep(0.3)
        tr.close()
        srv.close()
        return got, srv

    got, srv = asyncio.run(main())
    blocks = [gcf.parse_datagram(d) for d in got if gcf.parse_datagram(d) is not None]
    assert any(b.is_status for b in blocks)
    assert any(not b.is_status and b.samples[:3] == [0, 1, 2] for b in blocks)
    assert srv._bad.get("XX.BAD..HHZ", 0) >= 1
    assert sum("too large for GCF" in line for line in srv.control) == 1      # noted once


def test_names_from_the_network_are_cleaned():
    """A computer name is shown in a question and in labels: markup or control characters from
    another computer must never change what they say (security review of 2.6.0)."""
    evil = '<b>PC</b><a href="x">Click Yes</a>\0' + "A" * 200
    here = peer_find.parse_here(peer_find.here_packet({"name": evil, "version": "<i>9</i>",
                                                       "stations": ["KA.KAND", "<img src=x>"]}))
    assert "<" not in here["name"] and ">" not in here["name"] and len(here["name"]) <= peer_find.NAME_MAX
    assert here["version"] == "i9i" and here["stations"] == ["KA.KAND", "img srcx"]
    inv = peer_find.parse_invite(peer_find.invite_packet("receive", {"name": evil}, 1567))
    assert "<" not in inv["name"] and len(inv["name"]) <= peer_find.NAME_MAX
    assert peer_find.clean_name("LAB-PC_2.local") == "LAB-PC_2.local"


def test_find_lists_the_seismoverse_pcs():
    about = {"version": "2.6.0", "name": "PC-2", "send": False, "receive": True, "send_port": 1567,
             "receive_port": 1568, "stations": ["KA.KAND"], "channels": 6}

    async def main():
        listener = peer_find.PeerListener(lambda: about)
        port = await listener.open("127.0.0.1", 0)
        loop = asyncio.get_running_loop()
        found = await loop.run_in_executor(None, lambda: peer_find.find(
            port, timeout=1.0, targets=["127.0.0.1"], broadcast=False, bind="127.0.0.1", own=[]))
        listener.close()
        return found

    (pc,) = asyncio.run(main())
    assert pc["ip"] == "127.0.0.1" and pc["name"] == "PC-2" and pc["receive"] and not pc["send"]
    assert pc["receive_port"] == 1568 and pc["stations"] == ["KA.KAND"] and pc["channels"] == 6


def test_send_list_says_what_answers_and_asks_receive_on(tmp_path):
    """A computer added by hand is asked "who is there?" on its find port: SeismoVerse with
    Receive off is asked to switch it on (once), and the list says so; then "receives"."""
    state = {"receive": False}
    invites = []

    async def main():
        listener = peer_find.PeerListener(lambda: {"name": "PC-2", "version": "2.6.0", "send": False,
                                                   "receive": state["receive"]},
                                          lambda addr, info: invites.append(info))
        lport = await listener.open("127.0.0.1", 0)
        srv = GcfServer(DataHub(), State(str(tmp_path / "s.json")))
        await srv.open("127.0.0.1", 0)
        srv.find_port = lport
        pc2 = ("127.0.0.1", 41567)
        srv.set_fixed([pc2])                              # asked at once
        assert await _until(lambda: srv.check_state(pc2)["state"] == "receive off")
        assert await _until(lambda: len(invites) == 1)
        assert invites[0]["want"] == "receive" and invites[0]["port"] == 41567
        assert any("Receive is off" in line for line in srv.control)
        srv._check(time.time())                           # asked again: no second request (INVITE_EVERY)
        await asyncio.sleep(0.3)
        assert len(invites) == 1
        state["receive"] = True
        srv._check(time.time())
        assert await _until(lambda: srv.check_state(pc2)["state"] == "receiving")
        peer = srv.peers()[0]
        assert peer["check"] == {"state": "receiving", "name": "PC-2", "version": "2.6.0"}
        listener.close()
        srv.close()
        # nothing answers at an address (the router): "no answer" after a while, noted once
        srv2 = GcfServer(DataHub(), State(str(tmp_path / "s2.json")))
        await srv2.open("127.0.0.1", 0)
        srv2.find_port = _free_udp_port()
        srv2.set_fixed([("127.0.0.1", 41568)])
        later = time.time() + gcf_server.NO_ANSWER_AFTER + 1
        assert srv2.check_state(("127.0.0.1", 41568), later)["state"] == "no answer"
        srv2._check(later)
        srv2._check(later + 20)
        srv2.close()
        return srv2.control

    control = asyncio.run(main())
    assert sum("no SeismoVerse answers at this address" in line for line in control) == 1


def test_receiver_says_send_is_off_and_asks_it_on(tmp_path):
    invites = []

    async def main():
        listener = peer_find.PeerListener(lambda: {"name": "PC-1", "send": False, "receive": False},
                                          lambda addr, info: invites.append(info))
        lport = await listener.open("127.0.0.1", 0)
        rx = GcfReceiver(DataHub())
        await rx.open("127.0.0.1", 0)
        rx.find_port = lport
        rx.set_servers([("127.0.0.1", 41569)])            # nothing sends there
        rx.tick()                                         # asks who is there at once
        assert await _until(lambda: invites and rx.status()["asked"][0]["state"] == gcf_receiver.SEND_OFF)
        st = rx.status()["asked"][0]
        listener.close()
        await rx.close()
        return st

    st = asyncio.run(main())
    assert st["name"] == "PC-1" and invites[0]["want"] == "send" and invites[0]["port"] == 41569


def test_engine_answers_find_and_switches_on_at_the_users_yes(tmp_path, monkeypatch):
    """The find port answers with this PC's state; a request waits for the user's answer: Yes
    switches Receive on (on the requested port), No keeps it off and is remembered."""
    from seiszone.core.engine import Engine
    monkeypatch.setenv("SEISZONE_FIND", "on")
    cfg = Config(str(tmp_path / "c.json"))
    cfg.update_section("seedlink_server", {"enabled": False})
    cfg.update_section("gecko", {"enabled": False})
    cfg.update_section("gcf_client", {"enabled": False, "bind": "127.0.0.1", "port": 0})
    cfg.update_section("gcf_server", {"enabled": False, "bind": "127.0.0.1", "port": 0})
    cfg.update_section("find", {"enabled": True, "bind": "127.0.0.1", "port": 0})
    eng = Engine(cfg, State(str(tmp_path / "st.json")))
    eng.start()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(3)
    try:
        st = eng.status()["find"]
        assert st["listening"] and st["port"]
        fport = st["port"]
        s.sendto(peer_find.FIND, ("127.0.0.1", fport))
        info = peer_find.parse_here(s.recvfrom(4096)[0])
        assert info["name"] == socket.gethostname() and not info["receive"] and not info["send"]
        rport = _free_udp_port()
        s.sendto(peer_find.invite_packet("receive", {"name": "PC-1"}, rport), ("127.0.0.1", fport))
        deadline = time.monotonic() + 5
        while not eng.status()["invites"] and time.monotonic() < deadline:
            time.sleep(0.05)
        (inv,) = eng.status()["invites"]
        assert inv["want"] == "receive" and inv["name"] == "PC-1" and inv["port"] == rport
        s.sendto(peer_find.invite_packet("receive", {"name": "PC-1"}, rport), ("127.0.0.1", fport))
        time.sleep(0.3)
        assert len(eng.status()["invites"]) == 1                 # a repeat is not shown twice
        assert eng.answer_invite(inv["id"], True)
        deadline = time.monotonic() + 5
        while not eng.status()["gcf_client"]["listening"] and time.monotonic() < deadline:
            time.sleep(0.05)
        rx = eng.status()["gcf_client"]
        assert rx["listening"] and rx["port"] == rport and cfg.get("gcf_client")["enabled"] is True
        assert eng.status()["invites"] == []
        # Send asked for: No - not switched on, and the same request is not shown again
        s.sendto(peer_find.invite_packet("send", {"name": "PC-3"}, 1567), ("127.0.0.1", fport))
        deadline = time.monotonic() + 5
        while not eng.status()["invites"] and time.monotonic() < deadline:
            time.sleep(0.05)
        (inv,) = eng.status()["invites"]
        assert not eng.answer_invite(inv["id"], False)
        s.sendto(peer_find.invite_packet("send", {"name": "PC-3"}, 1567), ("127.0.0.1", fport))
        time.sleep(0.3)
        assert eng.status()["invites"] == [] and not eng.status()["gcf_server"]["listening"]
    finally:
        s.close()
        eng.stop()


def test_a_closed_port_never_makes_the_server_or_receiver_deaf(tmp_path):
    """Windows answers a datagram to a closed port with "connection reset" on the next receive;
    Python's loop then stopped reading the socket for good (2.5.0): the server no longer heard
    requests, the receiver no longer got data. netinfo.udp_socket switches that report off."""
    async def main():
        hub = DataHub()
        srv = GcfServer(hub, State(str(tmp_path / "s.json")))
        sport = await srv.open("127.0.0.1", 0)
        rx = GcfReceiver(DataHub())
        rport = await rx.open("127.0.0.1", 0)
        closed = _free_udp_port()
        srv.set_fixed([("127.0.0.1", closed)])           # nothing listens there
        rx.set_servers([("127.0.0.1", closed)])          # nothing answers there
        recs = mseed.encode_records("KA", "KAND", "0J", "HNZ", 100.0, T0, np.arange(1000, dtype=np.int32))
        for r in recs:
            hub.add_record(r, "t")
        await asyncio.sleep(0.5)                         # the "port unreachable" reports come in
        loop = asyncio.get_running_loop()
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.setblocking(False)
        s.sendto(b"GCFPING\0", ("127.0.0.1", sport))
        reply = await asyncio.wait_for(loop.sock_recv(s, 100), 3)
        s.sendto(peer_find.FIND, ("127.0.0.1", rport))
        here = await asyncio.wait_for(loop.sock_recv(s, 4096), 3)
        s.close()
        await rx.close()
        srv.close()
        return reply, here

    reply, here = asyncio.run(main())
    assert reply == gcf.ACKN and peer_find.parse_here(here)["receive"] is True
