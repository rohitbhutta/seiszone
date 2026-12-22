"""Editions of SeismoVerse (2.7.5): the same program, built once per edition. An edition may name
the owner of the copy (About shows it) and has its own installer in every release, so each copy
updates to its own edition (core/updater.py; installer/build.py builds every edition and
installer/publish.py publishes them in one release).

installer/build.py writes the edition it builds into the module _build_edition (EDITION = "<key>",
git-ignored, removed again after the build), so it is part of the program archive. Without that
module (a source run, the tests) the program is the main edition.
"""

import importlib
from dataclasses import dataclass

from . import APP_NAME, VERSION

BUILD_MODULE = "_build_edition"


@dataclass(frozen=True)
class Edition:
    key: str            # "main", "arnab"
    owner: str          # shown in About as "Owner: <owner>"; "" = no owner line
    setup_suffix: str   # installer file name: <APP_NAME>Setup<suffix>.exe


EDITIONS = {
    "main": Edition("main", "", ""),
    "arnab": Edition("arnab", "Arnab Kole", "-Arnab"),
}


def current():
    """The edition this program was built as (main without a build module)."""
    try:
        mod = importlib.import_module(f"{__package__}.{BUILD_MODULE}")
    except ImportError:
        return EDITIONS["main"]
    return EDITIONS.get(getattr(mod, "EDITION", "main"), EDITIONS["main"])


def setup_asset(e):
    """The installer's file name in a release, e.g. SeismoVerseSetup-Arnab.exe."""
    return f"{APP_NAME}Setup{e.setup_suffix}.exe"


def version_line(e, version=None):
    """The program's answer to --version: "SeismoVerse 2.7.5", other editions add "(edition <key>)"."""
    return f"{APP_NAME} {version or VERSION}" + ("" if e.key == "main" else f" (edition {e.key})")
