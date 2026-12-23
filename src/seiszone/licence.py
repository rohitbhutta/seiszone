"""Activation of SeismoVerse on one PC (2.7.5), for the editions that ask for it
(edition.Edition.activation). No Qt here: the window is ui/licence_dialog.py.

The user sends the PC code of their PC (pc_code) and gets an activation file back. The file is a
"machine file" of the licensing server Keygen (keygen.sh, "Checkout machine"), used as Keygen
documents it: a text file with a signed copy of the PC code and, if wanted, an end date. It is
checked on this PC with the public key of the Keygen that made it (PUBLIC_KEYS), without internet.

PC code: SV-<motherboard>-<Windows>-<network card>, each a short one-way hash, so the code does
not tell what it was made from. Two of the three must match, so a new network card, a new
motherboard or a new installation of Windows alone does not need a new file.

The check is made when the program starts and never while it runs: a file that ends does not stop
a recording. It never touches recordings, exports or settings.
"""

import base64
import ctypes
import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import APP_NAME, edition, paths
from .core import ed25519

log = logging.getLogger("seiszone")

# Public keys (not secret) of the Keygen servers whose files are accepted, 64 hex digits each
PUBLIC_KEYS = (
    "d58432a4d55e04b935a807d52f5cf6bef72faf940575e766e774d59581b63265",
)

PARTS = ("board", "windows", "network")
NEEDED = 2                        # of the three parts
MISSING = "000000"                # a part this PC does not tell ("0" is never used in a hash)
MAX_FILE = 200_000                # bytes; a real file has about 4,000
CLOCK_SLACK = timedelta(days=1)   # the PC's clock may be this much behind the one that made the file
WARN_DAYS = 14                    # say so at start when the file ends within this time

NOT_A_FILE = "This is not an activation file, or it is damaged. Ask for it again, sent as an attached file."


class LicenceError(Exception):
    """Why this PC is not activated, in plain words for the user."""


@dataclass(frozen=True)
class Licence:
    pc_code: str
    issued: datetime
    expires: datetime | None      # None = no end date


# ------------------------------------------------------------------------------ PC code
def _hash(kind, value):
    digest = hashlib.sha256(f"SeismoVerse PC code|{kind}|{value}".encode()).digest()
    return base64.b32encode(digest).decode()[:len(MISSING)]


def pc_code(pc=None):
    """This PC's code, e.g. SV-K3M7QA-Z2WX4C-P6RTYB. pc: its parts (this_pc()), for the tests."""
    pc = this_pc() if pc is None else pc
    if sum(bool(pc[k]) for k in PARTS) < NEEDED:
        raise LicenceError("Windows does not tell enough about this PC to make a PC code. "
                           f"Please tell the person who gave you {APP_NAME}.")
    return "SV-" + "-".join(_hash(k, pc[k][0]) if pc[k] else MISSING for k in PARTS)


def _same_pc(code, pc):
    m = re.fullmatch(r"SV-(\w{6})-(\w{6})-(\w{6})", code)
    if not m:
        return False
    return sum(part in [_hash(k, v) for v in pc[k]] for k, part in zip(PARTS, m.groups())) >= NEEDED


def this_pc():
    """{"board": [...], "windows": [...], "network": [...]}: what the PC code is made of. A part
    Windows does not tell is an empty list; several built-in network cards are all listed."""
    found = {}
    for kind, read_part in (("board", _board), ("windows", _windows), ("network", _network)):
        try:
            found[kind] = read_part()
        except (OSError, AttributeError, ValueError, IndexError) as e:
            log.warning("PC code: no %s part (%s)", kind, e)
            found[kind] = []
    return found


def _board():
    """The PC's own number from its firmware (SMBIOS, "System UUID"); some makers leave it empty."""
    k32 = ctypes.windll.kernel32
    rsmb = int.from_bytes(b"RSMB", "big")
    size = k32.GetSystemFirmwareTable(rsmb, 0, None, 0)
    buf = ctypes.create_string_buffer(size)
    k32.GetSystemFirmwareTable(rsmb, 0, buf, size)
    data, pos = buf.raw, 8                                  # 8 bytes of header, then the structures
    while pos + 4 <= len(data):
        kind, length = data[pos], data[pos + 1]
        if length < 4:
            break
        if kind == 1 and length >= 0x19:
            number = data[pos + 8:pos + 24]
            empty = len(set(number)) == 1 or number == uuid.UUID("03000200-0400-0500-0006-000700080009").bytes_le
            return [] if empty else [number.hex()]
        end = data.find(b"\0\0", pos + length)              # the structure's texts end with two zeros
        if end < 0:
            break
        pos = end + 2
    return []


def _windows():
    """The number Windows gives itself when it is installed."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
        value = str(winreg.QueryValueEx(k, "MachineGuid")[0]).strip().lower()
    return [value] if value else []


class _IfRow2(ctypes.Structure):       # MIB_IF_ROW2 (netioapi.h), 1352 bytes
    _fields_ = [("luid", ctypes.c_uint64), ("index", ctypes.c_uint32), ("guid", ctypes.c_ubyte * 16),
                ("alias", ctypes.c_wchar * 257), ("description", ctypes.c_wchar * 257),
                ("address_len", ctypes.c_uint32), ("address", ctypes.c_ubyte * 32),
                ("permanent", ctypes.c_ubyte * 32), ("mtu", ctypes.c_uint32), ("type", ctypes.c_uint32),
                ("rest", ctypes.c_uint64 * 27)]


def _network():
    """Factory addresses (MAC) of the network cards built into this PC, wired ones first. Not USB
    sticks, docking stations or virtual cards: those come and go. The factory address stays the
    same when Windows or the user gives the card another address."""
    built_in = _built_in_cards()
    table = ctypes.c_void_p()
    ip = ctypes.windll.iphlpapi
    if ip.GetIfTable2(ctypes.byref(table)) != 0:
        return []
    cards = set()
    try:
        count = ctypes.cast(table, ctypes.POINTER(ctypes.c_uint32))[0]
        rows = ctypes.cast(table.value + 8, ctypes.POINTER(_IfRow2 * count)).contents
        for r in rows:
            guid = str(uuid.UUID(bytes_le=bytes(r.guid))).lower()
            mac = bytes(r.permanent[:6])
            if guid in built_in and r.address_len == 6 and any(mac):
                cards.add((r.type != 6, mac.hex("-")))      # type 6 = wired
    finally:
        ip.FreeMibTable(table)
    return [mac for _wireless, mac in sorted(cards)]


def _built_in_cards():
    """Windows' ids of the network cards on the PC's own bus (PCI)."""
    import winreg
    found = set()
    path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as cards:
        for i in range(winreg.QueryInfoKey(cards)[0]):
            try:
                with winreg.OpenKey(cards, winreg.EnumKey(cards, i)) as k:
                    if str(winreg.QueryValueEx(k, "DeviceInstanceID")[0]).upper().startswith("PCI\\"):
                        found.add(str(winreg.QueryValueEx(k, "NetCfgInstanceId")[0]).strip("{}").lower())
            except OSError:                                 # not a card, or not ours to read
                continue
    return found


# ------------------------------------------------------------------------------ activation file
def _time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _day(t):
    t = t.astimezone()
    return f"{t.day} {t:%B %Y}"


def read(text, keys=None):
    """The Licence in an activation file, after checking who signed it. Raises LicenceError."""
    m = re.search(r"-----BEGIN (MACHINE|LICENSE) FILE-----(.*?)-----END \1 FILE-----", text, re.S)
    if not m:
        raise LicenceError(NOT_A_FILE)
    if m[1] == "LICENSE":
        raise LicenceError("This file was made on the Licenses page of Keygen and is not for one PC. Ask for the "
                           "file made with Checkout on the Machines page.")
    try:
        body = json.loads(base64.b64decode("".join(m[2].split()), validate=True))
        enc, sig, alg = body["enc"], base64.b64decode(body["sig"], validate=True), body["alg"]
        signed = f"machine/{enc}".encode()
    except (ValueError, KeyError, TypeError):
        raise LicenceError(NOT_A_FILE) from None
    if alg != "base64+ed25519":
        raise LicenceError("This activation file has other settings than SeismoVerse reads. Ask for it again, made "
                           "without \"Encrypt the machine file\" and with the signing algorithm Ed25519.")
    if not any(ed25519.verify(bytes.fromhex(k), signed, sig) for k in (PUBLIC_KEYS if keys is None else keys)):
        raise LicenceError("This activation file was not made for SeismoVerse, or it was changed. Ask for a new one.")
    try:
        doc = json.loads(base64.b64decode(enc))
        return Licence(str(doc["data"]["attributes"]["fingerprint"]).strip().upper(),
                       _time(doc["meta"]["issued"]), _time(doc["meta"].get("expiry")))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LicenceError(NOT_A_FILE) from None


def check(text, keys=None, pc=None, now=None):
    """The Licence in an activation file that is right for this PC and has not ended."""
    lic = read(text, keys)
    now = now or datetime.now(timezone.utc)
    if not _same_pc(lic.pc_code, this_pc() if pc is None else pc):
        raise LicenceError(f"This activation file is for another PC (PC code {lic.pc_code}). Send the PC code "
                           "shown here and ask for a file for it.")
    if lic.expires is not None:                             # without an end date the clock does not matter
        if now < lic.issued - CLOCK_SLACK:
            raise LicenceError(f"The date of this PC ({_day(now)}) is before the day the activation file was made. "
                               "Set the right date in Windows, then try again.")
        if now >= lic.expires:
            raise LicenceError(f"The activation of this PC ended on {_day(lic.expires)}. Send the PC code and ask "
                               "for a new activation file.")
    return lic


def days_left(lic, now=None):
    """Whole days until the activation ends; None without an end date."""
    if lic.expires is None:
        return None
    return max(0, (lic.expires - (now or datetime.now(timezone.utc))).days)


def describe(lic):
    """"no end date" / "until 22 January 2027", for the windows."""
    return "no end date" if lic.expires is None else f"until {_day(lic.expires)}"


# ------------------------------------------------------------------------------ kept on this PC
def licence_file():
    """Where the accepted activation file is kept (with the settings of this Windows user)."""
    return os.path.join(paths.config_dir(), "activation.lic")


def _load(path):
    with open(path, "rb") as fh:
        data = fh.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise LicenceError(NOT_A_FILE)
    return data.decode("ascii", "replace")


def installed():
    """The Licence of this PC. Raises LicenceError when it is not activated."""
    try:
        text = _load(licence_file())
    except FileNotFoundError:
        raise LicenceError(f"{APP_NAME} is not activated on this PC yet.") from None
    except OSError as e:
        raise LicenceError(f"The activation file of this PC could not be read ({e.strerror or e}).") from None
    return check(text)


def install(path):
    """Check the activation file the user chose and keep a copy. A wrong file changes nothing."""
    try:
        text = _load(path)
    except OSError as e:
        raise LicenceError(f"The file could not be read ({e.strerror or e}).") from None
    lic = check(text)
    target = licence_file()
    try:
        paths.ensure(os.path.dirname(target))
        with open(target + ".new", "w", encoding="ascii", errors="replace", newline="\n") as fh:
            fh.write(text)
        os.replace(target + ".new", target)
    except OSError as e:
        raise LicenceError(f"The activation could not be saved ({e.strerror or e}).") from None
    log.info("activated: %s, %s", lic.pc_code, describe(lic))
    return lic


def problem():
    """"" when this program may start; otherwise why not (an edition that asks for activation)."""
    if not edition.current().activation:
        return ""
    try:
        installed()
    except LicenceError as e:
        return str(e)
    return ""
