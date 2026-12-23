"""Kelunji Geckos added with Add source (2.7.7): SeismoVerse calls the Gecko's IP address and port (its
USR-W610 is a TCP Server) instead of waiting for its call. Pretend recorders on this PC only
(tests/fake_gecko.py), several on the SAME port with an address of their own."""

import time

import pytest
from fake_gecko import FakeGecko, several
from test_gecko_gcf import gecko_capture

from seiszone import config as cfg_mod
from seiszone.core import cli, gecko, links
from seiszone.core import probe as ip
from seiszone.core.engine import Engine


def wait_for(cond, timeout=15.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            return False
        time.sleep(0.03)
    return True


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(links, "RECONNECT_DELAY", 0.2)
    monkeypatch.setattr(links, "MAX_DELAY", 0.5)
    monkeypatch.setattr(gecko, "FIRST_ANSWER", 1.0)
    return monkeypatch


@pytest.fixture
def geckos():
    """Makes pretend Geckos and switches them off after the test."""
    made = []

    def make(*a, **kw):
        made.append(FakeGecko(*a, **kw))
        return made[-1]
    make.several = lambda *a, **kw: [made.append(g) or g for g in several(*a, **kw)]
    yield make
    for g in made:
        g.close()


@pytest.fixture
def engine(tmp_path, quick):
    cfg = cfg_mod.Config(str(tmp_path / "config.json"))
    cfg.update_section("gecko", {"enabled": True, "bind": "127.0.0.1", "ports": [0]})
    for section in ("seedlink_server", "gcf_client", "gcf_server", "seedlink_in"):
        cfg.update_section(section, {"enabled": False})
    e = Engine(cfg, cfg_mod.State(str(tmp_path / "state.json")))
    e.start()
    yield e
    e.stop()


def add(engine, g, **kw):
    return engine.add_source({"kind": "gecko", "host": g.host, "port": g.port, "name": g.sitename, **kw})


def state(engine, src):
    return engine.status()["sources"].get(src["id"]) or {}


def sids(engine, src=None):
    return sorted(k for k, s in engine.hub.stats_snapshot().items() if src is None or s["source"] == src["id"])


def whole(engine, sid, g):
    """The channel has everything from the first second the recorder held until now, without a hole."""
    s = engine.hub.stats_snapshot()[sid]
    return s["first"] == g.start and time.time() - s["last_end"] < 4 and s["gaps"] == 0


# ============================================================================ one Gecko

def test_a_called_gecko_sends_its_data(engine, geckos):
    g = geckos()
    src = add(engine, g)
    assert wait_for(lambda: len(sids(engine, src)) == 3 and state(engine, src).get("sitename"))
    assert sids(engine) == ["SS.SMR03.00.HNE", "SS.SMR03.00.HNN", "SS.SMR03.00.HNZ"]
    assert g.commands == ["sampling 1", '? "sitename"']
    st = state(engine, src)
    assert (st["state"], st["serial"], st["station"], st["sitename"], st["note"]) == \
        ("receiving", "02000143", "SS.SMR03", "Tank Hill", "")
    assert st["packets"] >= 18 and st["bytes"] > 9000 and st["address"] == g.address
    assert engine.hub.descriptions["SS.SMR03"] == "Tank Hill - Kelunji Gecko 02000143"
    assert wait_for(lambda: len(g.waiting) <= 3 * 4)       # what arrived is acknowledged
    assert engine.status()["gecko"]["links"] == []         # it did not call this PC
    assert "Gecko links 1 " in engine.status_line()


def test_a_broken_line_is_called_again_and_nothing_is_missing(engine, geckos):
    g = geckos()
    src = add(engine, g)
    assert wait_for(lambda: len(sids(engine, src)) == 3)
    for n in (2, 3):
        g.drop()
        assert wait_for(lambda n=n: g.connections >= n)
    time.sleep(1.5)
    assert wait_for(lambda: all(whole(engine, s, g) for s in sids(engine, src)))


def test_a_gecko_that_is_switched_on_later_is_found(engine, geckos):
    g = geckos()
    host, port = g.host, g.port
    g.close()
    src = engine.add_source({"kind": "gecko", "host": host, "port": port})
    assert wait_for(lambda: "USR-W610" in state(engine, src).get("detail", ""), 20)
    assert state(engine, src)["state"] == "error"
    geckos(port=port)
    assert wait_for(lambda: state(engine, src).get("state") == "receiving", 20)


@pytest.mark.parametrize("answer, words", [("silent", "does not answer"), ("noise", "serial settings"),
                                           ("hub", "not a Gecko")])
def test_what_answers_is_not_a_gecko(engine, geckos, answer, words):
    g = geckos(answer=answer)
    src = add(engine, g)
    assert wait_for(lambda: words in state(engine, src).get("detail", ""))
    assert state(engine, src)["state"] == "error"
    assert wait_for(lambda: g.connections >= 2)            # it keeps trying
    assert not sids(engine)


def test_stop_start_and_reconnect(engine, geckos):
    g = geckos()
    src = add(engine, g)
    assert wait_for(lambda: state(engine, src).get("state") == "receiving")
    engine.reconnect(src["id"])
    assert wait_for(lambda: g.connections == 2 and state(engine, src).get("state") == "receiving")
    engine.set_enabled(src["id"], False)
    assert wait_for(lambda: not g._writers)
    time.sleep(0.6)
    assert g.connections == 2
    engine.set_enabled(src["id"], True)
    assert wait_for(lambda: g.connections == 3 and all(whole(engine, s, g) for s in sids(engine, src)))
    assert engine.remove_source(src["id"])
    assert wait_for(lambda: not g._writers)


def test_channels_that_were_not_ticked_are_not_used(engine, geckos):
    g = geckos(channels=("HNZ", "HNN", "HNE", "BNZ"))
    src = add(engine, g, gecko={"serial": "02000143", "skip": [["00", "HNN"], ["00", "HNE"]]})
    assert wait_for(lambda: len(sids(engine, src)) == 2 and len(g.waiting) <= 16)
    assert sids(engine) == ["SS.SMR03.00.BNZ", "SS.SMR03.00.HNZ"]


# ============================================================================ names

def test_the_naming_table_holds_for_called_geckos_too(engine, geckos):
    g = geckos()
    engine.name_gecko("02000143", {"net": "XX", "sta": "HILL", "loc": ""})
    src = add(engine, g)
    assert wait_for(lambda: len(sids(engine, src)) == 3)
    assert sids(engine) == ["XX.HILL..HNE", "XX.HILL..HNN", "XX.HILL..HNZ"]
    engine.name_gecko("0x2000143", {"sta": "TANK"})        # a new name takes the place of the old one
    assert engine.config.get("gecko", "rename") == {"02000143": {"sta": "TANK"}}
    assert wait_for(lambda: "SS.TANK.00.HNZ" in sids(engine, src))
    assert wait_for(lambda: state(engine, src)["station"] == "SS.TANK")
    engine.name_gecko("02000143", {})
    assert engine.config.get("gecko", "rename") == {}


def test_two_geckos_with_one_name_are_reported(engine, geckos):
    a, b = geckos.several(2, name=("SS", "SMR03", "00"))
    sa, sb = add(engine, a), add(engine, b)
    assert wait_for(lambda: "02000201" in state(engine, sa).get("note", "")
                    and "02000200" in state(engine, sb).get("note", ""))
    assert "same station name" in state(engine, sa)["note"]
    engine.name_gecko("02000201", {"sta": "GK02"})
    assert wait_for(lambda: not state(engine, sa)["note"] and not state(engine, sb)["note"])


def test_another_recorder_at_the_address_is_reported(engine, geckos):
    g = geckos()
    engine.name_gecko("02000999", {"sta": "OTHER"})
    src = add(engine, g, gecko={"serial": "02000999", "net": "SS", "sta": "SMR03", "loc": "00"})
    assert wait_for(lambda: "02000143" in state(engine, src).get("note", ""))
    assert sids(engine)[0].startswith("SS.SMR03.")         # never under the name of the other one


# ============================================================================ many

def test_many_geckos_on_the_same_port(engine, geckos):
    many = geckos.several(12)
    assert len({g.port for g in many}) == 1
    srcs = [add(engine, g) for g in many]
    assert len({s["id"] for s in engine.config.sources()}) == 12
    assert wait_for(lambda: all(state(engine, s).get("state") == "receiving" for s in srcs))
    assert wait_for(lambda: len(sids(engine)) == 36)
    for g, s in zip(many, srcs):
        assert sids(engine, s) == [f"SS.{g.name[1]}.00.{c}" for c in ("HNE", "HNN", "HNZ")]
    engine.set_enabled(srcs[0]["id"], False)               # one stops: the others go on
    engine.remove_source(srcs[1]["id"])
    time.sleep(1.5)
    assert wait_for(lambda: all(whole(engine, s, g) for g, src in list(zip(many, srcs))[2:] for s in sids(engine, src)))
    assert not many[0]._writers and not many[1]._writers


def test_geckos_that_call_and_geckos_that_are_called_side_by_side(engine, geckos):
    import socket
    g = geckos(serial=0x02000200, name=("SS", "GK01", "00"))
    src = add(engine, g)
    with socket.create_connection(("127.0.0.1", engine.status()["gecko"]["listening"][0]), 5) as s:
        s.sendall(gecko_capture())
        assert wait_for(lambda: len(sids(engine)) == 6)
        st = engine.status()
        assert [(x["serial"], x["station"], x["note"]) for x in st["gecko"]["links"]] == [("02000143", "SS.SMR03", "")]
        assert st["sources"][src["id"]]["station"] == "SS.GK01"
        assert "Gecko links 2 " in engine.status_line()


def test_a_program_that_receives_geckos_is_not_listed_as_a_gecko(engine):
    """Another SeismoVerse that calls this PC's Gecko port by mistake says hello like a hub."""
    import socket
    with socket.create_connection(("127.0.0.1", engine.status()["gecko"]["listening"][0]), 5) as s:
        s.sendall(gecko.make_frame(gecko.T_HUB_HELLO, 0))
        time.sleep(0.5)
        assert [x["serial"] for x in engine.status()["gecko"]["links"]] in ([], [None])


# ============================================================================ settings file

def test_a_gecko_source_in_the_settings_file():
    s = cfg_mod.validate_source({"kind": "gecko", "host": "10.8.0.5", "port": "58772"})
    assert s["port"] == 58772 and s["gecko"] == {"serial": "", "net": "", "sta": "", "loc": "", "desc": "", "skip": []}
    assert "gcf" not in s and "stations" not in s
    assert cfg_mod.source_label(s) == "10.8.0.5 10.8.0.5:58772"
    s = cfg_mod.validate_source({"kind": "gecko", "host": "h", "port": 1, "name": "Hill", "gecko": {"serial": "02000143"}})
    assert cfg_mod.source_label(s) == "Hill (Gecko 02000143) h:1"


# ============================================================================ detection

@pytest.fixture
def detect(monkeypatch):
    monkeypatch.setattr(ip, "GECKO_WAIT", 1.0)
    monkeypatch.setattr(ip, "GECKO_SAMPLE_SECONDS", 4)
    monkeypatch.setattr(ip, "WEB_RETRY_PAUSE", 0.1)
    monkeypatch.setattr(ip, "GCF_SAMPLE_SECONDS", 1)
    return monkeypatch


def test_the_gecko_port_is_recognised(geckos, detect):
    g = geckos()
    detect.setattr(ip, "GECKO_PORT", g.port)
    lines = []
    inst = ip.probe(g.address, log=lines.append)
    assert inst.found and inst.method == "gecko" and inst.port == g.port
    assert not any("SeedLink" in x or "GCF" in x for x in lines), "only Gecko is tried on its port"
    st = inst.stations[0]
    assert (st["net"], st["sta"], st["desc"]) == ("SS", "SMR03", "Tank Hill")
    assert sorted((c["loc"], c["cha"], c["rate"]) for c in st["channels"]) == \
        [("00", "HNE", 100), ("00", "HNN", 100), ("00", "HNZ", 100)]
    text = "\n".join(inst.summary_lines())
    assert "Kelunji Gecko" in text and "Serial number: 02000143" in text and "SS.SMR03" in text
    # looking must not take anything away: what it was sent is not acknowledged, so it comes again
    assert gecko.T_ACK not in g.frames and len(g.waiting) == g.made
    src = cfg_mod.validate_source(inst.to_source())
    assert (src["kind"], src["host"], src["port"], src["name"]) == ("gecko", g.host, g.port, "Tank Hill")
    assert src["gecko"] == {"serial": "02000143", "net": "SS", "sta": "SMR03", "loc": "00", "desc": "Tank Hill", "skip": []}
    some = inst.to_source(selected=["SS.SMR03.00.HNZ"])
    assert sorted(some["gecko"]["skip"]) == [["00", "HNE"], ["00", "HNN"]]
    with pytest.raises(ValueError):
        inst.to_source(selected=[])


def test_a_gecko_on_any_other_port_is_recognised(geckos, detect):
    g = geckos()
    detect.setattr(ip, "SEEDLINK_TRIES", 1)
    detect.setattr(ip, "seedlink_hello", lambda *a, **k: None)
    inst = ip.probe(g.address, log=lambda _t: None)
    assert inst.method == "gecko" and inst.found


def test_the_factory_port_of_the_adapter_is_asked_for_a_gecko_first(geckos, detect):
    g = geckos()
    detect.setattr(ip, "W610_PORT", g.port)
    asked = []
    detect.setattr(ip, "seedlink_hello", lambda *a, **k: asked.append(a))
    assert ip.probe(g.address, log=lambda _t: None).method == "gecko" and not asked


def test_a_gecko_without_data_yet(geckos, detect):
    g = geckos(records=False)
    detect.setattr(ip, "GECKO_PORT", g.port)
    inst = ip.probe(g.address, log=lambda _t: None)
    assert inst.found and inst.stations == [{"net": "SS", "sta": "SMR03", "desc": "Tank Hill", "channels": []}]
    assert cfg_mod.validate_source(inst.to_source())["gecko"]["skip"] == []


@pytest.mark.parametrize("answer, words", [("silent", "does not answer"), ("noise", "wrong speed"),
                                           ("hub", "receives Geckos")])
def test_the_notes_say_why_no_gecko_was_found(geckos, detect, answer, words):
    g = geckos(answer=answer)
    detect.setattr(ip, "GECKO_PORT", g.port)
    inst = ip.probe(g.address, log=lambda _t: None)
    assert not inst.found and words in " ".join(inst.notes)


def test_no_gecko_there_at_all(geckos, detect):
    g = geckos()
    g.close()
    detect.setattr(ip, "GECKO_PORT", g.port)
    inst = ip.probe(g.address, log=lambda _t: None)
    note = " ".join(inst.notes)
    assert not inst.found and "TCP Server" in note and "TCP Client" in note and str(g.port) in note


def test_command_line_adds_a_gecko(geckos, detect, tmp_path, capsys):
    a, b = geckos.several(2, name=("SS", "SMR03", "00"))
    detect.setattr(ip, "GECKO_PORT", a.port)
    cfg = cfg_mod.Config(str(tmp_path / "config.json"))
    assert cli.add(cfg, a.address) == 0
    assert "Added: Site 1 (Gecko 02000200) 127.0.0.2" in capsys.readouterr().out
    assert cli.add(cfg, b.address) == 0
    out = capsys.readouterr().out
    assert "SS.SMR03 is already used by 'Site 1'" in out and "Added: Site 2" in out
    assert [s["kind"] for s in cfg.sources()] == ["gecko", "gecko"]


def test_who_uses_a_station_name(tmp_path):
    cfg = cfg_mod.Config(str(tmp_path / "config.json"))
    cfg.add_source({"kind": "seedlink", "host": "a", "port": 1, "name": "Server", "stations": [{"net": "WB", "sta": "KUM"}]})
    cfg.add_source({"kind": "gcf-udp", "host": "b", "port": 1, "name": "Unit", "gcf": {"net": "CI", "sta": "TEDT"}})
    k = cfg.add_source({"kind": "gecko", "host": "c", "port": 1, "name": "Hill",
                        "gecko": {"serial": "02000143", "net": "SS", "sta": "SMR03", "loc": "00"}})
    who = gecko.name_holder
    assert who(cfg, {}, "WB", "KUM") == "'Server' (a:1)" and who(cfg, {}, "CI", "TEDT") == "'Unit' (b:1)"
    assert who(cfg, {}, "SS", "SMR03", "02000144") == "'Hill' (c:1)" and not who(cfg, {}, "SS", "SMR04", "02000144")
    assert not who(cfg, {}, "SS", "SMR03", "2000143"), "the same recorder again is no other one"
    assert not who(cfg, {}, "SS", "SMR03", "02000144", skip=k["id"])
    cfg.update_section("gecko", {"rename": {"02000143": {"sta": "HILL"}}})
    assert not who(cfg, {}, "SS", "SMR03", "02000144") and who(cfg, {}, "SS", "HILL", "02000144") == "'Hill' (c:1)"
    calls = {"gecko": {"links": [{"serial": "02000777", "station": "SS.CALL"}]}}
    assert who(cfg, calls, "SS", "CALL", "02000144") == "Gecko 02000777, which calls this PC"
    assert not who(cfg, calls, "SS", "CALL", "02000777")
    live = {"sources": {k["id"]: {"station": "SS.LIVE", "serial": "02000143"}}}
    assert who(cfg, live, "SS", "LIVE", "02000144") == "'Hill' (c:1)"


def test_the_capture_of_the_real_recorder_begins_like_the_pretend_one():
    """The order of the first frames of the real one: hello, its name, then records of the time before."""
    kinds = [f[0] for f in gecko.FrameParser().feed(gecko_capture())][:3]
    assert kinds == [gecko.T_HELLO, gecko.T_TEXT, gecko.T_MSEED]
