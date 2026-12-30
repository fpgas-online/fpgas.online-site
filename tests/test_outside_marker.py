"""A test that reaches another host carries @pytest.mark.outside, found by what it calls (site issue 366).

The pull request's test job deselects the marked tests (lint.yml: -m "not outside"); the outside-links workflow runs
only them, on pushes to main, once a day, and on pull requests that change what they read. So that the PR job can never
silently lose a check, every test without the marker runs with name lookups and connections to any host but this one
refused: a test that tries is failed at its end, even when the code it runs catches the error. Each refusal is
recorded, so the record says which host it was."""

import socket

import pytest

from tests.conftest import OutsideFetch, fail_on_outside, is_local


def test_a_name_lookup_for_another_host_is_refused_and_recorded(_no_outside_fetch):
    with pytest.raises(OutsideFetch):
        socket.getaddrinfo("example.org", 443)
    assert _no_outside_fetch == ["example.org"]
    _no_outside_fetch.clear()  # the refusal was this test's point: its own teardown is not to fail it


def test_the_older_name_lookups_are_refused_too(_no_outside_fetch):
    with pytest.raises(OutsideFetch):
        socket.gethostbyname("example.org")
    with pytest.raises(OutsideFetch):
        socket.gethostbyname_ex("example.org")
    assert _no_outside_fetch == ["example.org", "example.org"]
    _no_outside_fetch.clear()
    assert socket.gethostbyname("localhost")  # allowed


def test_a_reverse_lookup_of_another_address_is_refused_too(_no_outside_fetch):
    """socket.gethostbyaddr asks a name server about an address: another host, unless the address is this machine's
    (site issue 376)."""
    with pytest.raises(OutsideFetch):
        socket.gethostbyaddr("192.0.2.1")
    assert _no_outside_fetch == ["192.0.2.1"]
    _no_outside_fetch.clear()
    assert socket.gethostbyaddr("127.0.0.1")  # allowed


def test_a_connection_to_another_address_is_refused_and_recorded(_no_outside_fetch):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(OutsideFetch):
            s.connect(("192.0.2.1", 80))  # TEST-NET-1: never reached, refused before the attempt
        with pytest.raises(OutsideFetch):
            s.connect_ex(("192.0.2.1", 80))
    finally:
        s.close()
    assert _no_outside_fetch == ["192.0.2.1", "192.0.2.1"]
    _no_outside_fetch.clear()


def test_a_fetch_the_code_swallows_still_fails_the_test():
    """urllib's error is caught by the code under test (a broad except): the record fails the test all the same."""
    with pytest.raises(pytest.fail.Exception, match="example.org"):
        fail_on_outside(["example.org"])
    fail_on_outside([])  # nothing recorded: nothing to fail


def test_this_machine_is_not_another_host():
    for host in ("localhost", "127.0.0.1", "::1", "", None, "x.localhost"):
        assert is_local(host), host
    for host in ("example.org", "tinytapeout.com", "docs.fpgas.online", "192.0.2.1", "10.21.2.21"):
        assert not is_local(host), host
    socket.getaddrinfo("localhost", 80)  # allowed: no refusal


def test_this_machines_own_name_is_this_machine(_no_outside_fetch):
    """socket.getfqdn() reverse-looks-up this machine's own name (the switch page's _gateway_names calls it): that
    name is this machine, not another host (site issue 376)."""
    assert is_local(socket.gethostname()) and is_local(socket.gethostname().upper())
    socket.getfqdn()  # allowed: no refusal
    assert _no_outside_fetch == []


@pytest.mark.parametrize("path, name", [
    ("tests/test_tt_links.py", "test_every_documentation_page_linked_exists"),
    ("tests/test_board_page_links.py", "test_every_docs_page_linked_is_served"),
    ("tests/test_management_check_docs.py", "test_every_check_name_the_site_shows_has_its_section_on_the_served_page"),
    ("tests/test_management_check_docs.py", "test_every_docs_link_the_pages_emit_lands_on_a_section_of_the_served_page"),
])
def test_the_tests_that_fetch_today_carry_the_marker(path, name):
    """The four that read a page of another host today (tinytapeout.com, docs.fpgas.online). The guard, not this list,
    is what catches a new one; this shows today's are marked and so run in the outside-links workflow."""
    import importlib

    module = importlib.import_module(path.removesuffix(".py").replace("/", "."))
    marks = [m.name for m in getattr(getattr(module, name), "pytestmark", [])]
    assert "outside" in marks, (path, name, marks)
