"""Activation (seiszone/licence.py): the PC code, and the activation files made with Keygen."""

import base64
import json
import os
import re
import subprocess
import sys
from datetime import timedelta

import pytest

from seiszone import edition, licence
from licence_files import KEY, NOW, make

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "licence")
PC = {"board": ["board-1"], "windows": ["windows-1"], "network": ["00-11-22-33-44-55", "00-11-22-33-44-66"]}
CODE = licence.pc_code(PC)


def check(text, pc=PC, now=NOW, keys=(KEY,)):
    return licence.check(text, keys=keys, pc=pc, now=now)


def refused(text, **kw):
    with pytest.raises(licence.LicenceError) as e:
        check(text, **kw)
    return str(e.value)


# ------------------------------------------------------------------------------ PC code
def test_pc_code_looks_the_same_every_time_and_hides_what_it_is_made_of():
    assert re.fullmatch(r"SV-[A-Z2-7]{6}-[A-Z2-7]{6}-[A-Z2-7]{6}", CODE)
    assert licence.pc_code(PC) == CODE
    assert licence.pc_code({**PC, "board": ["board-2"]}) != CODE
    assert "board" not in CODE.lower() and "0011" not in CODE


def test_pc_code_of_this_pc():
    first = licence.pc_code()
    assert re.fullmatch(r"SV-([A-Z2-7]{6}|0{6})-([A-Z2-7]{6}|0{6})-([A-Z2-7]{6}|0{6})", first)
    assert first.count("000000") <= 1 and licence.pc_code() == first


def test_windows_network_table_is_read_right():
    """Rows of a wrong size gave no network part at all, without an error."""
    import ctypes
    assert ctypes.sizeof(licence._IfRow2) == 1352                           # MIB_IF_ROW2 on 64-bit Windows
    cards = licence._network()
    assert all(re.fullmatch(r"([0-9a-f]{2}-){5}[0-9a-f]{2}", c) for c in cards)
    ps = ("Get-NetAdapter | Where-Object PnPDeviceID -like 'PCI*' | ForEach-Object { $_.PermanentAddress }")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
    windows_says = {re.sub("(..)(?=.)", r"\1-", x.strip().replace("-", "").lower()) for x in out.stdout.split()}
    assert windows_says <= set(cards)


def test_a_pc_that_tells_too_little_gets_no_code():
    with pytest.raises(licence.LicenceError, match="PC code"):
        licence.pc_code({"board": [], "windows": ["w"], "network": []})
    assert licence.pc_code({"board": ["b"], "windows": ["w"], "network": []}).endswith("-000000")


@pytest.mark.parametrize("pc, ok", [
    (PC, True),
    ({**PC, "network": ["99-99-99-99-99-99"]}, True),                      # another network card
    ({**PC, "network": []}, True),                                          # network card switched off
    ({**PC, "network": ["00-11-22-33-44-66", "00-11-22-33-44-55"]}, True),  # Windows lists them in another order
    ({**PC, "windows": ["windows-2"]}, True),                               # Windows installed again
    ({**PC, "board": ["board-2"]}, True),                                   # another motherboard
    ({"board": ["b"], "windows": ["windows-1"], "network": ["n"]}, False),  # the disk moved to another PC
    ({"board": ["b"], "windows": ["w"], "network": ["n"]}, False),          # another PC
    ({"board": [], "windows": [], "network": []}, False),
])
def test_two_of_the_three_parts_must_match(pc, ok):
    if ok:
        assert check(make(CODE), pc=pc).pc_code == CODE
    else:
        assert "another PC" in refused(make(CODE), pc=pc)


def test_missing_parts_never_count_as_the_same():
    lone = {"board": ["b"], "windows": ["w"], "network": []}
    code = licence.pc_code(lone)
    assert "another PC" in refused(make(code), pc={"board": ["b"], "windows": ["x"], "network": []})
    assert "another PC" in refused(make("SV-000000-000000-000000"), pc={"board": [], "windows": [], "network": []})


# ------------------------------------------------------------------------------ activation file
def test_a_genuine_file_of_keygen_is_read():
    with open(os.path.join(DATA, "keygen_machine.lic"), encoding="ascii") as fh:
        text = fh.read()
    with open(os.path.join(DATA, "keygen_public_key.txt"), encoding="ascii") as fh:
        key = fh.read().strip()
    lic = licence.read(text, keys=(key,))
    assert lic.pc_code == "SV-TEST-1111-2222" and lic.expires is None and lic.issued.year == 2026
    with pytest.raises(licence.LicenceError, match="not made for SeismoVerse"):
        licence.read(text, keys=(KEY,))


def test_the_code_may_be_typed_in_small_letters_or_with_spaces():
    assert check(make(f" {CODE.lower()} ")).expires is None
    assert check(make(CODE).replace("\n", "\r\n")).pc_code == CODE           # sent through email


def test_changed_and_foreign_files_are_refused():
    good = make(CODE)
    body = json.loads(base64.b64decode("".join(good.split("-----")[2].split())))
    doc = json.loads(base64.b64decode(body["enc"]))
    doc["data"]["attributes"]["fingerprint"] = "SV-AAAAAA-BBBBBB-CCCCCC"
    body["enc"] = base64.b64encode(json.dumps(doc).encode()).decode()
    changed = ("-----BEGIN MACHINE FILE-----\n" + base64.b64encode(json.dumps(body).encode()).decode()
               + "\n-----END MACHINE FILE-----\n")
    assert "not made for SeismoVerse" in refused(changed)
    assert "not made for SeismoVerse" in refused(make(CODE, secret=b"x" * 32))
    assert "not made for SeismoVerse" in refused(good, keys=())
    assert check(good, keys=("00" * 32, KEY)).pc_code == CODE                 # more than one Keygen may make files


@pytest.mark.parametrize("text", ["", "hello", "-----BEGIN MACHINE FILE-----\n!!!\n-----END MACHINE FILE-----",
                                  "-----BEGIN MACHINE FILE-----\nW10=\n-----END MACHINE FILE-----",
                                  "-----BEGIN MACHINE FILE-----\ne30=\n-----END MACHINE FILE-----",
                                  make(CODE)[:200]])
def test_damaged_files_are_refused_in_plain_words(text):
    assert "not an activation file" in refused(text)


def test_a_file_of_the_wrong_page_or_an_encrypted_one_says_what_to_do():
    assert "Machines" in refused(make(CODE, kind="license"))
    assert "Encrypt" in refused(make(CODE, alg="aes-256-gcm+ed25519"))


def test_end_date():
    end = NOW + timedelta(days=30)
    assert check(make(CODE, expires=end)).expires == end
    assert "ended on 22 January 2027" in refused(make(CODE, expires=end), now=end + timedelta(seconds=1))
    assert check(make(CODE), now=NOW + timedelta(days=9000)).expires is None  # no end date


def test_a_wrong_pc_clock_only_matters_when_there_is_an_end_date():
    past = NOW - timedelta(days=400)
    assert "date" in refused(make(CODE, expires=NOW + timedelta(days=30)), now=past)
    assert check(make(CODE), now=past).pc_code == CODE
    assert check(make(CODE, expires=NOW + timedelta(days=30)), now=NOW - timedelta(hours=20)).expires


def test_days_left():
    assert licence.days_left(check(make(CODE)), NOW) is None
    assert licence.days_left(check(make(CODE, expires=NOW + timedelta(days=10, hours=3))), NOW) == 10


# ------------------------------------------------------------------------------ kept on this PC
@pytest.fixture
def this_pc(monkeypatch, tmp_path):
    monkeypatch.setenv("SEISZONE_HOME", str(tmp_path))
    monkeypatch.setattr(licence, "PUBLIC_KEYS", (KEY,))
    return tmp_path


def test_a_file_is_kept_only_when_it_is_right(this_pc):
    with pytest.raises(licence.LicenceError, match="not activated"):
        licence.installed()
    f = this_pc / "from email.lic"
    f.write_text(make("SV-AAAAAA-BBBBBB-CCCCCC"))
    with pytest.raises(licence.LicenceError, match="another PC"):
        licence.install(str(f))
    assert not os.path.exists(licence.licence_file())
    f.write_text(make(licence.pc_code()))
    assert licence.install(str(f)).pc_code == licence.pc_code()
    assert licence.installed().pc_code == licence.pc_code()
    f.write_text("hello")                                                   # a wrong file later changes nothing
    with pytest.raises(licence.LicenceError):
        licence.install(str(f))
    assert licence.installed().pc_code == licence.pc_code()


def test_files_that_cannot_be_read_are_refused(this_pc):
    with pytest.raises(licence.LicenceError, match="could not be read"):
        licence.install(str(this_pc / "nothing.lic"))
    big = this_pc / "big.lic"
    big.write_bytes(b"\x00\xff" * 1_000_000)
    with pytest.raises(licence.LicenceError, match="not an activation file"):
        licence.install(str(big))


# ------------------------------------------------------------------------------ who needs it
def test_only_the_arnab_edition_needs_activation(monkeypatch, this_pc):
    assert not edition.EDITIONS["main"].activation and edition.EDITIONS["arnab"].activation
    assert licence.problem() == ""                                          # main: never asked
    monkeypatch.setattr(edition, "current", lambda: edition.EDITIONS["arnab"])
    assert "not activated" in licence.problem()
    f = this_pc / "ok.lic"
    f.write_text(make(licence.pc_code()))
    licence.install(str(f))
    assert licence.problem() == ""


def test_the_program_carries_at_least_one_key():
    assert licence.PUBLIC_KEYS and all(re.fullmatch("[0-9a-f]{64}", k) for k in licence.PUBLIC_KEYS)
    assert KEY not in licence.PUBLIC_KEYS


def test_the_command_line_needs_activation_too(monkeypatch, this_pc, capsys):
    from seiszone.core import cli
    monkeypatch.setattr(edition, "current", lambda: edition.EDITIONS["arnab"])
    for args in (["--engine", "--seconds", "1"], ["--probe", "127.0.0.1:1"], ["--add", "127.0.0.1:1"]):
        assert cli.main(args) == 4
        assert "not activated" in capsys.readouterr().out
    assert cli.main(["--version"]) == 0 and "edition arnab" in capsys.readouterr().out
    assert cli.main(["--list"]) == 0


def test_the_check_needs_no_qt():
    code = "import sys; sys.path.insert(0, 'src'); import seiszone.licence; print('PySide6' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.stdout.strip() == "False", out.stderr
