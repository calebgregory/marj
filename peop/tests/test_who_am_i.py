import getpass

import peop
from peop.sources import config, given, system


def test_the_first_source_in_the_order_given_that_knows_them_answers(tmp_path) -> None:
    caleb = peop.Identity("Caleb Gregory", peop.IdentityKey("relay", "u123"), "caleb@example.com")
    given.remember(tmp_path, caleb)
    relay = peop.Source(given, given.Given(tmp_path, "relay"))
    configured = peop.Source(config, "Caleb G")

    assert peop.who_am_i([relay, configured]) == caleb
    assert peop.who_am_i([configured, relay]) == peop.Identity("Caleb G")


def test_a_source_that_doesn_t_know_them_is_passed_over(tmp_path) -> None:
    never_given = peop.Source(given, given.Given(tmp_path, "relay"))
    not_set = peop.Source(config, None)

    assert peop.who_am_i([never_given, not_set, peop.Source(system, None)]) == peop.Identity(
        getpass.getuser()
    )
    assert peop.who_am_i([never_given, not_set]) is None
