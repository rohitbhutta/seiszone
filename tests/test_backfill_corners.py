"""Older data after connecting: the unusual cases (2.7.6). Every test here lost data, or showed less than
this PC holds, before it was written: found by a second review and in the log of a real unit."""

import asyncio
import os
import shutil
import time

import numpy as np
import pytest

from fake_unit import CHANS, NET, RATE, STA, Unit, covered, records, value, wrong_samples
from seiszone.config import Config, State
from seiszone.core import card_fill, gcf_link, mseed, seedlink_client
from seiszone.core.hub import DataHub
from seiszone.core.seedlink_client import SeedLinkClient
from seiszone.core.seedlink_server import SeedLinkServer
from test_backfill import SID, SIDS, filled, quick, run, source, until  # noqa: F401 (quick: a fixture)

KEY = f"{NET}.{STA}"
MISSING = f"s1|{KEY}"


def fill(hub, cha, t0, t1, rate=RATE, source_id="s1"):
    for r in records(cha, int(t0 * rate), int(t1 * rate), rate):
        hub.add_record(r, source_id)


# ---------------------------------------------------------------------- SeedLink

def test_a_server_that_got_its_history_late_gives_all_of_it(tmp_path):
    """Another SeismoVerse (or any ring that fills its own gaps) holds the older data BEHIND the newer:
    its numbers follow the arrival, not the time. The oldest piece then began with a newer record,
    which was taken for its end."""
    async def main():
        now = int(time.time())
        theirs = DataHub(buffer_seconds=8 * 3600)
        for c in CHANS:
            fill(theirs, c, now - 2400, now, source_id="x")              # live for 40 minutes ...
        for c in CHANS:
            fill(theirs, c, now - 5 * 3600, now - 2400, source_id="x")   # ... and what was older after that
        server = SeedLinkServer(theirs)
        srv = await asyncio.start_server(server.handle, "127.0.0.1", 0)

        async def live():
            k = now * RATE
            while True:
                for c in CHANS:
                    for r in records(c, k, k + RATE):
                        theirs.add_record(r, "x")
                k += RATE
                await asyncio.sleep(1)
        feed = asyncio.ensure_future(live())
        hub, state = DataHub(buffer_seconds=8 * 3600), State(str(tmp_path / "state.json"))
        link = SeedLinkClient({"id": "s1", "name": "PC-1", "kind": "seedlink", "host": "127.0.0.1",
                               "port": srv.sockets[0].getsockname()[1],
                               "stations": [{"net": NET, "sta": STA, "selectors": []}]}, hub, state)
        stop = asyncio.Event()
        task = asyncio.ensure_future(link.run(stop))
        try:
            await until(lambda: all(covered(hub, s, now - 5 * 3600 + 2, now) > 0.999 for s in SIDS), 20,
                        "all five hours")
            await until(lambda: not state.get(seedlink_client.GAPS), 5, "and then it is finished")
        finally:
            stop.set()
            feed.cancel()
            await asyncio.wait_for(task, 5)
            srv.close()
    asyncio.run(main())


def test_one_record_from_the_future_does_not_end_the_fetch(tmp_path, monkeypatch):
    """A record with a wrong time (a day ahead) in the middle of the older data, and then the line is cut:
    the fetch went on from that wrong time, so everything after it was never asked for."""
    real = Unit.__init__

    def init(self, **kw):
        real(self, **kw)
        at = next(i for i, (_s, r) in enumerate(self.kept) if r.end > self.t0 - 9000)
        k = int((self.t0 + 86400) * RATE)
        self.kept[at] = (self.kept[at][0], records("HNZ", k, k + 100)[0])
    monkeypatch.setattr(Unit, "__init__", init)
    monkeypatch.setattr(seedlink_client, "NEWEST_FIRST", (900,))
    state = State(str(tmp_path / "state.json"))
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 3, "drop_after": (10 ** 6, 500)},
                            lambda h, u, k: filled(3, 0.99)(h, u, k) and not state.get(seedlink_client.GAPS), state=state)
    assert covered(hub, SID, unit.t0 - 8900, unit.t0) > 0.999


def chain(tmp_path, ours, theirs, done, cut=0):
    """`hub` with the data `ours` connects to another SeismoVerse that got `theirs`, in that order ([(from,
    to)], s before now; both live). cut: so many connections of the reading-through fail at once."""
    async def main():
        now = int(time.time())
        other, hub, state = DataHub(buffer_seconds=8 * 3600), DataHub(buffer_seconds=8 * 3600), \
            State(str(tmp_path / "state.json"))
        for h, pieces in ((other, theirs), (hub, ours)):
            for a, b in pieces:
                for c in CHANS:
                    fill(h, c, now - a, now - b, source_id="x")
        state.set_seq("s1", KEY, other.seq, now - 2)
        server, left = SeedLinkServer(other), [cut]

        async def handle(r, w):
            if link._through and left[0]:
                left[0] -= 1
                w.close()
                return
            await server.handle(r, w)

        async def live():
            k = now * RATE
            while True:
                for c in CHANS:
                    for r in records(c, k, k + RATE):
                        other.add_record(r, "x")
                k += RATE
                await asyncio.sleep(1)
        srv = await asyncio.start_server(handle, "127.0.0.1", 0)
        link = SeedLinkClient({"id": "s1", "name": "PC-1", "kind": "seedlink", "host": "127.0.0.1",
                               "port": srv.sockets[0].getsockname()[1],
                               "stations": [{"net": NET, "sta": STA, "selectors": []}]}, hub, state)
        feed, stop = asyncio.ensure_future(live()), asyncio.Event()
        task = asyncio.ensure_future(link.run(stop))
        try:
            await until(lambda: done(hub, now), 20, f"{covered(hub, SID, now - 5 * 3600 + 2, now)}")
            assert not left[0]
        finally:
            stop.set()
            feed.cancel()
            await asyncio.wait_for(task, 5)
            srv.close()
    asyncio.run(main())


@pytest.mark.parametrize("cut", [0, 4])
def test_an_old_hole_is_filled_by_a_server_that_got_its_history_late(tmp_path, monkeypatch, cut):
    """The other PC began 40 minutes ago and fetched what is older after that; this one has the last three
    hours. What it asks for (two hours before that) begins with a newer packet there. And a line that
    fails a few times at that moment is no reason to give those hours up."""
    monkeypatch.setattr(seedlink_client, "TRY_LATER", 0.5)
    chain(tmp_path, [(3 * 3600, 2)], [(2400, 0), (5 * 3600, 2400)],
          lambda hub, now: all(covered(hub, s, now - 5 * 3600 + 2, now) > 0.999 for s in SIDS), cut)


def test_a_gap_the_server_filled_later_is_filled_here_too(tmp_path, monkeypatch):
    """Any server that fills its own gaps later: half an hour of the middle came as the last."""
    real = Unit.__init__

    def init(self, **kw):
        real(self, **kw)
        gap = [r for _s, r in self.kept if self.t0 - 7200 < r.end <= self.t0 - 5400]
        rest = [r for _s, r in self.kept if not self.t0 - 7200 < r.end <= self.t0 - 5400]
        self.kept, self.seq = [], 100
        for r in rest + gap:
            self._keep(r)
    monkeypatch.setattr(Unit, "__init__", init)
    now, hub = int(time.time()), DataHub(buffer_seconds=8 * 3600)
    for c in CHANS:
        fill(hub, c, now - 3 * 3600, now - 8000)
        fill(hub, c, now - 3600, now - 2)
    state = State(str(tmp_path / "state.json"))
    state.set_seq("s1", KEY, 5, now - 2)
    run(tmp_path, monkeypatch, {"hours": 3, "maker": "Observatory"}, filled(2.95), state=state, hub=hub)


def test_an_ordinary_server_is_read_once(tmp_path, monkeypatch):
    """It holds two hours of the six asked for: nothing can be behind them."""
    state = State(str(tmp_path / "state.json"))

    async def after(hub, unit, link):
        await asyncio.sleep(1.5)
        size = 520 * len(unit.kept)
        assert link.bytes < 1.4 * size, f"{link.bytes / size:.2f} times the server's data"
    run(tmp_path, monkeypatch, {"hours": 2, "maker": "Observatory"},
        lambda h, u, k: filled(2)(h, u, k) and not state.get(seedlink_client.GAPS), state=state, after=after)


def test_after_an_outage_the_newest_data_come_first_also_while_reading_through(tmp_path):
    now, state = time.time(), State(str(tmp_path / "state.json"))
    link = SeedLinkClient({"id": "s1", "name": "HEM", "kind": "seedlink", "host": "127.0.0.1", "port": 1,
                           "stations": [{"net": NET, "sta": STA, "selectors": []}]}, DataHub(), state)
    link._patterns, link._through = [(NET, STA, KEY)], {KEY: 0}
    state.set(seedlink_client.GAPS, {MISSING: [[now - 6 * 3600, now - 3 * 3600], [now - 1800, None]]})
    job = link._jobs({})[KEY]
    assert abs(job.begin - (now - 900)) < 5 and not job.through
    state.set(seedlink_client.GAPS, {MISSING: [[now - 6 * 3600, now - 3 * 3600]]})
    job = link._jobs({})[KEY]
    assert job.begin == now - 6 * 3600 and job.end is None and job.through


def _old_holes(hub, tmp_path):
    """The pieces a client would ask for at its start, for what `hub` holds."""
    state = State(str(tmp_path / "state.json"))
    link = SeedLinkClient({"id": "s1", "name": "HEM", "kind": "seedlink", "host": "127.0.0.1", "port": 1,
                           "stations": [{"net": NET, "sta": STA, "selectors": []}]}, hub, state)
    link._patterns, link._keys = [(NET, STA, KEY)], {}
    link._old_holes()
    return link._pieces(KEY)


def test_a_hole_is_seen_although_one_channel_stopped_earlier(tmp_path):
    now = int(time.time())
    hub = DataHub()
    for c in CHANS:
        fill(hub, c, now - 6 * 3600 - 60, now - (5 * 3600 if c == "HNE" else 3 * 3600))
        if c != "HNE":
            fill(hub, c, now - 2 * 3600, now - 2)
    (a, b), = _old_holes(hub, tmp_path)
    assert abs(a - (now - 3 * 3600)) < 1 and abs(b - (now - 2 * 3600)) < 1


def test_many_small_holes_do_not_need_a_connection_each(tmp_path):
    now = int(time.time())
    hub = DataHub()
    for k in range(80):                                     # 12 s are missing every four minutes
        t = now - 6 * 3600 + k * 240
        for c in CHANS:
            fill(hub, c, t, t + 228)
    for c in CHANS:
        fill(hub, c, now - 6 * 3600 + 80 * 240, now - 2)
    pieces = _old_holes(hub, tmp_path)
    assert 1 <= len(pieces) <= 10
    assert pieces[0][0] <= now - 6 * 3600 + 229 and pieces[-1][1] >= now - 6 * 3600 + 80 * 240 - 1


def test_a_channel_added_to_a_known_station_gets_its_day_too(tmp_path, monkeypatch):
    now = int(time.time())
    hub = DataHub(buffer_seconds=8 * 3600)
    for c in CHANS[:2]:
        fill(hub, c, now - 2 * 3600, now - 2)
    state = State(str(tmp_path / "state.json"))
    state.set_seq("s1", KEY, 5, now - 2)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 2}, filled(1.98), state=state, hub=hub)
    assert wrong_samples(hub, f"{NET}.{STA}.0J.{CHANS[2]}", now - 7000, now) == 0


@pytest.mark.parametrize("known, more, stations", [
    (True, {}, True), (False, {}, True), (True, {"drop_after": (40, 64)}, True), (False, {}, False),
    (False, {"time_ok": False}, True), (False, {"time_ok": False}, False)])
def test_a_channel_whose_first_record_comes_later_gets_its_day_too(tmp_path, monkeypatch, known, more, stations):
    """Which channels a station has was looked at once, when its first record came: one that came seconds
    later stayed empty. Also when the source was removed and added again (known: False)."""
    monkeypatch.setattr(seedlink_client, "NEW_LOOK", 0.3, raising=False)
    now, hub = int(time.time()), DataHub(buffer_seconds=8 * 3600)
    for c in CHANS[:2]:
        fill(hub, c, now - 6 * 3600, now - 2)
    state = State(str(tmp_path / "state.json"))
    if known:
        state.set_seq("s1", KEY, 5, now - 2)
    late = f"{NET}.{STA}.0J.{CHANS[2]}"

    async def after(hub, unit, link):
        assert sum(c == "SELECT 0JHNE" for c in unit.said) <= 6
        # not the other channels again (without TIME it reads from the oldest packet on, once)
        assert link.bytes < 520 * len(unit.kept) * (1.0 if unit.time_ok else 1.5)
        await until(lambda: not state.get(seedlink_client.GAPS), 5, "and then it is finished")
        asked = len(unit.said)
        await asyncio.sleep(1.0)
        assert len(unit.said) == asked
    hub, unit, _l, _s = run(tmp_path, monkeypatch,
                            {"hours": 2, "late": (CHANS[2], 3.0), "maker": "Observatory", **more},
                            lambda h, u, k: covered(h, late, u.t0 - 7190, u.t0) > 0.999, state=state, hub=hub, after=after,
                            stations=stations)
    assert wrong_samples(hub, late, now - 7200, now) == 0


def test_a_channel_the_server_has_less_of_is_not_asked_for_again(tmp_path, monkeypatch):
    """The whole day of the station was fetched; one of its channels began an hour later than the others."""
    monkeypatch.setattr(seedlink_client, "NEW_LOOK", 0.3)
    real = Unit.__init__

    def init(self, **kw):
        real(self, **kw)
        self.kept = [(s, r) for s, r in self.kept if r.cha != CHANS[2] or r.start > self.t0 - 3600]
    monkeypatch.setattr(Unit, "__init__", init)

    async def after(hub, unit, link):
        await asyncio.sleep(1.5)
        assert not any(c.startswith("SELECT") for c in unit.said)
    run(tmp_path, monkeypatch, {"hours": 2, "maker": "Observatory"}, filled(0.99), after=after)


def test_what_was_fetched_is_noted_also_when_the_line_drops_then(tmp_path):
    """(The fetch is cancelled with the live connection: only what was noted on the way counts.)"""
    link = SeedLinkClient({"id": "s1", "name": "HEM", "kind": "seedlink", "host": "127.0.0.1", "port": 1,
                           "stations": [{"net": NET, "sta": STA, "selectors": []}]}, DataHub(),
                          State(str(tmp_path / "s.json")))
    job = seedlink_client._Job(10000.0, 20000.0, [])
    job.newest = 14000.0
    link._save_progress(KEY, job)
    assert link._fetched[KEY].list() == [(10000.0, 14000.0)]
    job.done = True
    link._save_progress(KEY, job)
    assert link._fetched[KEY].list() == [(10000.0, 20000.0)]


def test_a_station_the_server_has_only_later_is_looked_at_then(tmp_path):
    now, hub = int(time.time()), DataHub()
    for c in CHANS:
        fill(hub, c, now - 3 * 3600, now - 2 * 3600)
        fill(hub, c, now - 3600, now - 2)
    link = SeedLinkClient({"id": "s1", "name": "HEM", "kind": "seedlink", "host": "127.0.0.1", "port": 1,
                           "stations": [{"net": NET, "sta": STA, "selectors": []}]}, hub, State(str(tmp_path / "s.json")))
    link._old_holes()                                        # (it accepted no station: "not on this server")
    link._patterns, link._keys = [(NET, STA, KEY)], {}
    link._old_holes()
    assert any(abs(a - (now - 7200)) < 1 for a, _b in link._pieces(KEY))


def test_a_failure_of_the_card_leaves_no_task_behind(tmp_path, monkeypatch):
    async def fail(self):
        raise RuntimeError("test")
    monkeypatch.setattr(card_fill.CardFill, "run", fail)
    monkeypatch.setattr(seedlink_client, "TRY_LATER", 60)
    left = []

    async def after(hub, unit, link):
        await asyncio.sleep(1.0)
        left.extend(t for t in asyncio.all_tasks() if "_backfill_later" in repr(t.get_coro()))
    # (every fetch is cut at once, so there is something left for later)
    run(tmp_path, monkeypatch, {"hours": 0.5, "card": 1, "drop_after": (0,) * 50},
        lambda h, u, k: time.time() > u.t0 + 4, after=after)
    assert not left


# ---------------------------------------------------------------------- what is held and shown

def test_older_data_of_another_sample_rate_leave_the_newer_alone():
    """The rate was changed 40 minutes ago: the newest data come first, so what is older has the other
    rate - and reset the channel, again and again."""
    now = int(time.time())
    hub = DataHub()
    fill(hub, "HNZ", now - 2400, now, rate=50)
    fill(hub, "HNZ", now - 7200, now - 2400, rate=RATE)
    fill(hub, "HNZ", now, now + 1, rate=50)
    assert hub.stats_snapshot()[SID]["rate"] == 50
    assert covered(hub, SID, now - 2400, now) > 0.999
    assert sum(len(y) for _t, _r, y in hub.window(SID, now - 2400, now)) >= 2400 * 50 - 1
    assert not hub.holes(SID, now - 7200, now, 1.0)          # received (and recorded): not asked for again
    # a change of the rate from now on counts as before, also when the clock was set back
    fill(hub, "HNZ", now + 1, now + 2, rate=100)
    assert hub.stats_snapshot()[SID]["rate"] == 100
    hub.stats[SID]["last_arrival"] -= 3600
    fill(hub, "HNZ", now - 60, now - 50, rate=50)
    assert hub.stats_snapshot()[SID]["rate"] == 50


def test_a_sample_rate_changed_and_changed_back_does_not_blank_the_day(tmp_path):
    now = int(time.time())
    hub = DataHub()
    fill(hub, "HNZ", now - 7200, now - 300, rate=RATE)
    fill(hub, "HNZ", now - 300, now - 60, rate=50)
    fill(hub, "HNZ", now - 60, now, rate=RATE)
    assert covered(hub, SID, now - 7200, now - 301) > 0.999 and covered(hub, SID, now - 59, now) > 0.99
    assert abs(hub.first_time(SID) - (now - 60)) < 1         # (before that: the summary)
    # the same with a restart in between, whichever comes first - the saved day or the live data
    for first in ("saved", "live"):
        old, path = DataHub(), str(tmp_path / f"{first}.npz")
        fill(old, "HNZ", now - 7200, now - 300, rate=RATE)
        old.save_history(path)
        hub = DataHub()
        if first == "saved":
            hub.load_history(path)
        fill(hub, "HNZ", now - 300, now - 60, rate=50)
        if first == "live":
            hub.load_history(path)
        assert covered(hub, SID, now - 300, now - 61) > 0.99
        fill(hub, "HNZ", now - 60, now, rate=RATE)
        assert covered(hub, SID, now - 7200, now - 301) > 0.999, first


def test_a_history_left_half_written_by_a_power_cut_is_replaced(tmp_path):
    now = int(time.time())
    hub = DataHub()
    fill(hub, "HNZ", now - 600, now)
    for _ in range(2):
        hub.save_history(str(tmp_path / "h.npz"))
        (tmp_path / "h.npz.tmp").write_bytes(b"half")
    hub.save_history(str(tmp_path / "h.npz"))
    assert os.listdir(tmp_path) == ["h.npz"]
    assert covered(restarted(tmp_path, hub), SID, now - 600, now) > 0.99


def restarted(tmp_path, hub):
    path = str(tmp_path / "h.npz")
    hub.save_history(path)
    again = DataHub()
    again.load_history(path)
    return again


def test_a_filled_hole_does_not_hide_the_rest_of_the_last_hour(tmp_path):
    """After a restart the last hour is known second by second only. A piece fetched from 50 minutes ago
    is in the live buffer; the time after it is not, and must still come from the summary."""
    now = int(time.time())
    hub = DataHub()
    fill(hub, "HNZ", now - 3500, now - 3000)
    fill(hub, "HNZ", now - 2940, now - 300)
    hub = restarted(tmp_path, hub)
    fill(hub, "HNZ", now - 60, now)                          # live again
    assert abs(hub.first_time(SID) - (now - 60)) < 1
    fill(hub, "HNZ", now - 3000, now - 2940)                 # the old hole
    assert abs(hub.first_time(SID) - (now - 60)) < 1
    fill(hub, "HNZ", now - 300, now - 60)                    # and the time of the restart
    assert abs(hub.first_time(SID) - (now - 300)) < 1
    assert covered(hub, SID, now - 3500, now) > 0.999


def test_a_real_gap_in_the_live_data_stays_in_the_live_buffer(tmp_path):
    now = int(time.time())
    hub = DataHub()
    fill(hub, "HNZ", now - 3000, now - 2000)
    fill(hub, "HNZ", now - 1000, now)                        # nothing in between, here or in the summary
    assert abs(hub.first_time(SID) - (now - 3000)) < 1


def test_after_a_power_cut_nothing_counts_as_held_that_cannot_be_shown(tmp_path, monkeypatch):
    """Which time is held was saved every minute, the data shown for it only at the end: after a crash
    the day was neither shown nor asked for again."""
    from seiszone.core import engine as eng
    monkeypatch.setattr(eng, "HISTORY_EVERY", 0.3)
    monkeypatch.setattr(eng, "TICK", 0.1)
    home = tmp_path / "home"
    monkeypatch.setenv("SEISZONE_HOME", str(home))
    now = int(time.time())

    def start(before=lambda hub: None):
        e = eng.Engine(Config())
        before(e.hub)
        for key in ("seedlink_server", "gecko", "gcf_client", "gcf_server", "seedlink_in"):
            e.config.update_section(key, {"enabled": False})
        e.start()
        return e
    e = start(lambda hub: [fill(hub, c, now - 3 * 3600, now - 60) for c in CHANS])
    try:
        path = e.history_path
        end = time.monotonic() + 15
        while not os.path.exists(path):
            assert time.monotonic() < end, "the history is not saved while the program runs"
            time.sleep(0.1)
        shutil.copytree(home, tmp_path / "copy", ignore=shutil.ignore_patterns("*.tmp*"))   # the power is cut here
    finally:
        e.stop()
    monkeypatch.setenv("SEISZONE_HOME", str(tmp_path / "copy"))
    e = start()
    try:
        assert covered(e.hub, SID, now - 3 * 3600, now - 60) > 0.999
        assert not e.hub.holes(SID, now - 3 * 3600, now - 60, 1.0)
    finally:
        e.stop()


def test_a_long_list_of_pieces_does_not_slow_the_saved_state(tmp_path):
    """Which time is held is kept with the viewer history, not in the state file (rewritten every few
    seconds by the engine)."""
    hub = DataHub()
    now = int(time.time())
    for k in range(200):
        fill(hub, "HNZ", now - 6000 + 20 * k, now - 6000 + 20 * k + 10)
    before = hub.coverage()
    assert len(before[SID]) == 200
    again = restarted(tmp_path, hub)
    assert again.coverage() == before


# ---------------------------------------------------------------------- GCF, the web page

def test_blocks_by_number_go_on_after_a_broken_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(gcf_link, "RECOVER_AGAIN", 0.3)
    real = asyncio.StreamWriter.write
    count = {"n": 0}

    async def cutting(self, r, w):
        """The pretend unit's answers, cut in the middle after every 200 blocks."""
        count["n"] += 1
        sent = [0]

        def write(data):
            sent[0] += 1
            if sent[0] > 200:
                w.transport.abort()
                raise ConnectionError
            real(w, data)
        w.write = write
        await answers(self, r, w)
    answers = Unit._gcf_tcp
    monkeypatch.setattr(Unit, "_gcf_tcp", cutting)
    hub, unit, _l, _s = run(tmp_path, monkeypatch, {"hours": 0, "gcf_ring": 900}, filled(0.6), kind="gcf-udp")
    assert count["n"] >= 4 and wrong_samples(hub, SID, unit.t0 - 3600, unit.t0) == 0


def test_a_damaged_block_costs_only_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(gcf_link, "RECOVER_AGAIN", 0.3)
    real, count = Unit._block, {"n": 0}

    def block(self, cha, k0, n, send=True):
        real(self, cha, k0, n, send)
        count["n"] += 1
        if count["n"] in (400, 600, 601):
            number, pkt = self.blocks[-1]
            self.blocks[-1] = (number, b"\x07" * len(pkt))
    monkeypatch.setattr(Unit, "_block", block)
    run(tmp_path, monkeypatch, {"hours": 0, "gcf_ring": 900}, filled(0.6, 0.98), kind="gcf-udp")


def test_a_failure_of_the_card_leaves_no_task_behind_with_gcf(tmp_path, monkeypatch):
    async def fail(self):
        raise RuntimeError("test")
    monkeypatch.setattr(card_fill.CardFill, "run", fail)
    left = []

    async def after(hub, unit, link):
        await asyncio.sleep(1.0)
        left.extend(t for t in asyncio.all_tasks() if "_recover_lost" in repr(t.get_coro()))
    run(tmp_path, monkeypatch, {"hours": 0, "gcf_ring": 90}, lambda h, u, k: k.recovered >= 80, kind="gcf-udp", after=after)
    assert not left


@pytest.mark.parametrize("size", [b"-6", b"-1", b"zz"])
def test_a_wrong_chunk_size_is_an_error_not_an_endless_loop(size):
    with pytest.raises(ValueError):
        card_fill._dechunk(size + b"\r\nabcdef\r\n0\r\n\r\n")
