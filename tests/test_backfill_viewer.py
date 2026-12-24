"""The whole way (2.7.6): an instrument is added to the running engine, and the viewer draws the
time before the connection - what the user missed ("the viewer is showing the waveforms from
connecting the device only"). The instrument is the pretend unit of fake_unit.py on 127.0.0.1."""

import asyncio
import threading
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from fake_unit import CHANS, NET, RATE, STA, SYSTEM, Unit, value
from seiszone.config import Config, State
from seiszone.core import card_fill, gcf_link, probe, seedlink_client
from seiszone.core.engine import Engine
from seiszone.ui import theme
from seiszone.ui.waveform_view import MAX_WINDOW, WaveformView

SID = f"{NET}.{STA}.0J.HNZ"
_APP = []


@pytest.fixture(scope="module")
def app():
    a = QApplication.instance() or QApplication([])
    _APP.append(a)
    theme.apply(a, "dark")
    return a


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for mod, name, v in ((seedlink_client, "BACKFILL_IDLE", 2.0), (seedlink_client, "BACKFILL_RETRY", 0.2),
                         (card_fill, "SETTLE", 0.5), (card_fill, "PAUSE", 0.01), (card_fill, "LOOK_AGAIN", 0.5),
                         (gcf_link, "RECOVER_WAIT", 0.3)):
        monkeypatch.setattr(mod, name, v)


class Running:
    """A pretend unit in a thread of its own."""

    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        ready = threading.Event()

        async def main():
            async with Unit(**self.kw) as self.unit:
                self.loop, self.end = asyncio.get_running_loop(), asyncio.Event()
                ready.set()
                await self.end.wait()
        self.thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
        self.thread.start()
        assert ready.wait(20)
        return self.unit

    def __exit__(self, *exc):
        self.loop.call_soon_threadsafe(self.end.set)
        self.thread.join(10)


def make_engine(tmp_path):
    cfg = Config(str(tmp_path / "config.json"))
    for section in ("gecko", "seedlink_server"):
        cfg.data[section]["enabled"] = False
    cfg.data["recording"]["folder"] = str(tmp_path / "rec")
    return Engine(cfg, State(str(tmp_path / "state.json")))


def drawn(view, app, t0, t1):
    """(times, values) the first trace shows in [t0, t1)."""
    view.refresh()
    app.processEvents()
    x, y = view._traces[0].curve.getData()
    if x is None:
        return np.zeros(0), np.zeros(0)
    ok = np.isfinite(y) & (x >= t0) & (x < t1)
    return x[ok], y[ok]


def wait_for(cond, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


SOURCES = {
    "a SeedLink server with a day of data": ({"hours": 6}, "seedlink"),
    "a SeedLink server that keeps a few minutes, and a memory card": ({"hours": 6, "ring": 60, "card": 6}, "seedlink"),
    "GCF, and a memory card": ({"hours": 0, "card": 6}, "gcf-udp"),
}


@pytest.mark.parametrize("name", SOURCES)
def test_the_viewer_shows_the_time_before_the_connection(app, tmp_path, monkeypatch, name):
    args, kind = SOURCES[name]
    with Running(**args) as unit:
        monkeypatch.setattr(probe, "HTTP_PORT", unit.http_port)
        eng = make_engine(tmp_path)
        view = None
        eng.start()
        try:
            src = {"name": "HEM", "kind": kind, "host": "127.0.0.1", "enabled": True}
            if kind == "seedlink":
                src.update(port=unit.port, stations=[{"net": NET, "sta": STA, "selectors": []}])
            else:
                src.update(port=unit.gcf_port, gcf={"net": NET, "sta": STA, "system_id": SYSTEM, "map": {
                    f"{STA}{c[2]}0": ["0J", c] for c in CHANS}})
            eng.add_source(src)
            assert wait_for(lambda: SID in eng.hub.stream_ids(), 10)
            view = WaveformView(eng, eng.config)
            view.resize(1200, 500)
            view.show()
            view.set_channels([SID])
            view.set_live(True)
            # the usual ten minutes: every sample the instrument measured, from before the connection
            view.set_window(600)
            t = unit.t0
            assert wait_for(lambda: len(drawn(view, app, t - 500, t)[0]) > 1000, 15), name
            seg = [s for s in eng.hub.window(SID, t - 500, t - 100)]
            assert len(seg) == 1 and seg[0][1] == RATE
            k = np.round(seg[0][0] * RATE).astype(np.int64) + np.arange(len(seg[0][2]))
            assert np.array_equal(np.asarray(seg[0][2]), value("HNZ", k))
            # the whole day: the six hours the instrument holds, with a filter as well
            for spec in (None, "hp1"):
                if spec:
                    view.set_filter(spec)
                view.set_window(MAX_WINDOW)

                def hours():
                    x, _y = drawn(view, app, t - 6 * 3600 + 60, t)
                    return len(set((x // 600).astype(int)))
                assert wait_for(lambda: hours() >= 35, 25), (name, spec, hours())
            assert not eng.state.get("recordings")                # nothing was recorded by itself
        finally:
            eng.stop()
            if view is not None:
                view.close()
                view.deleteLater()
                app.processEvents()
