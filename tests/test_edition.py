"""2.7.5: editions (seiszone/edition.py). The same program is built once per edition; an edition
may name the owner of the copy (About) and has its own installer in every release, so each copy
updates to its own edition. The build writes the chosen edition into seiszone/_build_edition.py
(git-ignored, removed after the build); without it the program is the main edition."""

import os
import sys
import types

from seiszone import VERSION, edition

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")


def test_editions():
    assert set(edition.EDITIONS) == {"main", "arnab"}
    assert edition.EDITIONS["arnab"].owner == "Arnab Kole" and edition.EDITIONS["main"].owner == ""
    assert edition.EDITIONS["arnab"].emails == ("arnabkole91@gmail.com", "initiativea06@gmail.com")
    assert edition.EDITIONS["main"].emails == ()
    assert edition.setup_asset(edition.EDITIONS["main"]) == "SeismoVerseSetup.exe"
    assert edition.setup_asset(edition.EDITIONS["arnab"]) == "SeismoVerseSetup-Arnab.exe"
    assert edition.version_line(edition.EDITIONS["main"]) == f"SeismoVerse {VERSION}"
    assert edition.version_line(edition.EDITIONS["arnab"]) == f"SeismoVerse {VERSION} (edition arnab)"
    assert edition.version_line(edition.EDITIONS["arnab"], "9.1.0") == "SeismoVerse 9.1.0 (edition arnab)"
    assert edition.BUILD_MODULE == "_build_edition"


def test_tests_run_as_main_edition():
    """A build that stopped half-way must not leave its edition behind for source runs and tests."""
    assert edition.current().key == "main"
    assert not os.path.exists(os.path.join(SRC, "seiszone", "_build_edition.py"))


def test_current_reads_the_build_module(monkeypatch):
    name = f"seiszone.{edition.BUILD_MODULE}"
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(EDITION="arnab"))
    assert edition.current() is edition.EDITIONS["arnab"]
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(EDITION="nobody"))
    assert edition.current() is edition.EDITIONS["main"]
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace())
    assert edition.current() is edition.EDITIONS["main"]


def test_copyright_names_the_owner_and_never_claims_a_registration():
    """2.7.5: the copyright line of an edition with an owner (About, the program file, the installer).
    The copyright is not registered, so no text may say or suggest that it is."""
    main, arnab = edition.EDITIONS["main"], edition.EDITIONS["arnab"]
    assert edition.copyright_line(arnab) == "Copyright \u00a9 2026 Arnab Kole. All rights reserved."
    assert edition.copyright_line(main) == "" and edition.copyright_terms(main) == ""
    terms = edition.copyright_terms(arnab)
    assert "Indian Copyright Act, 1957" in terms and "without the owner's written permission" in terms
    for word in ("regist", "\u00ae", "patent", "trademark"):
        assert word not in (edition.copyright_line(arnab) + terms).lower(), word
