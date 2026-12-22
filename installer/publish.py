r"""Publish an update: the built installer as a GitHub release of the public releases-only
repository (core/updater.py RELEASES_REPO), so SeismoVerse on any computer finds it with
Help > Check for updates (and the daily check). The source repository stays private.

    python installer/build.py                                   build first (as always)
    python installer/publish.py                                 publish it (What's new from whats_new.py)
    python installer/publish.py --dry-run                       only show what would be done
    python installer/publish.py --notes-file notes.md          What's new from a file instead (Markdown)
    python installer/publish.py --notes "What's new ..."       or as text

What's new (2.7.4): every version must have its entry in src/seiszone/whats_new.py before it is
published - Help > What's new shows it in the program, and it becomes the release's notes, which
the update window of every older SeismoVerse shows when it offers this version. Without an entry
nothing is published (also not with --notes / --notes-file).

Editions (2.7.5, seiszone/edition.py): one release carries every edition's installer -
SeismoVerseSetup.exe (main) and SeismoVerseSetup-Arnab.exe - each with its checksum and signature,
so every copy updates to its own edition. build.py builds them all; nothing is published unless
every edition's installer is this version's build.

What it does:
  1. checks for every edition that build/dist/SeismoVerseSetup<suffix>.exe is the build of this
     version and edition (the first line of the build's own "--version" answer in
     build/work/version_check_<edition>.txt) and the very installer that build made (the SHA-256
     build.py added to that file - an installer compiled by hand is never signed);
  2. writes <installer>.sha256 next to each (the SHA-256 SeismoVerse checks before it
     installs anything) and <installer>.sig: the Ed25519 signature of the version, that SHA-256
     (and the edition, other than main) with the publisher's secret key (KEY_FILE, default
     %USERPROFILE%\.seismoverse-release\signing.key - never in the repository, never on
     GitHub; keep a copy offline: without it no update can be published that SeismoVerse
     accepts). Its public key must be in core/updater.py TRUSTED_KEYS.
     python installer/publish.py --new-key  makes a key once (never overwrites one);
  3. with the GitHub command line tool (gh, signed in on this PC): makes sure the repository
     exists and that release v<version> does not exist yet (each version is published once;
     raise the version for the next update), then creates release v<version> with every
     edition's installer, checksum file and signature, and the notes. It becomes "latest", which is
     what SeismoVerse asks for; the download link of each edition's newest installer is printed.

Nothing is published with --dry-run. The release can be edited or deleted on GitHub afterwards.
"""

import argparse
import base64
import hashlib
import os
import secrets
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from seiszone import APP_NAME, VERSION, edition, whats_new  # noqa: E402
from seiszone.core import ed25519  # noqa: E402
from seiszone.core.updater import (RELEASES_REPO, TRUSTED_KEYS, asset_names, signature_ok,  # noqa: E402
                                   signed_message)

DIST = os.path.join(ROOT, "build", "dist")
WORK = os.path.join(ROOT, "build", "work")
KEY_FILE = os.environ.get("SEISMOVERSE_SIGNING_KEY") or os.path.join(
    os.path.expanduser("~"), ".seismoverse-release", "signing.key")


def files(e):
    """(installer, checksum file, signature file, the build's version check) of an edition:
    build/dist/SeismoVerseSetup-Arnab.exe(.sha256, .sig), build/work/version_check_arnab.txt."""
    setup, sha, sig = (os.path.join(DIST, n) for n in asset_names(e))
    return setup, sha, sig, os.path.join(WORK, f"version_check_{e.key}.txt")


class PublishError(Exception):
    pass


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_sha_file(e):
    """The edition's checksum file in the usual "<hex>  <name>" form; returns the hex digest."""
    setup, out, _, _ = files(e)
    digest = sha256_of(setup)
    with open(out, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"{digest}  {os.path.basename(setup)}\n")
    return digest


def check_build(e, version=None):
    """PublishError unless the edition's installer exists and is the build of this version and
    edition (the first line of its program's --version answer, written by build.py)."""
    setup, _, _, version_check = files(e)
    version = version or VERSION
    name = os.path.basename(setup)
    if not os.path.isfile(setup):
        raise PublishError(f"{name} is missing ({setup}): run python installer/build.py first "
                           "(it builds every edition).")
    try:
        with open(version_check, encoding="utf-8") as fh:
            answer = fh.read()
    except OSError:
        raise PublishError(f"The build's version check of {name} is missing: run python installer/build.py "
                           "first.") from None
    lines = answer.strip().splitlines()
    if not lines or lines[0].strip() != edition.version_line(e, version):
        raise PublishError(f"The last build of {name} is not version {version} of the {e.key} edition "
                           f"({answer.strip()!r}): build again first.")
    # the installer must be the one this build made (build.py adds its SHA-256 to the check): this
    # also refuses an older installer, an older build's installer and one compiled by hand
    made = [ln.split()[-1].lower() for ln in lines if ln.startswith("installer sha256 ")]
    if not made or made[-1] != sha256_of(setup):
        raise PublishError(f"{name} is not the installer the last build made (build.py records each installer's "
                           "SHA-256; an installer compiled by hand is never signed): run python "
                           "installer/build.py again first.")


def new_key(path=None):
    """Make the publisher's secret key once (32 random bytes, hex). Returns its public key (hex)."""
    path = path or KEY_FILE
    if os.path.exists(path):
        raise PublishError(f"{path} exists already; it is never overwritten.")
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        os.makedirs(folder)          # (icacls below sets the rights: this user only)
        owner_only(folder, folder=True)
    secret = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(secret.hex() + "\n")
    owner_only(path)
    return ed25519.public_key(secret).hex()


def owner_only(path, folder=False):
    """Only the current Windows user may read the key (and its folder): inherited rights removed,
    full control for this user alone. PublishError when that does not work."""
    if os.name != "nt":
        os.chmod(path, 0o700 if folder else 0o600)
        return
    me = "\\".join(x for x in (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")) if x)
    grant = f"{me}:(OI)(CI)F" if folder else f"{me}:F"
    r = subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", grant], capture_output=True, text=True)
    if r.returncode:
        raise PublishError(f"Could not limit access to {path} to {me}: {(r.stderr or r.stdout).strip()}")


def load_key(path=None, trusted=None):
    """The secret key; PublishError when it is missing or SeismoVerse would not trust it."""
    path = path or KEY_FILE
    try:
        with open(path, encoding="ascii") as fh:
            secret = bytes.fromhex(fh.read().strip())
    except (OSError, ValueError):
        raise PublishError(f"The signing key {path} is missing or damaged. Restore it from your copy "
                           "(or make a new one with --new-key and put its public key into "
                           "core/updater.py TRUSTED_KEYS - SeismoVerse versions without it will not "
                           "accept updates signed with it).") from None
    if len(secret) != 32:
        raise PublishError(f"The signing key {path} is damaged.")
    pub = ed25519.public_key(secret).hex()
    if pub not in (TRUSTED_KEYS if trusted is None else trusted):
        raise PublishError(f"The signing key's public key {pub} is not in core/updater.py TRUSTED_KEYS: "
                           "SeismoVerse would refuse this update.")
    return secret


def write_sig_file(digest, secret, e, version=None):
    """The edition's signature file (base64), signed for its edition; checked here with the
    program's own check before upload."""
    version, out = version or VERSION, files(e)[2]
    sig = ed25519.sign(secret, signed_message(version, digest, e.key))
    if not signature_ok(version, digest, sig, keys=[ed25519.public_key(secret).hex()], edition_key=e.key):
        raise PublishError("The signature does not check; nothing is published.")
    with open(out, "w", encoding="ascii", newline="\n") as fh:
        fh.write(base64.b64encode(sig).decode("ascii") + "\n")
    return sig


def release_notes(version=None):
    """What's new in this version from src/seiszone/whats_new.py (the release's notes);
    PublishError when the version has no entry there - every update must say what is new."""
    version = version or VERSION
    text = whats_new.release_notes(version)
    if text is None:
        raise PublishError(f"src/seiszone/whats_new.py has no entry for {version}: write what is new in this "
                           "version there first (Help > What's new shows it, and the update window of every "
                           "older SeismoVerse shows it when it offers this version).")
    return text


def release_command(notes_file, repo=RELEASES_REPO, version=None):
    """One release v<version> with every edition's installer, checksum and signature (main first)."""
    version = version or VERSION
    paths = [p for e in edition.EDITIONS.values() for p in files(e)[:3]]
    return ["gh", "release", "create", f"v{version}", *paths, "--repo", repo,
            "--title", f"{APP_NAME} {version}", "--notes-file", notes_file, "--latest"]


def _gh(args, check=True):
    try:
        return subprocess.run(["gh"] + args, capture_output=True, text=True, check=check)
    except FileNotFoundError:
        raise PublishError("The GitHub command line tool (gh) is not installed.") from None
    except subprocess.CalledProcessError as e:
        raise PublishError((e.stderr or e.stdout or str(e)).strip()) from None


def main(argv=None):
    p = argparse.ArgumentParser(description=f"Publish {APP_NAME} {VERSION} as an update on GitHub")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--notes", help="What's new in this version (text; default: its entry in whats_new.py)")
    g.add_argument("--notes-file", help="What's new in this version (a Markdown file; default: whats_new.py)")
    g.add_argument("--new-key", action="store_true", help="make the publisher's signing key once")
    p.add_argument("--repo", default=RELEASES_REPO, help=f"the public releases repository (default {RELEASES_REPO})")
    p.add_argument("--dry-run", action="store_true", help="check and show the command, publish nothing")
    a = p.parse_args(argv)
    try:
        if a.new_key:
            pub = new_key()
            print(f"Signing key made: {KEY_FILE}\nKeep a copy offline (USB stick). Public key - put it into "
                  f"src/seiszone/core/updater.py TRUSTED_KEYS:\n  {pub}")
            return 0
        notes = release_notes()
        secret = load_key()
        for e in edition.EDITIONS.values():        # every edition is checked before anything is signed
            check_build(e)
        for e in edition.EDITIONS.values():
            digest = write_sha_file(e)
            write_sig_file(digest, secret, e)
            setup = files(e)[0]
            print(f"{os.path.basename(setup)}: {os.path.getsize(setup) / 1e6:.1f} MB, SHA-256 {digest}, signed")
        notes_file = a.notes_file
        if notes_file is None:
            fd, notes_file = tempfile.mkstemp(suffix=".md", prefix="release_notes_")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write((a.notes.strip() + "\n") if a.notes else notes)
        elif not os.path.isfile(notes_file):
            raise PublishError(f"{notes_file} does not exist.")
        cmd = release_command(notes_file, repo=a.repo)
        if a.dry_run:
            with open(notes_file, encoding="utf-8") as fh:
                print("What's new (the release's notes):\n" + fh.read().rstrip())
            print("dry run - would run:\n  " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
            return 0
        if _gh(["repo", "view", a.repo, "--json", "visibility", "-q", ".visibility"], check=False).returncode:
            raise PublishError(f"The repository {a.repo} does not exist (or gh is not signed in): create it as a "
                               "public repository first.")
        if _gh(["release", "view", f"v{VERSION}", "--repo", a.repo], check=False).returncode == 0:
            raise PublishError(f"v{VERSION} is already published. Raise the version (src/seiszone/__init__.py, "
                               "installer/SeisZone.iss, installer/version_info.txt), build and publish again.")
        out = subprocess.run(cmd, capture_output=True, text=True)
        if out.returncode:
            raise PublishError((out.stderr or out.stdout).strip())
        print(f"Published {APP_NAME} {VERSION}: {out.stdout.strip()}")
        for e in edition.EDITIONS.values():
            print(f"  {e.key} edition: https://github.com/{a.repo}/releases/latest/download/{edition.setup_asset(e)}")
        return 0
    except PublishError as e:
        print(f"Not published: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
