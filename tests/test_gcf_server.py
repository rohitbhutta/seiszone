"""SeisZone's own GCF server (core/gcf_server.py): the GCF encoder (checked with ObsPy's GCF
reader), the UDP protocol, the blocks cut from miniSEED records, live and backfilled data side
by side, the names, and SeisZone's own GCF client pulling from it. Loopback only, port 0."""

import asyncio
import os
import socket

import numpy as np
import pytest

from seiszone.config import State, validate_source
from seiszone.core import gcf, gcf_server, mseed, peer_find
from seiszone.core.gcf_link import GcfLink
from seiszone.core.gcf_server import GcfServer
from seiszone.core.hub import DataHub

T0 = 1794326400.0            # 2026-11-10 16:00:00 UTC
SID = "KA.KAND.0J.HNZ"


def records(sid, start, n, rate=100.0, seed=0, amp=3000):
    net, sta, loc, cha = sid.split(".")
    y = np.cumsum(np.random.default_rng(seed).normal(0, amp, n)).astype(np.int32)
    return mseed.encode_records(net, sta, loc, cha, rate, start, y), y


def test_encoded_blocks_read_by_obspy(tmp_path):
    from obspy import read
    y = (np.random.default_rng(3).normal(0, 1e5, 200)).astype(int)
    for rate, n, t in ((100, 200, T0), (200, 200, T0 + 1), (1000, 250, T0 + 0.25), (1, 2, T0)):
        data = gcf.encode_block("KAND", "HN0JZ0", t, rate, y[:n])
        path = tmp_path / f"b{rate}.gcf"
        path.write_bytes(data + bytes(1024 - len(data)))   # a GCF file holds 1024-byte blocks
        st = read(str(path), format="GCF")
        assert len(st) == 1 and st[0].stats.sampling_rate == rate
        assert abs(st[0].stats.starttime.timestamp - t) < 1e-6
        assert list(st[0].data) == list(y[:n])
    small = gcf.encode_block("KAND", "HN0JZ0", T0, 100, [5, 6, 7, 8])      # 8-bit differences
    assert small[14] & 7 == 4 and gcf.parse_block(small).samples == [5, 6, 7, 8]
    with pytest.raises(ValueError):
        gcf.encode_block("KAND", "HN0JZ0", T0, 100, list(range(300)))
    assert gcf.rate_code(100.0) == (100, 1) and gcf.rate_code(2000) == (179, 8) and gcf.rate_code(0.3) is None


def test_names_are_stable_and_unique(tmp_path):
    state = State(str(tmp_path / "state.json"))
    srv = GcfServer(DataHub(), state, gcf_names={"XX.PRAT.00.HHZ": ("PRAT", "PRATZ2")})
    assert srv.ids_for("KA.KAND.0J.HNZ") == ("KAND", "HN0JZ0")
    assert srv.ids_for("KA.KAND.9J.MNZ") == ("KAND", "MN9JZ0")
    assert srv.ids_for("SS.SMR03..HHZ") == ("SMR03", "HHXXZ0")
    assert srv.ids_for("XX.PRAT.00.HHZ") == ("PRAT", "PRATZ2")          # a GCF source keeps its names
    assert srv.ids_for("AB.STA.0J.HN-Z") == ("STA", "HN0JZ0")           # odd characters dropped
    assert srv.ids_for("AB.STA.0J.HNZ") == ("STA", "HN0JZ1")            # the same id: the next tap
    srv._save_ids()
    again = GcfServer(DataHub(), State(state.path))
    assert again.ids_for("AB.STA.0J.HNZ") == ("STA", "HN0JZ1")          # kept across restarts
    for sid, (system, stream) in State(state.path).get(gcf_server.STATE_KEY).items():
        assert gcf.decode_system_id(gcf.encode_id(system, system=True))[0] == system
        assert gcf.base36(gcf.encode_id(stream)) == stream


class Client(asyncio.DatagramProtocol):
    def __init__(self):
        self.got = asyncio.Queue()

    def datagram_received(self, data, addr):
        self.got.put_nowait(data)


async def _drain(q, wait=0.3):
    out = []
    while True:
        try:
            out.append(await asyncio.wait_for(q.get(), wait))
        except TimeoutError:
            return out


def _samples(blocks, stream):
    """{start: samples} of the data blocks of one stream, joined where they continue."""
    pieces = sorted((b.start, b.samples) for b in blocks if not b.is_status and b.stream_id == stream)
    out = []
    for start, s in pieces:
        if out and abs(out[-1][0] + len(out[-1][1]) / 100.0 - start) < 1e-6:
            out[-1][1].extend(s)
        else:
            out.append([start, list(s)])
    return out


def test_protocol_blocks_status_and_backfill(tmp_path):
    async def main():
        hub = DataHub()
        hub.descriptions["KA.KAND"] = "KANGSABATI DOWN"
        srv = GcfServer(hub, State(str(tmp_path / "s.json")), seedlink_port=18000)
        port = await srv.open("127.0.0.1", 0)
        loop = asyncio.get_running_loop()
        tr, cl = await loop.create_datagram_endpoint(Client, remote_addr=("127.0.0.1", port))
        tr.sendto(b"GCFPING")
        assert await asyncio.wait_for(cl.got.get(), 2) == b"GCFACKN\0"      # zero-terminated, as the
        assert not srv.clients                                               # earlier viewer answers
        tr.sendto(b"GCFSEND:B\0")                                           # as the earlier viewer asks
        assert await asyncio.wait_for(cl.got.get(), 2) == b"GCFACKN\0"      # acknowledged (2.4.0)
        assert len(srv.clients) == 1 and srv.peers()[0]["params"] == "B"
        assert "Added client 127.0.0.1" in srv.control[-1]
        # live data from 16:10:00.37 (not on a whole second), then a backfill of 16:00:00.2 - 16:01
        live, y_live = records(SID, T0 + 600.37, 6000, seed=1)
        old, y_old = records(SID, T0 + 0.2, 6000, seed=2)
        for k in range(max(len(live), len(old))):      # interleaved, like the two SeedLink connections
            if k < len(live):
                hub.add_record(live[k], "t")
            if k < len(old):
                hub.add_record(old[k], "t")
        hi, hi_y = records("KA.KAND.0J.HHZ", T0 + 600, 100, rate=2000.0, seed=4)
        srv.max_rate = 1000.0
        for r in hi:
            hub.add_record(r, "t")
        srv.tick(now=srv.clients[next(iter(srv.clients))]["last"] + 1)   # status blocks; nothing idle yet
        data = await _drain(cl.got)
        blocks = [gcf.parse_datagram(d) for d in data]
        assert all(b is not None for b in blocks)
        # every datagram numbered like the instruments' (version 45), one counter, no gaps
        trailers = [gcf.scream_trailer(d, b.size) for d, b in zip(data, blocks)]
        assert [t[0] for t in trailers] == [45] * len(data) and all(len(d) == b.size + 65 for d, b in zip(data, blocks))
        assert [t[1] for t in trailers] == list(range(trailers[0][1], trailers[0][1] + len(data)))
        # the channel's own SEED name in every datagram (2.5.0: another SeismoVerse keeps it)
        assert {t[2] for t in trailers if t[2].startswith("KAND-HN0J")} == {"KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse"}
        status = [b.status_text for b in blocks if b.is_status]
        assert len(status) == 1 and status[0].startswith("SeismoVerse ") and "KA.KAND KANGSABATI DOWN" in status[0]
        assert "seedlink=18000" in status[0] and "KAND HN0JZ0 = KA.KAND.0J.HNZ" in status[0]
        assert any("KA.KAND.0J.HHZ not sent: 2000 sps is above the limit" in c for c in srv.control)
        data_blocks = [b for b in blocks if not b.is_status]
        assert {b.system_id for b in data_blocks} == {"KAND"} and {b.stream_id for b in data_blocks} == {"HN0JZ0"}
        assert all(abs(b.start - round(b.start)) < 1e-9 for b in data_blocks)     # whole seconds
        assert max(len(b.samples) for b in data_blocks) == 200                    # 2 s at 100 sps
        got = _samples(data_blocks, "HN0JZ0")
        assert len(got) == 2                         # the backfill and the live piece, apart
        (s_old, v_old), (s_live, v_live) = got
        assert s_old == T0 + 1 and v_old == list(y_old[80:80 + len(v_old)])       # from 16:00:01.00
        assert s_live == T0 + 601 and v_live == list(y_live[63:63 + len(v_live)])  # from 16:10:01.00
        assert len(v_live) == len(y_live) - 63 - (len(y_live) - 63) % 200          # the rest waits
        # the rest of a piece goes out when it is not continued for PIECE_IDLE s
        srv.tick(now=srv.clients[next(iter(srv.clients))]["last"] + gcf_server.PIECE_IDLE + 1)
        rest = [gcf.parse_datagram(d) for d in await _drain(cl.got)]
        assert sum(len(b.samples) for b in rest if not b.is_status) == (6000 - 63) % 200 + (6000 - 80) % 200
        tr.sendto(b"GCFSTOP")
        assert await asyncio.wait_for(cl.got.get(), 2) == b"GCFACKN\0"
        await asyncio.sleep(0.05)
        assert not srv.clients and "Removed client" in srv.control[-1]
        tr.close()
        srv.close()

    asyncio.run(main())


def test_older_data_of_another_sample_rate_do_not_cost_live_samples():
    """After a change of the sample rate the fetched older data have the old one. Every such record set the
    channel up again, and the live samples waiting for their block were lost."""
    hub, sent = DataHub(), []
    srv = GcfServer(hub)
    srv.transport, srv.clients = object(), {("127.0.0.1", 9): {"blocks": 0}}
    srv._send = lambda packet, addr: sent.append(gcf.parse_datagram(packet))
    live, y = records(SID, T0, 6000, seed=1)
    live = [r for i in range(0, 6000, 130) for r in mseed.encode_records("KA", "KAND", "0J", "HNZ", 100.0, T0 + i / 100, y[i:i + 130])]
    old, _y = records(SID, T0 - 5000, 20 * len(live) * 5, rate=20.0, seed=2)
    for k, r in enumerate(live):
        srv.on_record(r)
        if k < len(old):
            srv.on_record(old[k])
    assert sum(len(b.samples) for b in sent if b.rate == 100) >= 5800
    new, _y = records(SID, T0 + 60, 2000, rate=200.0, seed=3)     # the rate changes from now on: followed
    for r in new:
        srv.on_record(r)
    assert sum(len(b.samples) for b in sent if b.rate == 200) >= 1600


def test_client_timeout_and_limit(tmp_path, monkeypatch):
    srv = GcfServer(DataHub())
    sent = []
    srv._send = lambda data, addr: sent.append((data, addr))
    srv.transport = object()
    srv.datagram_received(b"GCFSEND:B", ("10.0.0.2", 1567))
    assert ("10.0.0.2", 1567) in srv.clients
    srv.tick(now=srv.clients[("10.0.0.2", 1567)]["last"] + gcf_server.CLIENT_TIMEOUT + 1)
    assert not srv.clients and "no request" in srv.control[-1]
    monkeypatch.setattr(gcf_server, "MAX_CLIENTS", 1)
    srv.datagram_received(b"GCFSEND:B", ("10.0.0.2", 1567))
    srv.datagram_received(b"GCFSEND:B", ("10.0.0.3", 1567))
    assert list(srv.clients) == [("10.0.0.2", 1567)] and sent[-1] == (b"GCFNOSV\0", ("10.0.0.3", 1567))
    srv.transport = None


def test_seiszone_pulls_from_seiszone(tmp_path):
    """A second SeisZone (its GCF client, as for any digitiser) pulls from this one's server:
    the samples arrive unchanged under the names it maps them to."""
    async def main():
        hub = DataHub()
        srv = GcfServer(hub, State(str(tmp_path / "s.json")))
        port = await srv.open("127.0.0.1", 0)
        hub2 = DataHub()
        src = validate_source({"id": "pc1", "name": "First PC", "kind": "gcf-udp", "host": "127.0.0.1",
                               "port": port, "gcf": {"net": "KA", "sta": "KAND", "system_id": "KAND",
                                                     "map": {"HN0JZ0": ["0J", "HNZ"]}}})
        link = GcfLink(src, hub2)
        stop = asyncio.Event()
        task = asyncio.create_task(link.run(stop))
        for _ in range(50):
            await asyncio.sleep(0.05)
            if srv.clients:
                break
        assert srv.clients
        recs, y = records(SID, T0 + 0.37, 3000, seed=5)
        for r in recs:
            hub.add_record(r, "t")
        for _ in range(40):
            await asyncio.sleep(0.05)
            if hub2.stats.get(SID, {}).get("packets"):
                st = hub2.stats[SID]
                if st["last_end"] >= T0 + 30 - 2:
                    break
        stop.set()
        await asyncio.wait_for(task, 5)
        srv.close()
        segs = hub2.window(SID, T0, T0 + 40)
        return segs, y

    segs, y = asyncio.run(main())
    assert len(segs) == 1
    start, rate, got = segs[0]
    assert start == T0 + 1 and rate == 100.0
    assert np.array_equal(got, y[63:63 + len(got)]) and len(got) >= 2800


# ------------------------------------------------------------------------------------------
# computers added by hand (Data server window > GCF over UDP > Send to a computer)
# ------------------------------------------------------------------------------------------
def test_parse_client_address_and_port():
    assert gcf_server.parse_client("192.168.1.20") == ("192.168.1.20", 1567)
    assert gcf_server.parse_client(" 192.168.1.20 ", "1568") == ("192.168.1.20", 1568)
    assert gcf_server.parse_client("192.168.1.20:1600") == ("192.168.1.20", 1600)
    assert gcf_server.parse_client("192.168.1.20:1600", "1600") == ("192.168.1.20", 1600)
    for text, port, says in (("", "", "Type the other computer's IP address"),
                             ("my-pc", "", "is not an IP address"),
                             ("192.168.1.300", "", "is not an IP address"),
                             ("192.168.1.20", "abc", "from 1 to 65535"),
                             ("192.168.1.20", "70000", "from 1 to 65535"),
                             ("192.168.1.20:1600", "1567", "keep only one")):
        with pytest.raises(ValueError, match=says):
            gcf_server.parse_client(text, port)
    assert gcf_server.client_list(["10.0.0.2", "10.0.0.2:1567", "bad", "10.0.0.3:1600"]) == [
        ("10.0.0.2", 1567), ("10.0.0.3", 1600)]


def test_hand_added_client_gets_data_without_asking(tmp_path):
    """A computer added by hand never sends a request: it still gets the status and every data
    block, is never removed for being idle, keeps its data after a GCFSTOP, and goes only when
    it is removed by hand. Loopback only, random ports."""
    async def main():
        hub = DataHub()
        hub.descriptions["KA.KAND"] = "KANGSABATI DOWN"
        srv = GcfServer(hub, State(str(tmp_path / "s.json")), seedlink_port=18000)
        port = await srv.open("127.0.0.1", 0)
        loop = asyncio.get_running_loop()
        tr, cl = await loop.create_datagram_endpoint(Client, local_addr=("127.0.0.1", 0))   # only listens
        me = tr.get_extra_info("sockname")[:2]
        srv.set_fixed([me])
        assert srv.peers()[0]["fixed"] and srv.peers()[0]["address"] == f"{me[0]}:{me[1]}"
        assert "by hand" in srv.control[-1]
        recs, y = records(SID, T0, 1000, seed=5)
        for r in recs:
            hub.add_record(r, "t")
        srv.tick(now=srv.clients[me]["last"] + 1)
        blocks = [gcf.parse_datagram(d) for d in await _drain(cl.got)]
        assert any(b.is_status and "KA.KAND KANGSABATI DOWN" in b.status_text for b in blocks)
        got = _samples([b for b in blocks if not b.is_status], "HN0JZ0")
        assert got and got[0][0] == T0 and got[0][1] == list(y[:len(got[0][1])]) and len(got[0][1]) >= 800
        # never removed for being idle
        srv.tick(now=srv.clients[me]["last"] + gcf_server.CLIENT_TIMEOUT * 10)
        assert me in srv.clients
        # its GCFSTOP is answered, but it keeps getting data (only the user removes it)
        srv.datagram_received(b"GCFSTOP", me)
        assert me in srv.clients and "added by hand" in srv.control[-1]
        await _drain(cl.got)
        # the same list again changes nothing; an empty list removes it
        srv.set_fixed([me])
        assert len(srv.clients) == 1
        srv.set_fixed([])
        assert not srv.clients and "removed by hand" in srv.control[-1]
        more, _y = records(SID, T0 + 10, 400, seed=6)
        for r in more:
            hub.add_record(r, "t")
        left = [d for d in await _drain(cl.got) if d != gcf.ACKN]
        # 2.7.0: it is told it was removed (SVBYE, twice - UDP may lose one), then nothing more
        byes = [peer_find.parse_bye(d) for d in left]
        assert len(byes) == 2 and all(b and b["role"] == "sender" and b["what"] == "gcf" for b in byes)
        # a computer that asked by itself and is then added by hand stays, now kept
        tr2, cl2 = await loop.create_datagram_endpoint(Client, remote_addr=("127.0.0.1", port))
        tr2.sendto(b"GCFSEND:B")
        await asyncio.sleep(0.1)
        other = next(iter(srv.clients))
        assert not srv.clients[other].get("fixed")
        srv.set_fixed([other])
        assert srv.clients[other]["fixed"]
        tr.close()
        tr2.close()
        srv.close()

    asyncio.run(main())


def test_engine_applies_hand_added_clients(tmp_path):
    """config["gcf_server"]["clients"] reaches the running GCF server at once (apply_settings)
    and after a restart of the server; the status lists them. Loopback, random port."""
    from seiszone.config import Config
    from seiszone.core.engine import Engine
    cfg = Config(str(tmp_path / "config.json"))
    cfg.update_section("gcf_server", {"enabled": True, "bind": "127.0.0.1", "port": 0, "clients": []})
    cfg.update_section("seedlink_server", {"enabled": False})
    cfg.update_section("gecko", {"enabled": False})
    eng = Engine(cfg, State(str(tmp_path / "state.json")))
    eng.start()
    try:
        for _ in range(100):
            if eng.status()["gcf_server"]["listening"]:
                break
            __import__("time").sleep(0.05)
        assert eng.status()["gcf_server"]["listening"]
        cfg.update_section("gcf_server", {"clients": ["127.0.0.1:59999", "bad address"]})
        eng.apply_settings().result(10)
        st = eng.status()["gcf_server"]
        assert st["fixed"] == ["127.0.0.1:59999"]
        assert [(p["address"], p["fixed"]) for p in st["peers"]] == [("127.0.0.1:59999", True)]
        cfg.update_section("gcf_server", {"clients": []})
        eng.apply_settings().result(10)
        assert eng.status()["gcf_server"]["peers"] == []
    finally:
        eng.stop()


# ------------------------------------------------------------------------------------------
# 2.4.0: datagrams and replies like the earlier viewer's own server ("My Server")
# ------------------------------------------------------------------------------------------
def _fortimus_datagrams():
    import struct
    with open(os.path.join(os.path.dirname(__file__), "data", "fortimus_udp.bin"), "rb") as fh:
        d = fh.read()
    out, pos = [], 0
    while pos < len(d):
        n = struct.unpack_from(">I", d, pos)[0]
        out.append(d[pos + 4:pos + 4 + n])
        pos += 4 + n
    return out


def test_scream_datagrams_like_the_instruments():
    """The trailer that numbers each datagram: read from a real Fortimus's datagrams, written
    the same way (version 45) or as the maker's DM24 manual describes version 40."""
    real = [d for d in _fortimus_datagrams() if len(d) > 100]
    got = [gcf.scream_trailer(d, gcf.parse_block(d).size) for d in real]
    assert got[0] == (45, 69137, "A46D-ACC/Ainstrument/FMUS-A46D") and got[1] == (45, 69138, "A46D-AXL/MEMS/FMUS-A46D")
    assert [n for _v, n, _s in got] == sorted(n for _v, n, _s in got)
    block = gcf.encode_block("KAND", "HN0JZ0", T0, 100, list(range(200)))
    v45 = gcf.scream_packet(block, 0x123456, "KAND-HN0J/KA.KAND/SeismoVerse")
    assert len(v45) == len(block) + 65 and v45[:len(block)] == block                  # not padded
    assert v45[len(block):len(block) + 5] == bytes([0x2D, 0x12, 0x34, 0x56, 29])
    assert gcf.scream_trailer(v45, len(block)) == (45, 0x123456, "KAND-HN0J/KA.KAND/SeismoVerse")
    v40 = gcf.scream_packet(block, 0x123456, "KAND-HN0J/KA.KAND/SeismoVerse", version=40)
    assert len(v40) == 1024 + 53 and v40[1024:1028] == bytes([40, 1, 0x34, 0x56])     # 2-byte number
    assert gcf.scream_trailer(v40, len(block)) == (40, 0x3456, "KAND-HN0J/KA.KAND/SeismoVerse")
    for d in (v45, v40):                     # SeismoVerse's own client reads the block from both
        b = gcf.parse_datagram(d)
        assert b.stream_id == "HN0JZ0" and b.samples == list(range(200))
    assert gcf.scream_trailer(block, len(block)) is None                                # a bare block
    assert gcf.scream_packet(block, (1 << 24) + 5, "x")[len(block) + 1:len(block) + 4] == bytes([0, 0, 5])
    long_name = gcf.scream_packet(block, 1, "N" * 100)
    assert len(long_name) == len(block) + 65 and long_name[len(block) + 4] == 59 and long_name[-1:] == b"\0"


def test_replies_like_the_earlier_viewers_server(tmp_path):
    """GCFPING / GCFSEND:B / GCFSTOP (sent with or without the zero byte) are answered with
    "GCFACKN\\0"; little-endian (GCFSEND:L) is refused with "GCFNOSV\\0"; when the server stops,
    every client gets "GCFNOSV\\0" (not when the engine replaces it on the same port)."""
    srv = GcfServer(DataHub(), State(str(tmp_path / "s.json")))
    sent = []
    srv._send = lambda data, addr: sent.append((data, addr))
    srv.transport = object()
    a, b, c = ("10.0.0.2", 1567), ("10.0.0.3", 1567), ("10.0.0.4", 1567)
    srv.datagram_received(b"GCFPING\0", a)
    srv.datagram_received(b"GCFSEND:B\0", a)
    assert sent == [(b"GCFACKN\0", a), (b"GCFACKN\0", a)] and srv.clients[a]["params"] == "B"
    srv.datagram_received(b"GCFSEND\0", b)             # no byte order: big-endian
    assert srv.clients[b]["params"] == "B" and sent[-1] == (b"GCFACKN\0", b)
    srv.datagram_received(b"GCFSEND:B", a)             # a refresh is acknowledged too
    assert sent[-1] == (b"GCFACKN\0", a) and len(srv.clients) == 2
    srv.datagram_received(b"GCFSEND:L\0", c)
    assert c not in srv.clients and sent[-1] == (b"GCFNOSV\0", c) and "GCFSEND:L" in srv.control[-1]
    srv.datagram_received(b"GCFSTOP\0", b)
    assert b not in srv.clients and sent[-1] == (b"GCFACKN\0", b)
    srv.set_fixed([("192.168.0.113", 1567)])
    pulls = srv.pull_clients()
    assert list(pulls) == [a]
    del sent[:]
    srv.transport = None
    srv.close(farewell=False)
    assert sent == []
    srv2 = GcfServer(DataHub(), State(str(tmp_path / "s.json")))
    srv2._send = lambda data, addr: sent.append((data, addr))
    srv2.adopt(pulls)
    srv2.set_fixed([("192.168.0.113", 1567)])
    assert set(srv2.clients) == {a, ("192.168.0.113", 1567)} and srv2.clients[a]["blocks"] == 0
    srv2.close()
    assert sorted(sent) == sorted([(b"GCFNOSV\0", a), (b"GCFNOSV\0", ("192.168.0.113", 1567))])


def test_numbers_go_on_after_a_restart_and_status_only(tmp_path):
    """One datagram counter for all streams, kept in the State: a restarted server goes on
    where it stopped (the earlier viewer sees no false gap). "Channels up to" 0 sends only the
    status blocks, as the earlier viewer's server does with a limit of 0."""
    state = State(str(tmp_path / "s.json"))
    srv = GcfServer(DataHub(), state)
    sent = []
    srv._send = lambda data, addr: sent.append(data)
    srv.transport = object()
    srv.datagram_received(b"GCFSEND:B\0", ("10.0.0.2", 1567))
    for r in records(SID, T0, 1000)[0] + records("KA.KAND.9J.MNZ", T0, 50, rate=5.0)[0]:
        srv.on_record(r, "t")
    srv.tick(now=srv.clients[("10.0.0.2", 1567)]["last"] + 1)
    data = [d for d in sent if len(d) > 40]
    numbers = [gcf.scream_trailer(d, gcf.parse_datagram(d).size)[1] for d in data]
    assert numbers == list(range(len(data))) and srv.number == len(data)
    assert len(srv.tx) == len(data) and "#0 " in srv.tx[0] and "KAND HN0JZ0" in srv.tx[0]
    assert any("status" in line for line in srv.tx)
    srv.transport = None
    srv.close(farewell=False)
    state.flush()
    again = GcfServer(DataHub(), State(state.path), max_rate=0)
    assert again.number == len(data)
    sent.clear()
    again._send = lambda d, addr: sent.append(d)
    again.transport = object()
    again.datagram_received(b"GCFSEND:B\0", ("10.0.0.2", 1567))
    for r in records(SID, T0 + 20, 500)[0]:
        again.on_record(r, "t")
    again.tick(now=again.clients[("10.0.0.2", 1567)]["last"] + 1)
    blocks = [gcf.parse_datagram(d) for d in sent if len(d) > 40]
    assert blocks and all(b.is_status for b in blocks)                          # status only
    assert gcf.scream_trailer(sent[-1], blocks[-1].size)[1] == len(data)         # numbering goes on
    assert any("only status blocks are sent" in line for line in again.control)


def test_broadcast_addresses_can_be_sent_to(tmp_path):
    """A computer added by hand may be a broadcast address (255.255.255.255, 192.168.0.255), as
    in the earlier viewer: Windows refuses those sends (WinError 10013) unless the socket allows
    broadcast. Checked on the socket only - nothing is broadcast."""
    async def main():
        srv = GcfServer(DataHub(), State(str(tmp_path / "s.json")))
        await srv.open("127.0.0.1", 0)
        sock = srv.transport.get_extra_info("socket")
        flag = sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST)
        srv.close()
        return flag
    assert asyncio.run(main())
    assert gcf_server.parse_client("255.255.255.255") == ("255.255.255.255", 1567)
    assert gcf_server.parse_client("192.168.0.255:1568") == ("192.168.0.255", 1568)


def test_engine_keeps_pulling_computers_when_settings_change(tmp_path):
    """Apply with a new channel limit or datagram version (same port): a computer that pulls
    keeps getting data at once (no wait for its next request, no GCFNOSV); the status shows the
    version and the Block Tx lines. Loopback, random port."""
    from seiszone.config import Config
    from seiszone.core.engine import Engine
    cfg = Config(str(tmp_path / "config.json"))
    cfg.update_section("gcf_server", {"enabled": True, "bind": "127.0.0.1", "port": 0, "clients": []})
    cfg.update_section("seedlink_server", {"enabled": False})
    cfg.update_section("gecko", {"enabled": False})
    eng = Engine(cfg, State(str(tmp_path / "state.json")))
    eng.start()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(2)
    try:
        for _ in range(100):
            if eng.status()["gcf_server"]["listening"]:
                break
            __import__("time").sleep(0.05)
        st = eng.status()["gcf_server"]
        assert st["protocol"] == 45 and st["tx"] == []
        sock.sendto(b"GCFSEND:B\0", ("127.0.0.1", st["port"]))
        assert sock.recvfrom(100)[0] == b"GCFACKN\0"
        me = "%s:%d" % sock.getsockname()
        assert [p["address"] for p in eng.status()["gcf_server"]["peers"]] == [me]
        cfg.update_section("gcf_server", {"max_rate": 500, "protocol": 40})
        eng.apply_settings().result(10)
        st = eng.status()["gcf_server"]
        assert st["protocol"] == 40 and st["max_rate"] == 500
        assert [p["address"] for p in st["peers"]] == [me]          # still served, not told to stop
        sock.settimeout(0.3)
        try:
            extra = sock.recvfrom(100)[0]
        except socket.timeout:
            extra = None
        assert extra != b"GCFNOSV\0"
        cfg.update_section("gcf_server", {"enabled": False})
        eng.apply_settings().result(10)
        sock.settimeout(2)
        assert sock.recvfrom(100)[0] == b"GCFNOSV\0"                # switched off: told
    finally:
        sock.close()
        eng.stop()
