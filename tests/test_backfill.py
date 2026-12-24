"""Older data after connecting an instrument (2.7.6). Asked by the user: "the viewer is showing the
waveforms from connecting the device only". Each test is one way that happened, reproduced with a
pretend instrument (tests/fake_unit.py) on 127.0.0.1."""

import asyncio
import time

import numpy as np
import pytest

from fake_unit import CHANS, NET, RATE, STA, SYSTEM, BadLine, Unit, covered, value, wrong_samples
from seiszone.config import State
from seiszone.core import card_fill, gcf_link, links, mseed, probe, seedlink_client
from seiszone.core.coverage import Spans, common
from seiszone.core.gcf_link import GcfLink
from seiszone.core.hub import DataHub
from seiszone.core.seedlink_client import SeedLinkClient

SID = f"{NET}.{STA}.0J.HNZ"
SIDS = [f"{NET}.{STA}.0J.{c}" for c in CHANS]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(links, "RECONNECT_DELAY", 0.2)
    monkeypatch.setattr(seedlink_client, "BACKFILL_SECONDS", 6 * 3600)
    monkeypatch.setattr(seedlink_client, "BACKFILL_IDLE", 2.0)
    monkeypatch.setattr(seedlink_client, "BACKFILL_RETRY", 0.2)
    monkeypatch.setattr(card_fill, "SETTLE", 0.5)
    monkeypatch.setattr(card_fill, "PAUSE", 0.01)
    monkeypatch.setattr(card_fill, "LOOK_AGAIN", 0.5)
    monkeypatch.setattr(card_fill, "RETRY", (1.0, 1.0, 1.0, 1.0))
    monkeypatch.setattr(gcf_link, "RECOVER_WAIT", 0.3)


def source(unit, kind="seedlink", stations=True):
    if kind == "seedlink":
        return {"id": "s1", "name": "HEM", "kind": kind, "host": "127.0.0.1", "port": unit.port,
                "stations": [{"net": NET, "sta": STA, "selectors": []}] if stations else []}
    return {"id": "s1", "name": "HEM", "kind": kind, "host": "127.0.0.1", "port": unit.gcf_port,
            "gcf": {"net": NET, "sta": STA, "system_id": SYSTEM,
                    "map": {f"{STA}{c[2]}0": ["0J", c] for c in CHANS}}}


async def until(cond, timeout, what=""):
    end = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < end, f"not reached in {timeout} s: {what() if callable(what) else what}"
        await asyncio.sleep(0.05)


def run(tmp_path, monkeypatch, unit_args, cond, timeout=25, kind="seedlink", stations=True, state=None, hub=None,
        after=None):
    """Connect to a pretend unit until cond(hub, unit, link) holds. Returns (hub, unit, link, state)."""
    hub = hub or DataHub(buffer_seconds=8 * 3600)
    state = state or State(str(tmp_path / "state.json"))

    async def main():
        async with Unit(**unit_args) as unit:
            monkeypatch.setattr(probe, "HTTP_PORT", unit.http_port)
            cls = SeedLinkClient if kind == "seedlink" else GcfLink
            link = cls(source(unit, kind, stations), hub, state)
            stop = asyncio.Event()
            task = asyncio.ensure_future(link.run(stop))
            try:
                await until(lambda: cond(hub, unit, link), timeout,
                            lambda: f"{[round(covered(hub, s, unit.t0 - 3600, unit.t0), 2) for s in SIDS]} "
                                    f"{link.detail}")
                if after is not None:
                    await after(hub, unit, link)
            finally:
                stop.set()
                await asyncio.wait_for(task, 5)
            return hub, unit, link, state
    return asyncio.run(main())


def filled(hours, share=0.999):
    return lambda hub, unit, link: all(covered(hub, s, unit.t0 - hours * 3600 + 2, unit.t0) >= share for s in SIDS)


# ---------------------------------------------------------------------- what is held, exactly

def test_spans_know_exactly_what_is_missing():
    s = Spans()
    s.add(100.0, 110.0, 0.02)
    s.add(110.01, 120.0, 0.02)                  # continues it (within half a sample)
    s.add(130.0, 140.0, 0.02)
    s.add(125.0, 128.0, 0.02)                   # late data in between
    assert s.list() == [(100.0, 120.0), (125.0, 128.0), (130.0, 140.0)]
    assert s.holes(90.0, 140.0, 0.5) == [(90.0, 100.0), (120.0, 125.0), (128.0, 130.0)]
    assert s.holes(105.0, 131.0, 3.0) == [(120.0, 125.0)]
    s.add(119.0, 131.0, 0.02)
    assert s.list() == [(100.0, 140.0)] and s.holes(100.0, 140.0, 0.1) == []
    s.drop_before(130.0)
    assert s.list() == [(130.0, 140.0)]
    assert Spans.load([[1, 2], [5, 9]]).list() == [(1.0, 2.0), (5.0, 9.0)]
    assert Spans().holes(3.0, 7.0, 0.5) == [(3.0, 7.0)]


def test_common_holes():
    assert common([(0, 10), (20, 30)], [(5, 25)]) == [(5, 10), (20, 25)]
    assert common([(0, 10)], [(10, 20)]) == [] and common([], [(1, 2)]) == []


# ---------------------------------------------------------------------- SeedLink

def test_the_newest_data_come_first_over_a_slow_line(tmp_path, monkeypatch):
    """Five hours at the speed of a slow VPN take minutes. The minutes before the connection, which
    a viewer shows, must be there at once - not at the very end."""
    def recent(hub, unit, link):
        return all(covered(hub, s, unit.t0 - 600, unit.t0) > 0.98 for s in SIDS)
    hub, unit, _link, _state = run(tmp_path, monkeypatch, {"hours": 5, "bps": 1_000_000}, recent, timeout=8)
    assert covered(hub, SID, unit.t0 - 5 * 3600, unit.t0 - 4 * 3600) < 0.5       # (the rest was not there yet)


def test_the_whole_day_is_fetched_once(tmp_path, monkeypatch):
    def done(hub, unit, link):
        return filled(3)(hub, unit, link) and not state.get(seedlink_client.GAPS)
    state = State(str(tmp_path / "state.json"))
    hub, unit, link, _ = run(tmp_path, monkeypatch, {"hours": 3}, done, state=state)
    assert all(wrong_samples(hub, s, unit.t0 - 4 * 3600, unit.t0) == 0 for s in SIDS)
    counts = hub.summary(SID, unit.t0 - 3 * 3600 + 5, unit.t0 - 5)[4]
    assert set(counts) == {RATE}                         # every second whole, nothing twice
    assert not link.detail


def test_a_dropped_fetch_goes_on_where_it_stopped(tmp_path, monkeypatch):
    """The second connection was cut in the middle: the rest used to be given up."""
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 3, "drop_after": (40, 64, 100)}, filled(3))
    assert sum(c.startswith("TIME") for c in unit.said) >= 4
    assert set(hub.summary(SID, unit.t0 - 3 * 3600 + 5, unit.t0 - 5)[4]) == {RATE}


def test_a_slow_channel_first_does_not_end_the_fetch_early(tmp_path, monkeypatch):
    """The first live record may be of a state-of-health channel whose record began ten minutes ago:
    the ten minutes before the connection were then missing on every other channel."""
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 1, "soh": True}, filled(1))
    assert covered(hub, SID, unit.t0 - 600, unit.t0) > 0.99


def test_a_server_that_refuses_a_time_is_asked_from_its_oldest_packet(tmp_path, monkeypatch):
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 2, "time_ok": False}, filled(2))
    assert any(c.startswith("DATA 0000") for c in unit.said)
    assert wrong_samples(hub, SID, unit.t0 - 7200, unit.t0) == 0


def test_a_source_without_a_station_list_is_live_first_too(tmp_path, monkeypatch):
    seen = []

    def cond(hub, unit, link):
        st = hub.stats_snapshot().get(SID)
        if st and not seen:
            seen.append(st["last_end"] - unit.t0)
        return filled(2)(hub, unit, link)
    run(tmp_path, monkeypatch, {"hours": 2, "bps": 6_000_000}, cond, stations=False)
    assert seen[0] > -1.0                                # the first data shown are live


def test_an_unfinished_fetch_is_continued_by_the_next_start(tmp_path, monkeypatch):
    """Both forms of the saved position: the pieces still missing, and the single begin time that
    version 2.7.5 and older wrote."""
    now = time.time()
    state = State(str(tmp_path / "state.json"))
    state.set_seq("s1", f"{NET}.{STA}", 5, now - 5)
    state.set(seedlink_client.GAPS, {f"s1|{NET}.{STA}": now - 3600})
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 2}, lambda h, u, k: not state.get(seedlink_client.GAPS),
                            state=state)
    assert covered(hub, SID, unit.t0 - 3590, unit.t0) > 0.99
    assert covered(hub, SID, unit.t0 - 7000, unit.t0 - 4000) < 0.05
    state.set(seedlink_client.GAPS, {f"s1|{NET}.{STA}": [[now - 7000, now - 5000]]})
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 2}, lambda h, u, k: not state.get(seedlink_client.GAPS),
                            state=state)
    assert covered(hub, SID, unit.t0 - 6900, unit.t0 - 5100) > 0.99


def test_a_line_that_drops_every_few_seconds_still_gets_there(tmp_path, monkeypatch):
    """Every connection brings only 48 records (a minute or two): each one goes on after the last."""
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0.5, "drop_after": (48,) * 40}, filled(0.5))
    assert wrong_samples(hub, SID, unit.t0 - 1800, unit.t0) == 0


def test_a_line_that_goes_silent_and_breaks_again_and_again(tmp_path, monkeypatch):
    """As in the log of a real unit behind a VPN (2026-12-23): every few minutes nothing comes any more,
    a minute later both connections break. 2.7.5 took the broken fetch for a finished one: it got the
    first two hours of yesterday and never asked for the 21 hours up to the connection."""
    async def main():
        hub, state = DataHub(buffer_seconds=8 * 3600), State(str(tmp_path / "state.json"))
        async with Unit(hours=3) as unit, BadLine(unit.port, 600 * 520, up=1.2, down=0.4) as line:
            link = SeedLinkClient({**source(unit), "port": line.port}, hub, state)
            stop = asyncio.Event()
            task = asyncio.ensure_future(link.run(stop))
            line.began = began = time.monotonic()
            try:
                await until(lambda: filled(0.25)(hub, unit, link), 10, "the last minutes")
                soon = time.monotonic() - began
                await until(lambda: filled(3)(hub, unit, link), 40, "all of it")
            finally:
                stop.set()
                await asyncio.wait_for(task, 5)
            assert line.breaks >= 3 and soon < 4
            assert all(wrong_samples(hub, s, unit.t0 - 3 * 3600, unit.t0) == 0 for s in SIDS)
    asyncio.run(main())


def test_the_fetch_is_shown_as_soon_as_it_begins(tmp_path, monkeypatch):
    def shown(hub, unit, link):
        return link.detail.startswith("live - fetching missed data, ") and link.detail.endswith(" to go")
    run(tmp_path, monkeypatch, {"hours": 5, "bps": 100_000}, shown, timeout=3)


@pytest.mark.parametrize("live_lag", [0.0, 0.1])
def test_a_fetch_that_begins_long_after_the_live_data_ends_too(tmp_path, monkeypatch, live_lag):
    """The first live records are remembered (a limited number): a round that starts later than
    those must not go on beside the live data for ever - also when the server sends every new
    record to the fetch first and to the live connection a moment later."""
    monkeypatch.setattr(seedlink_client, "LIVE_IDS", 1)
    monkeypatch.setattr(seedlink_client, "LIVE_WAIT", 0.1)
    state = State(str(tmp_path / "state.json"))
    hub, unit, _link, _state = run(
        tmp_path, monkeypatch, {"hours": 1, "bps": 3_000_000, "live_lag": live_lag},
        lambda h, u, k: filled(1)(h, u, k) and not state.get(seedlink_client.GAPS) and not k.detail, state=state)
    for sid in SIDS:         # nothing lost and nothing wrong where the fetch and the live data meet
        assert covered(hub, sid, unit.t0 - 60, unit.t0 + 2) == 1.0
        assert wrong_samples(hub, sid, unit.t0 - 3600, unit.t0 + 2) == 0


def test_holes_an_older_version_left_are_filled_at_the_next_start(tmp_path, monkeypatch):
    """2.7.5 and older gave up a fetch without a note, so nothing asked for the missing hour again.
    A hole of one channel only is its own (a slow channel): no reason to read the day again."""
    now = int(time.time())
    hub = DataHub(buffer_seconds=8 * 3600)

    def held(cha, t0, t1):
        for r in mseed.encode_records(NET, STA, "0J", cha, RATE, t0, value(cha, np.arange(t0 * RATE, t1 * RATE))):
            hub.add_record(r, "s1")
    for c in CHANS:
        held(c, now - 7200, now - 5400)
        held(c, now - 1800, now - 5)
    state = State(str(tmp_path / "state.json"))
    state.set_seq("s1", f"{NET}.{STA}", 5, now - 5)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 2}, filled(1.99), state=state, hub=hub)
    counts = hub.summary(SID, now - 7100, now - 60)[4]
    assert counts.min() == RATE and np.count_nonzero(counts > RATE) < 60     # (whole records, so they overlap a little)
    assert wrong_samples(hub, SID, now - 7100, now) == 0
    asked = [c for c in unit.said if c.startswith("TIME")]
    # and what the instrument itself does not have is asked for once per start, not all the time
    assert len(asked) <= 6


# ---------------------------------------------------------------------- the memory card

def test_a_small_seedlink_buffer_is_completed_from_the_memory_card(tmp_path, monkeypatch):
    """The unit's SeedLink server holds a few minutes only (2048 records is one of its settings);
    its memory card holds the rest."""
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 3, "ring": 60, "card": 3}, filled(3))
    assert all(wrong_samples(hub, s, unit.t0 - 3 * 3600, unit.t0) == 0 for s in SIDS)
    assert set(hub.summary(SID, unit.t0 - 3 * 3600 + 5, unit.t0 - 5)[4]) == {RATE}     # no sample twice
    assert set(hub.stream_ids()) == set(SIDS)                           # under the live channels' own names
    first = next(p for p in unit.asked if p.startswith("/data"))
    assert float(first.split("&to=")[1].split("&")[0]) > unit.t0 - 900  # the newest part first


def test_a_gcf_source_gets_its_history_from_the_memory_card(tmp_path, monkeypatch):
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 2}, filled(2), kind="gcf-udp")
    assert all(wrong_samples(hub, s, unit.t0 - 7200, unit.t0 + 60) == 0 for s in SIDS)
    assert set(hub.stream_ids()) == set(SIDS)


def test_the_newest_minutes_reach_the_card_later_and_are_fetched_then(tmp_path, monkeypatch):
    monkeypatch.setattr(card_fill, "RETRY", (1.0,) * 12)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 1, "card_lag": 4.0},
                            filled(1, 1.0), kind="gcf-udp")
    assert wrong_samples(hub, SID, unit.t0 - 3600, unit.t0) == 0


def test_a_later_outage_is_filled_from_the_card(tmp_path, monkeypatch):
    """GCF over UDP: what is lost on the way is lost for good without the card."""
    async def outage(hub, unit, link):
        t = time.time()
        client, unit.gcf_client = unit.gcf_client, None
        await asyncio.sleep(3)
        unit.gcf_client = client
        await until(lambda: hub.stats_snapshot()[SID]["last_end"] > t + 4, 10, "live again")
        await until(lambda: covered(hub, SID, t - 2, t + 4) == 1.0, 15, "the outage filled")
    run(tmp_path, monkeypatch, {"hours": 0, "card": 1}, filled(1), kind="gcf-udp", after=outage)


def test_another_sample_rate_on_the_card_is_not_mixed_in(tmp_path, monkeypatch):
    asked = {}

    def cond(hub, unit, link):
        asked["n"] = sum(p.startswith("/data") for p in unit.asked)
        return asked["n"] >= 3 and time.time() > unit.t0 + 5
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 1, "card_rate": 50}, cond, kind="gcf-udp")
    assert covered(hub, SID, unit.t0 - 3600, unit.t0 - 5) == 0
    assert asked["n"] == 3                               # asked once per channel, not again and again


def test_a_unit_without_a_web_page_is_left_alone(tmp_path, monkeypatch):
    hub, unit, link, _s = run(tmp_path, monkeypatch, {"hours": 0}, lambda h, u, k: time.time() > u.t0 + 5,
                              kind="gcf-udp")
    assert len([p for p in unit.asked if "tab9" in p]) == 1 and link.state == links.STOPPED


def test_the_channel_on_the_card_is_the_same_sensors():
    listed = card_fill.recorded_channels(
        '<select id="channel"><option value="S0SeisZA" text="t">CI.TEDT.0L.HNZ [S0SeisZA]</option>'
        '<option value="S1SeisZA" text="t">CI.TEDT.1L.HNZ [S1SeisZA]</option>'
        '<option value="S0HumidA">CI.TEDT.9R.LIO [S0HumidA]</option></select>')
    assert [c["tap"] for c in listed] == ["S0SeisZA", "S1SeisZA", "S0HumidA"]
    pick = card_fill.candidates
    assert [c["tap"] for c in pick("CI.TEDT.0J.HNZ", listed)] == ["S0SeisZA"]      # sensor 0, not sensor 1
    assert [c["tap"] for c in pick("CI.TEDT.1L.HNZ", listed)] == ["S1SeisZA"]      # its very name
    assert [c["tap"] for c in pick("CI.TEDT.9R.LIO", listed)] == ["S0HumidA"]
    assert pick("CI.TEDT.0J.HNN", listed) == [] and pick("CI.OTHER.0J.HNZ", listed) == []


def test_the_real_storage_page_lists_its_recorded_channels():
    import os
    from conftest import DATA
    with open(os.path.join(DATA, "fortimus_storage.html"), encoding="utf-8", errors="replace") as fh:
        listed = card_fill.recorded_channels(fh.read())
    assert [f"{c['net']}.{c['sta']}.{c['loc']}.{c['cha']}={c['tap']}" for c in listed] == [
        "CI.TEDT.0L.HNZ=S0SeisZA", "CI.TEDT.0L.HNN=S0SeisNA", "CI.TEDT.0L.HNE=S0SeisEA",
        "CI.TEDT.9R.LIO=S0HumidA", "CI.TEDT.9T.LKO=S0TemprA"]


def test_a_card_that_answers_slowly_is_asked_for_shorter_pieces(tmp_path, monkeypatch):
    """A unit that needs longer than READ_TIMEOUT for hours of data still gives an hour."""
    monkeypatch.setattr(card_fill, "READ_TIMEOUT", 1.0)
    monkeypatch.setattr(card_fill, "PIECES", ((10 ** 9, 3600),))
    monkeypatch.setattr(card_fill, "SHORTEST_PIECE", 600)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 1, "card_slow": 1800}, filled(1),
                            kind="gcf-udp")
    assert wrong_samples(hub, SID, unit.t0 - 3600, unit.t0) == 0


def test_a_web_page_that_answers_later_is_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(card_fill, "OFFLINE", 1.0)
    monkeypatch.setattr(card_fill, "PAGE_WAIT", 0.1)

    async def switch_on(hub, unit, link):
        monkeypatch.setattr(probe, "HTTP_PORT", unit.http_port)
        await until(lambda: filled(1)(hub, unit, link), 15, "filled after the page was back")

    def dead(hub, unit, link):
        monkeypatch.setattr(probe, "HTTP_PORT", 1)
        return time.time() > unit.t0 + 4
    run(tmp_path, monkeypatch, {"hours": 0, "card": 1}, dead, kind="gcf-udp", after=switch_on)


def test_older_data_of_another_rate_do_not_stop_the_rest(tmp_path, monkeypatch):
    """The sample rate was changed an hour ago: the last hour is used, what is older is not."""
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 2, "rate_changed": 3600},
                            lambda h, u, k: filled(0.99)(h, u, k) and sum("from=" in p for p in u.asked) > 12,
                            kind="gcf-udp")
    assert covered(hub, SID, unit.t0 - 7000, unit.t0 - 3700) == 0
    assert wrong_samples(hub, SID, unit.t0 - 3500, unit.t0) == 0


def test_a_unit_that_sends_other_data_than_asked_is_not_read_for_ever(tmp_path, monkeypatch):
    """The answer to a request is bounded: a page that ignores the times cannot fill the line."""
    monkeypatch.setattr(card_fill, "ANSWER_MIN", 200_000)
    _hub, unit, link, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 1, "card_endless": True},
                               lambda h, u, k: time.time() > u.t0 + 6, kind="gcf-udp")
    assert unit.sent_web < 20_000_000


# ---------------------------------------------------------------------- GCF blocks by number

@pytest.mark.parametrize("start", [5000, 65000])         # (65000: the 16-bit number wraps in between)
def test_a_gcf_server_is_asked_for_the_blocks_it_still_holds(tmp_path, monkeypatch, start):
    """The maker's DM24 manual 8.2.3: TCP on the same port, 0xFE = oldest number, 0xFF + number."""
    real = Unit.__init__

    def init(self, **kw):
        real(self, **kw)
        self.number = start
    monkeypatch.setattr(Unit, "__init__", init)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "gcf_ring": 900}, filled(0.6), kind="gcf-udp")
    assert wrong_samples(hub, SID, unit.t0 - 3600, unit.t0) == 0
    assert (unit.gcf_asked[0] - unit.gcf_asked[-1]) % 65536 > 500        # the newest first


# ---------------------------------------------------------------------- recordings and the restart

def test_history_is_not_fetched_again_after_a_restart(tmp_path, monkeypatch):
    """What this PC holds is remembered: the next start asks only for what is missing."""
    hub, unit, _l, state = run(tmp_path, monkeypatch, {"hours": 0, "card": 2}, filled(2), kind="gcf-udp")
    hub.save_history(str(tmp_path / "h.npz"))
    again = DataHub(buffer_seconds=8 * 3600)
    again.load_history(str(tmp_path / "h.npz"))
    assert not again.holes(SID, unit.t0 - 7000, unit.t0, 0.5)
    t = time.time()
    hub2, unit2, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 2},
                              lambda h, u, k: time.time() > t + 5, kind="gcf-udp", state=state, hub=again)
    spans = [tuple(float(p.split(x)[1].split("&")[0]) for x in ("from=", "to="))
             for p in unit2.asked if p.startswith("/data")]
    assert all(a > unit.t0 - 5 or b < unit.t0 - 7000 for a, b in spans), spans


def test_only_whole_missing_samples_are_added(tmp_path, monkeypatch):
    """The hub already holds the middle: records from the card are cut to what is missing."""
    hub = DataHub(buffer_seconds=8 * 3600)
    t = int(time.time())
    k0, k1 = (t - 1800) * RATE + 7, (t - 900) * RATE + 3
    for r in mseed.encode_records(NET, STA, "0J", "HNZ", RATE, k0 / RATE, value("HNZ", np.arange(k0, k1))):
        hub.add_record(r, "s1")
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "card": 1}, filled(1), kind="gcf-udp", hub=hub)
    assert set(hub.summary(SID, unit.t0 - 3590, unit.t0 - 5)[4]) == {RATE}
    assert wrong_samples(hub, SID, unit.t0 - 3600, unit.t0) == 0
