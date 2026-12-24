"""2.7.4, the user: "add an option into the help section for the last updated changelog" and
"push What's New when any updates are pushing". seiszone/whats_new.py: one entry per version,
newest first; Help > What's new shows this version first; the GitHub release's notes (what the
update window of an older SeismoVerse shows) come from the same entry."""

from seiszone import APP_NAME, VERSION, whats_new
from seiszone.core.updater import parse_version


def test_this_version_has_its_whats_new():
    text = whats_new.notes(VERSION)
    assert text, f"src/seiszone/whats_new.py has no entry for {VERSION}: write what is new in it"
    assert whats_new.ENTRIES[0][0] == VERSION          # the newest entry is the program's own version


def test_entries_newest_first_one_per_version():
    versions = [v for v, _ in whats_new.ENTRIES]
    keys = [parse_version(v) for v in versions]
    assert all(k is not None and ".".join(map(str, k)) == v for k, v in zip(keys, versions)), versions
    assert keys == sorted(set(keys), reverse=True), versions
    for v, text in whats_new.ENTRIES:
        assert text.strip(), v
    assert "Start" in whats_new.notes("2.7.4") and "What's new" in whats_new.notes("2.7.4")


def test_release_notes_for_github():
    rn = whats_new.release_notes(VERSION)
    assert rn.startswith(f"## What's new in {APP_NAME} {VERSION}\n\n")
    assert whats_new.notes(VERSION) in rn and "Check for updates" in rn
    assert whats_new.release_notes("0.0.1") is None and whats_new.notes("0.0.1") is None


def test_help_page_this_version_first_then_the_earlier_ones():
    page = whats_new.page("2.7.3")
    assert page.startswith(f"## What's new in {APP_NAME} 2.7.3\n")
    assert "## Earlier versions" in page and f"### {APP_NAME} 2.3.0" in page and f"### {APP_NAME} 2.2.0" in page
    assert "2.7.4" not in page                          # a newer version is not shown in an older one
    assert page.index("2.3.0") < page.index("2.2.0")
    oldest = whats_new.page("2.2.0")
    assert "Earlier versions" not in oldest
    assert "No notes were written" in whats_new.page("0.0.1")


def test_2_7_5_carries_the_unpublished_2_7_4():
    """2.7.4 was never published, so the notes of 2.7.5 - what an updating 2.7.3 copy shows - say
    what 2.7.4 changed too. Every edition shows them: no names."""
    text = whats_new.notes("2.7.5")
    assert text and "Start" in text and "What's new" in text and "About" in text
    assert "copyright" in text and "Open-source licences" in text and "regist" not in text.lower()
    for name in ("Arnab", "Rohit", "Owner:", "@"):
        assert name not in text, name


def test_2_7_6_carries_the_unpublished_2_7_4_and_2_7_5():
    """An updating 2.7.3 copy shows the notes of the newest version only."""
    text = whats_new.notes("2.7.6")
    for word in ("before the connection", "memory card", "GCF", "Start", "What's new", "About", "copyright",
                 "Open-source licences", "Activation"):
        assert word in text, word
    assert "regist" not in text.lower()
    for name in ("Arnab", "Rohit", "Owner:", "@"):
        assert name not in text, name


def test_update_hint_fits_every_edition():
    """2.7.5: the release page lists every edition's installer and every edition's update window
    shows the notes, so the hint names no installer: the one to run is the one installed before."""
    rn = whats_new.release_notes(VERSION)
    assert "Check for updates" in rn and "same name" in rn
    assert "SeismoVerseSetup" not in rn


def test_2_7_8_carries_the_unpublished_2_7_4_to_2_7_7():
    text = whats_new.notes("2.7.8")
    for word in ("Year > Month > Day >", "Project > Hour", "UTC", "channel column", "58772", "before the connection",
                 "memory card", "Start", "What's new", "copyright", "Open-source licences", "Activation"):
        assert word in text, word
    assert "2026\\12\\24" in text and "regist" not in text.lower()
    for name in ("Arnab", "Rohit", "Owner:", "@"):
        assert name not in text, name
