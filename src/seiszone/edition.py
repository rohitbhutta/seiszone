"""Editions of SeismoVerse (2.7.5): the same program, built once per edition. An edition may name
the owner of the copy and the email addresses to write to (About shows them, with the owner's copyright) and has
its own installer in every release, so each copy updates to its own edition (core/updater.py;
installer/build.py builds every edition and installer/publish.py publishes them in one release).

installer/build.py writes the edition it builds into the module _build_edition (EDITION = "<key>",
git-ignored, removed again after the build), so it is part of the program archive. Without that
module (a source run, the tests) the program is the main edition.
"""

import importlib
from dataclasses import dataclass

from . import APP_NAME, VERSION

BUILD_MODULE = "_build_edition"
COPYRIGHT_YEAR = 2026       # the year the program was first made


@dataclass(frozen=True)
class Edition:
    key: str            # "main", "arnab"
    owner: str          # shown in About as "Owner: <owner>"; "" = no owner line
    emails: tuple       # shown below the owner, one line "Email: <address>" each; () = no email line
    setup_suffix: str   # installer file name: <APP_NAME>Setup<suffix>.exe
    activation: bool    # True = each PC needs an activation file (licence.py)


EDITIONS = {
    "main": Edition("main", "", (), "", False),
    "arnab": Edition("arnab", "Arnab Kole", ("arnabkole91@gmail.com", "initiativea06@gmail.com"), "-Arnab", True),
}


def current():
    """The edition this program was built as (main without a build module)."""
    try:
        mod = importlib.import_module(f"{__package__}.{BUILD_MODULE}")
    except ImportError:
        return EDITIONS["main"]
    return EDITIONS.get(getattr(mod, "EDITION", "main"), EDITIONS["main"])


def copyright_line(e):
    """"Copyright (c) 2026 <owner>. All rights reserved." (with the copyright sign): About, the program file and
    the installer. "" without an owner. The copyright is not registered: never write that it is."""
    return f"Copyright \u00a9 {COPYRIGHT_YEAR} {e.owner}. All rights reserved." if e.owner else ""


def copyright_terms(e):
    """What the copyright means for the person who uses this copy (About); "" without an owner."""
    if not e.owner:
        return ""
    return (f"{APP_NAME} is protected by the Indian Copyright Act, 1957, and by the copyright laws of other "
            "countries. It may not be copied, changed or passed on without the owner's written permission, "
            "except where the law allows it.")


def setup_asset(e):
    """The installer's file name in a release, e.g. SeismoVerseSetup-Arnab.exe."""
    return f"{APP_NAME}Setup{e.setup_suffix}.exe"


def version_line(e, version=None):
    """The program's answer to --version: "SeismoVerse 2.7.5", other editions add "(edition <key>)"."""
    return f"{APP_NAME} {version or VERSION}" + ("" if e.key == "main" else f" (edition {e.key})")
