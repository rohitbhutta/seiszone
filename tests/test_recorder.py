"""RecordingManager with a real DataHub fed by encoded records: file names and periods, byte-
identical contents (cross-checked with ObsPy), backfill, channel selection, stop, restart,
gap / silence logging, write errors, disk warning. Nothing here touches the network."""

import collections
import logging
import os
import shutil
import time

import numpy as np
import pytest

from seiszone.config import State
from seiszone.core import mseed, recorder
from seiszone.core.hub import DataHub
from seiszone.core.recorder import RecordingManager

HOUR = 1761998400            # an exact UTC hour (2025-11-01 12:00:00)
RATE = 20.0


def records(sid, start, seconds, rate=RATE, seed=0):
    net, sta, loc, cha = sid.split(".")
    y = np.random.default_rng(seed).normal(0, 400, int(seconds * rate)).astype(int)
    return mseed.encode_records(net, sta, loc, cha, rate, start, y), y


def make(tmp_path, name="state.json"):
    hub = DataHub()
    state = State(str(tmp_path / name))
    return hub, state, RecordingManager(hub, state, str(tmp_path / "default"), background=False)


def feed(hub, recs):
    for r in recs:
        hub.add_record(r, "test")


def all_files(folder):
    out = []
    for root, _dirs, files in os.walk(folder):
        out += [os.path.relpath(os.path.join(root, f), folder) for f in files if f.endswith(".mseed")]
    return sorted(out)


def rec_log(folder):
    with open(os.path.join(folder, recorder.LOG_NAME), encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("minutes", [15, 30, 60])
def test_period_files_are_byte_identical(tmp_path, minutes):
    from obspy import read
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    rid = mgr.start("test", folder, file_minutes=minutes)
    sid = "WB.KUM.0J.HNZ"
    t0 = HOUR - 50 * 60 + 7.3                  # 11:10:07.3 -> 12:20:07.3 UTC, crosses period edges
    recs, y = records(sid, t0, 70 * 60)
    feed(hub, recs)
    expected = collections.OrderedDict()
    for r in recs:
        expected.setdefault(recorder.record_path(folder, sid, r.start, minutes, "channel"), []).append(r.raw)
    assert all_files(folder) == sorted(os.path.relpath(p, folder) for p in expected)
    for path, raws in expected.items():
        name = os.path.basename(path)
        m = recorder.FILE_RE.match(name)
        p0 = recorder.name_time(m)
        assert m.group("stamp") is None                     # the new name, not the 1.7 one
        assert p0 % (minutes * 60) == 0
        assert os.path.relpath(os.path.dirname(path), folder) == os.path.join(
            *mseed.fmt_time(p0)[:10].split("-"), "WB.KUM", mseed.fmt_time(p0)[11:13])
        with open(path, "rb") as fh:
            assert fh.read() == b"".join(raws)
    st = read(os.path.join(folder, "*", "*", "*", "WB.KUM", "*", "*.mseed"))
    st.merge()
    assert len(st) == 1 and st[0].stats.sampling_rate == RATE
    assert np.array_equal(st[0].data, y)
    assert abs(st[0].stats.starttime.timestamp - t0) < 1e-3
    s = mgr.sessions()[0]
    assert s["id"] == rid and s["state"] == "recording" and s["files"] == len(expected)
    assert s["bytes"] == sum(len(r.raw) for r in recs) and s["last_error"] == ""
    text = rec_log(folder)
    assert "RECORDING STARTED" in text and f"{minutes} min" in text and text.count("new file") == len(expected)
    assert " local / " in text and " UTC" in text
    mgr.close()


def test_backfill_goes_into_the_older_file(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    mgr.start("bf", folder, file_minutes=15)
    sid = "WB.KUM.0J.HNZ"
    old, _ = records(sid, HOUR + 60, 120, seed=1)            # 12:01-12:03 (arrives late)
    new, _ = records(sid, HOUR + 20 * 60, 120, seed=2)       # 12:20-12:22
    feed(hub, new)
    feed(hub, old)
    p_old = recorder.record_path(folder, sid, HOUR + 60, 15, "channel")
    p_new = recorder.record_path(folder, sid, HOUR + 20 * 60, 15, "channel")
    assert p_old != p_new
    with open(p_old, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in old)
    with open(p_new, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in new)
    mgr.close()


def test_channel_selection_and_station_layout(tmp_path):
    hub, state, mgr = make(tmp_path)
    one = str(tmp_path / "one")
    sta = str(tmp_path / "sta")
    mgr.start("one", one, sids=["WB.KUM.0J.HNZ"])
    mgr.start("station", sta, sids=["WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"], layout="station")
    z, _ = records("WB.KUM.0J.HNZ", HOUR + 10, 60, seed=1)
    n, _ = records("WB.KUM.0J.HNN", HOUR + 10, 60, seed=2)
    e, _ = records("WB.KUM.0J.HNE", HOUR + 10, 60, seed=3)
    for a, b, c in zip(z, n, e):
        feed(hub, [a, b, c])
    assert all_files(one) == [os.path.join("2025", "11", "01", "WB.KUM", "12", "WB.KUM.0J.HNZ_20251101_1200_1300.mseed")]
    assert all_files(sta) == [os.path.join("2025", "11", "01", "WB.KUM", "12", "WB.KUM_20251101_1200_1300.mseed")]
    got = list(mseed.read_file(os.path.join(sta, all_files(sta)[0])))
    assert {r.sid for r in got} == {"WB.KUM.0J.HNZ", "WB.KUM.0J.HNN"}
    assert len(got) == len(z) + len(n)
    with pytest.raises(ValueError):
        mgr.start("bad", one, file_minutes=20)
    with pytest.raises(ValueError):
        mgr.start("bad", one, sids=["nonsense"])
    mgr.close()


def test_all_channels_includes_new_ones(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "all")
    mgr.start("all", folder)          # sids=None
    a, _ = records("WB.KUM.0J.HNZ", HOUR, 30)
    feed(hub, a)
    assert len(all_files(folder)) == 1
    b, _ = records("SS.SMR03..HHZ", HOUR + 30, 30, rate=100.0)   # a channel that appears later
    feed(hub, b)
    files = all_files(folder)
    assert os.path.join("2025", "11", "01", "SS.SMR03", "12", "SS.SMR03..HHZ_20251101_1200_1300.mseed") in files
    assert "SS.SMR03..HHZ: first data" in rec_log(folder)
    assert mgr.sessions()[0]["sids"] is None
    mgr.close()


def test_stop_and_nothing_deleted(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = tmp_path / "rec"
    folder.mkdir()
    (folder / "notes.txt").write_text("keep me")
    sid = "WB.KUM.0J.HNZ"
    rid = mgr.start("first", str(folder))
    recs, _ = records(sid, HOUR, 120)
    feed(hub, recs[:5])
    assert mgr.stop(rid) and not mgr.stop(rid)
    feed(hub, recs[5:10])                       # after stop: not recorded
    path = recorder.record_path(str(folder), sid, HOUR, 60, "channel")
    size = os.path.getsize(path)
    assert size == sum(len(r.raw) for r in recs[:5])
    s = mgr.sessions()[0]
    assert s["state"] == "stopped" and s["stopped"] >= s["started"]
    assert "RECORDING STOPPED" in rec_log(str(folder))
    # a second recording into the same folder appends to the existing file (never truncates)
    mgr.start("second", str(folder))
    feed(hub, recs[10:12])
    assert os.path.getsize(path) == size + sum(len(r.raw) for r in recs[10:12])
    assert (folder / "notes.txt").read_text() == "keep me"
    assert mgr.sessions()[1]["files"] == 0       # the file already existed
    mgr.close()
    assert os.path.exists(path) and (folder / "notes.txt").exists()


def test_restart_continues(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    sid = "WB.KUM.0J.HNZ"
    rid = mgr.start("long", folder, sids=[sid], file_minutes=30)
    recs, y = records(sid, HOUR + 5, 240)
    feed(hub, recs[:10])
    mgr.close()                                  # SeisZone quits; the recording stays active
    saved = State(state.path).get("recordings")
    assert saved[0]["id"] == rid and saved[0]["state"] == "recording" and saved[0]["sids"] == [sid]
    for key in ("name", "folder", "file_minutes", "layout", "started", "stopped", "files", "bytes"):
        assert key in saved[0]

    hub2 = DataHub()
    mgr2 = RecordingManager(hub2, State(state.path), str(tmp_path / "default"), background=False)
    s = mgr2.sessions()[0]
    assert s["id"] == rid and s["state"] == "recording" and s["files"] == 1
    feed(hub2, recs[10:])
    path = recorder.record_path(folder, sid, HOUR + 5, 30, "channel")
    with open(path, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in recs)
    assert mgr2.sessions()[0]["files"] == 1
    text = rec_log(folder)
    assert "SeismoVerse restarted - recording continues" in text
    assert "GAP" not in text                     # continuous data across the restart
    mgr2.close()

    # same State object, a new manager (engine restarted inside one program run)
    mgr3 = RecordingManager(DataHub(), mgr2.state, str(tmp_path / "default"), background=False)
    assert mgr3.sessions()[0]["state"] == "recording"
    mgr3.close()


def test_gap_and_silence_logged(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    sid = "WB.KUM.0J.HNZ"
    mgr.start("gaps", folder, sids=[sid])
    recs, _ = records(sid, HOUR, 300)
    feed(hub, recs[:10])
    feed(hub, recs[13:20])                       # 3 records missing
    gap = recs[13].start - recs[10].start
    text = rec_log(folder)
    assert f"GAP {sid}: {gap:.3f} s ({round(gap * RATE)} samples)" in text
    mgr.tick(time.time() + 400)
    assert "WB.KUM: stream silent for > 5 min" in rec_log(folder)
    feed(hub, recs[20:22])
    assert "WB.KUM: data back after" in rec_log(folder)
    mgr.close()


def test_write_error_keeps_recording(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = tmp_path / "rec"
    sid = "WB.KUM.0J.HNZ"
    rid = mgr.start("usb", str(folder), sids=[sid])
    recs, y = records(sid, HOUR, 300)
    feed(hub, recs[:5])
    # the drive is gone: the folder is replaced by a file (done by the test, not the program;
    # Windows cannot delete a file while it is open, so let the idle handle close first)
    mgr.tick(time.time() + recorder.IDLE_CLOSE + 1)
    shutil.rmtree(folder)
    folder.write_bytes(b"not a folder")
    feed(hub, recs[5:10])                        # must not raise
    s = mgr.sessions()[0]
    assert s["state"] == "recording" and s["last_error"] and s["pending"] == 5
    mgr.tick()
    assert mgr.sessions()[0]["state"] == "recording"
    # the drive is back: the waiting records are written first, nothing received is lost
    os.remove(folder)
    folder.mkdir()
    feed(hub, recs[10:])
    s = mgr.sessions()[0]
    assert s["last_error"] == "" and s["pending"] == 0
    path = recorder.record_path(str(folder), sid, HOUR, 60, "channel")
    with open(path, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in recs[5:])
    assert "writing works again" in rec_log(str(folder))
    assert mgr.stop(rid)
    mgr.close()


def test_disk_status(tmp_path, monkeypatch):
    hub, state, mgr = make(tmp_path)
    free, warn = mgr.disk_status(str(tmp_path / "does" / "not" / "exist"))
    assert free > 0
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(recorder.shutil, "disk_usage", lambda p: usage(1000 * 1024 ** 3, 0, 3 * 1024 ** 3))
    free, warn = mgr.disk_status(str(tmp_path))
    assert free == 3 * 1024 ** 3 and "Low disk space" in warn and "never deletes" in warn
    monkeypatch.setattr(recorder.shutil, "disk_usage", lambda p: usage(4000 * 1024 ** 3, 0, 100 * 1024 ** 3))
    assert mgr.disk_status(str(tmp_path))[1] is not None        # 2.5 % free
    monkeypatch.setattr(recorder.shutil, "disk_usage", lambda p: usage(1000 * 1024 ** 3, 0, 500 * 1024 ** 3))
    assert mgr.disk_status(str(tmp_path))[1] is None
    mgr.close()


def test_idle_handles_closed(tmp_path):
    hub, state, mgr = make(tmp_path)
    mgr.start("idle", str(tmp_path / "rec"))
    recs, _ = records("WB.KUM.0J.HNZ", HOUR, 60)
    feed(hub, recs)
    assert len(mgr._handles) == 1
    mgr.tick(time.time() + recorder.IDLE_CLOSE + 1)
    assert mgr._handles == {}
    mgr.close()


def test_background_thread_and_unreadable_state_entry(tmp_path):
    state = State(str(tmp_path / "state.json"))
    state.set("recordings", [{"name": "no id"}])
    hub = DataHub()
    mgr = RecordingManager(hub, state, str(tmp_path / "default"))     # background thread on
    assert mgr._thread.is_alive()
    rid = mgr.start("bg", None)
    assert mgr.sessions()[0]["folder"] == str(tmp_path / "default")
    mgr.close()
    assert not mgr._thread.is_alive() and mgr.on_record not in hub.listeners
    saved = State(state.path).get("recordings")
    assert saved[0] == {"name": "no id"} and saved[1]["id"] == rid   # never dropped


# ---------------------------------------------------------------------- review fixes

def break_folder(mgr, folder):
    """The drive is gone: the folder is replaced by a file (handles closed first: Windows)."""
    mgr.tick(time.time() + recorder.IDLE_CLOSE + 1)
    shutil.rmtree(folder)
    folder.write_bytes(b"not a folder")


def test_many_waiting_records_cost_little_per_record(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = tmp_path / "rec"
    sid = "WB.KUM.0J.HNZ"
    mgr.start("full", str(folder), sids=[sid])
    recs, _ = records(sid, HOUR, 3000)
    feed(hub, recs[:2])
    break_folder(mgr, folder)
    s = mgr._sessions[0]
    path = recorder.record_path(str(folder), sid, HOUR, 60, "channel")
    s.pending.extend([(path, recs[0].raw)] * 50000)     # the disk has been full for a while
    s.pending_bytes += 50000 * len(recs[0].raw)
    t = time.perf_counter()
    feed(hub, recs[2:202])
    took = time.perf_counter() - t
    assert len(recs) >= 202 and mgr.sessions()[0]["pending"] == 50200
    assert took < 0.5, f"{took / 200 * 1000:.1f} ms per record while writes fail"
    mgr.close()


def test_new_handle_never_evicts_itself(tmp_path, monkeypatch):
    """More than MAX_OPEN files open and the clock steps back: the record still gets written."""
    monkeypatch.setattr(recorder, "MAX_OPEN", 4)
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    mgr.start("lru", folder)
    for k, cha in enumerate(("HNZ", "HNN", "HNE", "BNZ")):
        feed(hub, records(f"WB.KUM.0J.{cha}", HOUR, 10, seed=k)[0])
    assert len(mgr._handles) == 4
    rec = records("WB.KUM.0J.BNN", HOUR, 10, seed=9)[0][0]
    s = mgr._sessions[0]
    mgr._take(s, rec, time.time() - 18.8, set())        # PC clock stepped back 18.8 s
    path = recorder.record_path(folder, rec.sid, rec.start, 60, "channel")
    with open(path, "rb") as fh:
        assert fh.read() == rec.raw
    assert not s.pending and s.last_error == "" and len(mgr._handles) == 4
    mgr.close()


def test_file_names_hold_the_date_start_and_end():
    f = recorder.record_path
    assert os.path.basename(f("R", "KA.KAND.9J.MNE", HOUR + 5, 60, "channel")) == \
        "KA.KAND.9J.MNE_20251101_1200_1300.mseed"
    assert os.path.basename(f("R", "KA.KAND.9J.MNE", HOUR + 16 * 60, 15, "station")) == \
        "KA.KAND_20251101_1215_1230.mseed"
    last = f("R", "KA.KAND.9J.MNE", HOUR + 11 * 3600 + 50, 60, "channel")    # 23:00 - midnight
    assert last == os.path.join("R", "2025", "11", "01", "KA.KAND", "23", "KA.KAND.9J.MNE_20251101_2300_2400.mseed")
    assert os.path.basename(recorder.file_path("R", "KA.KAND.9J.MNE", HOUR + 5, 60, "channel", legacy=True)) == \
        "KA.KAND.9J.MNE__20251101T120000Z.mseed"
    for name, code in (("KA.KAND.9J.MNE_20251101_1200_1300.mseed", "KA.KAND.9J.MNE"),
                       ("KA.KAND__20251101T120000Z.mseed", "KA.KAND"),
                       ("SS.SMR03..HHZ_20251101_1200_1300.mseed", "SS.SMR03..HHZ")):
        m = recorder.FILE_RE.match(name)
        assert m.group("code") == code and recorder.name_time(m) == HOUR
    assert recorder.FILE_RE.match("notes.mseed") is None


def test_a_period_begun_under_the_old_name_goes_on_in_that_file(tmp_path):
    """SeisZone updated in the middle of an hour: that hour stays in one file."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    sid = "WB.KUM.0J.HNZ"
    recs, _ = records(sid, HOUR + 5, 240)
    old = recorder.file_path(folder, sid, HOUR + 5, 60, "channel", legacy=True)
    os.makedirs(os.path.dirname(old))
    with open(old, "wb") as fh:                  # written by 1.7 before the update
        fh.write(b"".join(r.raw for r in recs[:5]))
    mgr.start("upgrade", folder, sids=[sid])
    feed(hub, recs[3:12])                        # resent from the saved position, then new data
    feed(hub, records(sid, HOUR + 3600 + 1, 10, seed=4)[0])       # the next hour: the new name
    assert all_files(folder) == [os.path.join("2025", "11", "01", "WB.KUM", "13",
                                              "WB.KUM.0J.HNZ_20251101_1300_1400.mseed"),
                                 os.path.join("WB.KUM", "2025-11-01", "WB.KUM.0J.HNZ__20251101T120000Z.mseed")]
    with open(old, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in recs[:12])
    mgr.close()


def test_computer_off_while_recording_is_backfilled_into_the_same_files(tmp_path):
    """The PC is switched off at 12:02 while recording and on again at 12:40. SeisZone starts,
    the recording goes on, live data comes first (12:40 on), then the instrument's missed data
    (12:02 - 12:40) arrives from the SeedLink fetch, some of it again. Everything ends up in
    the folder and hour files of the recording, once, and the viewers' export reads it whole."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    sid = "WB.KUM.0J.HNZ"
    recs, y = records(sid, HOUR + 5, 3600)       # 12:00:05 - 13:00:05, 20 sps
    k_off = next(i for i, r in enumerate(recs) if r.start > HOUR + 120)
    k_on = next(i for i, r in enumerate(recs) if r.start > HOUR + 40 * 60)
    mgr.start("power cut", folder, sids=[sid], file_minutes=15)
    feed(hub, recs[:k_off])
    for h in list(mgr._handles.values()):        # power cut: no clean close
        h[0].close()
    mgr._handles.clear()
    mgr._persist(force=True)

    hub2 = DataHub()
    mgr2 = RecordingManager(hub2, State(state.path), str(tmp_path / "default"), background=False)
    feed(hub2, recs[k_on:])                      # live data first
    feed(hub2, recs[k_off - 3:k_on])             # then the fetch from the last record received
    mgr2.close()
    st = []
    for name in all_files(folder):
        st += list(mseed.read_file(os.path.join(folder, name)))
    keys = [(r.start, r.nsamp) for r in st]
    assert len(keys) == len(set(keys)) == len(recs)                       # each record once
    assert all(os.path.basename(p).startswith(sid + "_20251101_1") for p in all_files(folder))
    assert len(all_files(folder)) == 5                                   # 12:00 12:15 12:30 12:45 13:00
    for name in all_files(folder):                                       # each record in its period
        m = recorder.FILE_RE.match(os.path.basename(name))
        p0 = recorder.name_time(m)
        assert all(p0 <= r.start < p0 + 900 for r in mseed.read_file(os.path.join(folder, name)))
    text = rec_log(folder)
    assert "SeismoVerse restarted - recording continues" in text
    from obspy import read
    from seiszone.core import export
    assert len(export.find_files([folder], sid, HOUR + 5, HOUR + 3605)) == 5   # found by the viewers / export
    st = read(os.path.join(folder, "*", "*", "*", "WB.KUM", "*", "*.mseed"))
    st.merge()
    assert len(st) == 1 and np.array_equal(st[0].data, y)                # no gap, nothing twice


def test_resend_after_a_crash_is_not_appended_twice(tmp_path):
    """The SeedLink resume position is saved every few seconds: after a crash the server sends
    records again that are already in the files."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    sid = "WB.KUM.0J.HNZ"
    mgr.start("crash", folder, sids=[sid])
    recs, _ = records(sid, HOUR + 5, 240)
    feed(hub, recs[:6])
    mgr._persist(force=True)                    # the state saved before the last records ...
    feed(hub, recs[6:12])                       # ... these are written, then SeisZone crashes
    stale = State(state.path)
    for h in list(mgr._handles.values()):
        h[0].close()
    mgr._handles.clear()

    hub2 = DataHub()
    mgr2 = RecordingManager(hub2, stale, str(tmp_path / "default"), background=False)
    feed(hub2, recs[6:20])                      # resent from the stale position, then new data
    path = recorder.record_path(folder, sid, HOUR + 5, 60, "channel")
    with open(path, "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in recs[:20])
    assert "GAP" not in rec_log(folder)
    mgr2.close()


def test_unwritten_records_at_close_are_reported_and_logged_as_gap(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = tmp_path / "rec"
    sid = "WB.KUM.0J.HNZ"
    mgr.start("usb", str(folder), sids=[sid])
    recs, _ = records(sid, HOUR, 300)
    feed(hub, recs[:4])
    break_folder(mgr, folder)
    feed(hub, recs[4:8])                         # wait in memory
    log_lines = []
    handler = logging.Handler()
    handler.emit = lambda r: log_lines.append(r.getMessage())
    logging.getLogger("seiszone").addHandler(handler)
    try:
        mgr.close()                              # SeisZone ends while the drive is still gone
    finally:
        logging.getLogger("seiszone").removeHandler(handler)
    assert any("4 records could not be written and are lost" in m and sid in m for m in log_lines)
    os.remove(folder)
    folder.mkdir()
    mgr2 = RecordingManager(DataHub(), State(state.path), str(tmp_path / "default"), background=False)
    mgr2.hub.add_record(recs[8], "test")
    gap = recs[8].start - recs[4].start
    assert f"GAP {sid}: {gap:.3f} s" in rec_log(str(folder))
    mgr2.close()


def test_sample_rates_of_a_recording(tmp_path):
    """2.6.0, like the earlier viewer's "Auto Record - High / Low Sample Rates" and "Sample Rates
    >=": a recording of all channels takes only the rates chosen (also channels that appear
    later), keeps the choice across a restart, and resamples nothing."""
    hub, state, mgr = make(tmp_path)
    hi, lo, only, every = (str(tmp_path / x) for x in ("hi", "lo", "only", "all"))
    mgr.start("high", hi, rates={"mode": "high", "limit": 20})
    mgr.start("low", lo, rates={"mode": "low", "limit": 20})
    mgr.start("only", only, rates={"mode": "only", "rates": [5, 200]})
    mgr.start("all", every)
    recs = {}
    for sid, rate in (("WB.KUM.0J.HNZ", 100.0), ("WB.KUM.0J.BHZ", 20.0), ("WB.KUM.9J.MNZ", 5.0)):
        recs[sid] = records(sid, HOUR, 120, rate=rate)[0]
        feed(hub, recs[sid])
    mgr.close()

    def codes(folder):
        return {os.path.basename(p).split("_")[0] for p in all_files(folder)}
    assert codes(hi) == {"WB.KUM.0J.HNZ", "WB.KUM.0J.BHZ"}          # 20 sps and more
    assert codes(lo) == {"WB.KUM.9J.MNZ"}                            # below 20 sps
    assert codes(only) == {"WB.KUM.9J.MNZ"}                          # only 5 (and 200) sps
    assert len(codes(every)) == 3
    for path in all_files(hi):                                       # byte for byte, nothing resampled
        sid = os.path.basename(path).split("_")[0]
        with open(os.path.join(hi, path), "rb") as fh:
            assert fh.read() == b"".join(r.raw for r in recs[sid])
    assert "of 20 sps and more" in rec_log(hi) and "of only 200, 5 sps" in rec_log(only)
    mgr2 = RecordingManager(DataHub(), State(state.path), str(tmp_path / "default"), background=False)
    got = {s["name"]: s["rates"] for s in mgr2.sessions()}
    assert got == {"high": {"mode": "high", "limit": 20.0}, "low": {"mode": "low", "limit": 20.0},
                   "only": {"mode": "only", "rates": [200.0, 5.0]}, "all": None}
    for bad in ({"mode": "only", "rates": []}, {"mode": "fast"}, {"mode": "high", "limit": 0}):
        with pytest.raises(ValueError):
            mgr2.start("bad", every, rates=bad)
    rid = mgr2.start("chosen", every, sids=["WB.KUM.0J.HNZ"], rates={"mode": "low", "limit": 20})
    assert next(s for s in mgr2.sessions() if s["id"] == rid)["rates"] is None   # the channels decide
    assert recorder.rates_text(None) == "original sample rate"
    assert recorder.rates_text({"mode": "low", "limit": 20.0}) == "below 20 sps"
    mgr2.close()


def _signal(sid, start, seconds, rate):
    """A 1 Hz sine of 1000 counts plus 300 counts at 80 Hz (above the Nyquist frequency of 50 sps)."""
    t = start + np.arange(int(seconds * rate)) / rate
    y = np.rint(1000 * np.sin(2 * np.pi * t) + 300 * np.sin(2 * np.pi * 80 * t)).astype(int)
    net, sta, loc, cha = sid.split(".")
    return mseed.encode_records(net, sta, loc, cha, rate, start, y)


def _read(folder, code):
    data = b""
    for path in all_files(folder):
        if os.path.basename(path).startswith(code):
            with open(os.path.join(folder, path), "rb") as fh:
                data += fh.read()
    recs = sorted(mseed.iter_records(data, check=True), key=lambda r: r.start)
    return recs


def test_custom_sample_rate(tmp_path):
    """2.7.0, Recordings > Sample rate > Custom: faster channels are filtered and resampled down
    (no aliasing, the samples on the clock grid), into "<folder>/<rate> sps"; a channel at that
    rate or slower is written as it came (a rate is never raised); a restart does not write the
    same minutes twice."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    rid = mgr.start("fifty", folder, rates={"mode": "custom", "rate": 50})
    s = next(x for x in mgr.sessions() if x["id"] == rid)
    out = os.path.join(folder, "50 sps")
    assert s["folder"] == out and s["rates"] == {"mode": "custom", "rate": 50.0}
    assert recorder.rates_text(s["rates"]) == "resampled to 50 sps"
    t0 = HOUR - 300 + 0.0025                           # off the 50 sps grid, crosses the hour
    feed(hub, _signal("WB.KUM.0J.HNZ", t0, 600, 200.0))
    feed(hub, _signal("WB.KUM.0J.BHZ", t0, 600, 10.0))   # slower than 50 sps
    feed(hub, _signal("WB.KUM.0J.SHZ", t0, 600, 50.0))   # exactly 50 sps
    mgr.stop(rid)
    hz = _read(out, "WB.KUM.0J.HNZ")
    assert {r.rate for r in hz} == {50.0}
    assert all(abs(a.end - b.start) < 1e-4 for a, b in zip(hz, hz[1:]))           # one contiguous run
    assert all(abs(r.start * 50 - round(r.start * 50)) < 1e-3 for r in hz)        # on the 50 sps grid
    y = np.concatenate([r.samples for r in hz])
    t = hz[0].start + np.arange(y.size) / 50
    assert abs(t[0] - t0) < 0.02 and abs(t[-1] - (t0 + 600)) < 0.05
    inner = slice(50, -50)
    assert np.abs(y[inner] - 1000 * np.sin(2 * np.pi * t[inner])).max() < 3   # 80 Hz gone, 1 Hz kept
    files = [os.path.basename(p) for p in all_files(out) if "HNZ" in p]
    assert len(files) == 2                                 # split at the hour like the original
    assert [r.rate for r in _read(out, "WB.KUM.0J.BHZ")][:1] == [10.0]
    shz = _read(out, "WB.KUM.0J.SHZ")
    assert b"".join(r.raw for r in shz) == b"".join(r.raw for r in _signal("WB.KUM.0J.SHZ", t0, 600, 50.0))
    log_text = rec_log(out)
    assert "resampled to 50 sps" in log_text and "less than the custom 50 sps" in log_text
    # a restart: the minutes the last run wrote are not written again
    hub2, state2 = DataHub(), State(state.path)
    mgr2 = RecordingManager(hub2, state2, str(tmp_path / "default"), background=False)
    rid2 = mgr2.start("again", folder, rates={"mode": "custom", "rate": 50})
    del rid2
    mgr2.close()
    for bad in ({"mode": "custom", "rate": 0}, {"mode": "custom", "rate": "x"}, {"mode": "custom", "rate": 9000}):
        with pytest.raises(ValueError):
            recorder.normal_rates(bad)
    # chosen channels at a custom rate: the rate is kept
    hub3, state3, mgr3 = make(tmp_path, "s3.json")
    rid3 = mgr3.start("some", str(tmp_path / "rec3"), sids=["WB.KUM.0J.HNZ"], rates={"mode": "custom", "rate": 20})
    assert next(x for x in mgr3.sessions() if x["id"] == rid3)["rates"] == {"mode": "custom", "rate": 20.0}
    mgr3.close()


def test_custom_rate_after_a_restart_writes_nothing_twice(tmp_path):
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    mgr.start("fifty", folder, rates={"mode": "custom", "rate": 50})
    recs = _signal("WB.KUM.0J.HNZ", HOUR + 10, 120, 200.0)
    feed(hub, recs[:len(recs) // 2])
    mgr.close()                                           # SeismoVerse closes: the run is written
    out = os.path.join(folder, "50 sps")
    first = _read(out, "WB.KUM.0J.HNZ")
    end = first[-1].end
    hub2 = DataHub()
    mgr2 = RecordingManager(hub2, State(state.path), str(tmp_path / "default"), background=False)
    feed(hub2, recs[len(recs) // 2 - 3:])                 # a few records come again after the restart
    mgr2.close()
    allr = _read(out, "WB.KUM.0J.HNZ")
    idx = np.round(np.concatenate([r.start + np.arange(r.nsamp) / 50 for r in allr]) * 50).astype(np.int64)
    assert len(np.unique(idx)) == idx.size                       # no sample written twice
    assert np.all(np.diff(np.sort(idx)) == 1)                    # and none missing where the runs meet
    assert allr[-1].end > end + 50


def test_custom_rate_runs_meet_without_a_hole_and_two_recordings_write_once(tmp_path):
    """Review of 2.7.0: a channel whose run is ended (a gap, idle) and goes on, off the 50 sps grid,
    loses no sample where the runs meet; two recordings at 50 sps into one folder write each
    sample once."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    a = mgr.start("all", folder, rates={"mode": "custom", "rate": 50})
    b = mgr.start("kum", folder, sids=["WB.KUM.0J.HNZ"], rates={"mode": "custom", "rate": 50})
    recs = _signal("WB.KUM.0J.HNZ", HOUR + 10.0025, 120, 200.0)
    half = len(recs) // 2
    feed(hub, recs[:half])
    s = next(x for x in mgr._sessions if x.id == a)
    for sid, lst in list(s.pieces.items()):              # the run ends (as after idle), then goes on
        for piece in list(lst):
            mgr._end_piece(s, sid, piece, time.time())
    feed(hub, recs[half:])
    mgr.stop(a)
    mgr.stop(b)
    allr = _read(os.path.join(folder, "50 sps"), "WB.KUM.0J.HNZ")
    idx = np.round(np.concatenate([r.start + np.arange(r.nsamp) / 50 for r in allr]) * 50).astype(np.int64)
    assert len(np.unique(idx)) == idx.size and np.all(np.diff(np.sort(idx)) == 1)
    assert abs(idx.size - 120 * 50) <= 1
