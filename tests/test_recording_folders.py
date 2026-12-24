"""The folders of a recording (2.7.8): Year / Month / Day / project (the site name) / Hour, all in UTC,
for one file per channel and one file per station. Recordings of older versions keep their folders,
go on in the files they have, and are read together with the new ones by the viewers and the export.
Every folder here is a pytest temporary folder; nothing touches the network."""

import os

import pytest
from test_recorder import HOUR, all_files, feed, make, records

from seiszone.config import State
from seiszone.core import export, history, mseed, recorder
from seiszone.core.hub import DataHub
from seiszone.core.recorder import RecordingManager

Z, N = "WB.KDT.0J.HNZ", "WB.KDT.0J.HNN"
DAY = os.path.join("2025", "11", "01")


def read_back(folder):
    """Every record of the recording files below a folder, as raw bytes."""
    out = []
    for name in all_files(folder):
        out += [r.raw for r in mseed.read_file(os.path.join(folder, name))]
    return out


def write_old(folder, sid, recs, minutes=60, layout="channel"):
    """Files as 2.7.7 and older wrote them: <NET.STA>/<YYYY-MM-DD>/."""
    for r in recs:
        path = recorder.file_path(folder, sid, r.start, minutes, layout)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "ab") as fh:
            fh.write(r.raw)


@pytest.mark.parametrize("layout, names", [
    ("channel", [f"{N}_20251101_1200_1300.mseed", f"{Z}_20251101_1200_1300.mseed"]),
    ("station", ["WB.KDT_20251101_1200_1300.mseed"])])
def test_year_month_day_project_hour(tmp_path, layout, names):
    hub, _state, mgr = make(tmp_path)
    hub.descriptions["WB.KDT"] = "Kangsabati"
    folder = str(tmp_path / "rec")
    mgr.start("folders", folder, layout=layout)
    feed(hub, records(N, HOUR + 5, 60, seed=1)[0] + records(Z, HOUR + 5, 60, seed=2)[0])
    feed(hub, records(Z, HOUR + 11 * 3600 + 5, 10)[0] + records(Z, HOUR + 12 * 3600 + 5, 10)[0])
    mgr.close()
    code = Z if layout == "channel" else "WB.KDT"
    assert all_files(folder) == sorted(
        [os.path.join(DAY, "Kangsabati", "12", n) for n in names]
        + [os.path.join(DAY, "Kangsabati", "23", f"{code}_20251101_2300_2400.mseed"),
           os.path.join("2025", "11", "02", "Kangsabati", "00", f"{code}_20251102_0000_0100.mseed")])


def test_short_files_of_an_hour_share_its_folder(tmp_path):
    hub, _state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    mgr.start("15 min", folder, file_minutes=15)
    feed(hub, records(Z, HOUR + 5, 3500)[0])
    mgr.close()
    assert all_files(folder) == [os.path.join(DAY, "WB.KDT", "12", f"{Z}_20251101_{a}_{b}.mseed")
                                 for a, b in (("1200", "1215"), ("1215", "1230"), ("1230", "1245"), ("1245", "1300"))]


@pytest.mark.parametrize("site, name", [
    ("Kangsabati", "Kangsabati"), ("  Kangsabati   Down ", "Kangsabati Down"), ("", "WB.KDT"), (None, "WB.KDT"),
    ("...", "WB.KDT"), ("A/B: \"dam\" <1>|?*\\x", "A B dam 1 x"), ("Dam no. 2.", "Dam no. 2"), ("CON", "CON_"),
    ("nul.txt", "nul.txt_"), ("..\\..\\Windows", "Windows"), ("কংসাবতী", "কংসাবতী"), ("x" * 200, "x" * 50),
    ("River Side - Kelunji Gecko 0000A1B2", "River Side"), ("Kelunji Gecko 0000A1B2", "WB.KDT"),
    ("SMR03 - Kelunji Gecko", "SMR03")])
def test_the_project_folder_is_a_name_windows_accepts(tmp_path, site, name):
    assert recorder.project_folder(site, "WB.KDT") == name
    path = recorder.record_path(str(tmp_path), Z, HOUR, 60, "channel", site)
    os.makedirs(os.path.dirname(path))
    assert os.listdir(tmp_path / DAY) == [name]


def test_one_hour_of_a_station_stays_in_one_project_folder(tmp_path):
    """The site name comes after the first data (a Gecko, a station received from another PC), or is
    changed: the hour already begun goes on where it is, the next one has the new name."""
    hub, state, mgr = make(tmp_path)
    folder = str(tmp_path / "rec")
    mgr.start("name", folder)
    z, _ = records(Z, HOUR + 5, 120)
    feed(hub, z[:4])
    hub.descriptions["WB.KDT"] = "Kangsabati"
    feed(hub, z[4:8] + records(N, HOUR + 5, 60)[0])
    mgr.close()
    hub2 = DataHub()                                     # SeismoVerse restarted within the hour
    hub2.descriptions["WB.KDT"] = "Kangsabati"
    mgr2 = RecordingManager(hub2, State(state.path), str(tmp_path / "default"), background=False)
    feed(hub2, z[6:] + records(Z, HOUR + 3605, 10)[0])   # two records once more, then the rest
    mgr2.close()
    assert all_files(folder) == [os.path.join(DAY, "Kangsabati", "13", f"{Z}_20251101_1300_1400.mseed"),
                                 os.path.join(DAY, "WB.KDT", "12", f"{N}_20251101_1200_1300.mseed"),
                                 os.path.join(DAY, "WB.KDT", "12", f"{Z}_20251101_1200_1300.mseed")]
    with open(os.path.join(folder, all_files(folder)[2]), "rb") as fh:
        assert fh.read() == b"".join(r.raw for r in z)   # everything once


def test_two_stations_of_one_site_share_the_project_folder(tmp_path):
    hub, _state, mgr = make(tmp_path)
    hub.descriptions.update({"WB.KDT": "Kangsabati", "WB.KAN": "KANGSABATI"})
    folder = str(tmp_path / "rec")
    mgr.start("two", folder, layout="station")
    feed(hub, records(Z, HOUR + 5, 10)[0] + records("WB.KAN.0J.HNZ", HOUR + 5, 10)[0])
    mgr.close()
    assert [os.path.basename(p) for p in all_files(folder)] == ["WB.KAN_20251101_1200_1300.mseed",
                                                               "WB.KDT_20251101_1200_1300.mseed"]
    assert len(os.listdir(os.path.join(folder, DAY))) == 1


@pytest.mark.parametrize("layout", ["channel", "station"])
def test_an_hour_begun_by_an_older_version_goes_on_in_its_file(tmp_path, layout):
    hub, _state, mgr = make(tmp_path)
    hub.descriptions["WB.KDT"] = "Kangsabati"
    folder = str(tmp_path / "rec")
    recs, _ = records(Z, HOUR + 5, 240)
    write_old(folder, Z, recs[:5], layout=layout)
    mgr.start("update", folder, layout=layout)
    feed(hub, recs[3:12] + records(Z, HOUR + 3605, 10)[0])
    mgr.close()
    code = Z if layout == "channel" else "WB.KDT"
    assert all_files(folder) == [os.path.join(DAY, "Kangsabati", "13", f"{code}_20251101_1300_1400.mseed"),
                                 os.path.join("WB.KDT", "2025-11-01", f"{code}_20251101_1200_1300.mseed")]
    assert read_back(folder)[-12:] == [r.raw for r in recs[:12]]


def test_a_custom_sample_rate_has_the_same_folders(tmp_path):
    hub, _state, mgr = make(tmp_path)
    hub.descriptions["WB.KDT"] = "Kangsabati"
    folder = str(tmp_path / "rec")
    mgr.start("slow", folder, rates={"mode": "custom", "rate": 5})
    feed(hub, records(Z, HOUR + 5, 300)[0])
    mgr.close()
    assert all_files(folder) == [os.path.join("5 sps", DAY, "Kangsabati", "12", f"{Z}_20251101_1200_1300.mseed")]


@pytest.mark.parametrize("layout", ["channel", "station"])
def test_viewers_and_export_read_old_and_new_folders_together(tmp_path, layout):
    """The hour before the update lies in the old folders, the hour after it in the new ones."""
    hub, _state, mgr = make(tmp_path)
    hub.descriptions["WB.KDT"] = "Kangsabati"
    folder = str(tmp_path / "rec")
    recs, y = records(Z, HOUR + 5, 7200)
    k = next(i for i, r in enumerate(recs) if r.start >= HOUR + 3600)
    write_old(folder, Z, recs[:k], layout=layout)
    mgr.start("new", folder, layout=layout)
    feed(hub, recs[k:])
    mgr.close()
    code = Z if layout == "channel" else "WB.KDT"
    want = [os.path.join(folder, "WB.KDT", "2025-11-01", f"{code}_20251101_1200_1300.mseed"),
            os.path.join(folder, DAY, "Kangsabati", "13", f"{code}_20251101_1300_1400.mseed"),
            os.path.join(folder, DAY, "Kangsabati", "14", f"{code}_20251101_1400_1500.mseed")]
    assert [p for _t, p in export.find_files([folder], Z, HOUR, HOUR + 7300)] == want
    assert export.recorded_sids([folder], HOUR + 3700, HOUR + 3800) == [Z]
    assert export.recorded_sids([folder], HOUR + 86400, HOUR + 86500) == []
    data = history.RecordedData(lambda: [folder])
    assert [p for _t, p in data._files_for(Z, HOUR, HOUR + 7300)] == want
    assert data._files_for("WB.KUM.0J.HNZ", HOUR, HOUR + 7300) == []      # another station of the same hours
    paths, report = export.export_window([Z], HOUR + 5, HOUR + 7205, str(tmp_path / "out"), folders=[folder])
    got = [s for r in mseed.read_file(paths[0]) for s in r.samples]
    assert got == list(y)


def test_the_disk_buffer_keeps_its_own_folders(tmp_path):
    """The SeedLink server's buffer is no recording: it is cleaned day by day and stays as it is."""
    assert recorder.file_path("B", Z, HOUR, 60, "station") == \
        os.path.join("B", "WB.KDT", "2025-11-01", "WB.KDT_20251101_1200_1300.mseed")
