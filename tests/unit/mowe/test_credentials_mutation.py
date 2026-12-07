"""Mutation slice for the credential checks: the length limits at their edge, the first `=` splits a name from its value, a `://` that
does not follow a scheme, a url inside a query is not user information, and the url is decoded at most three times."""
from lantern.mowe.credentials import MIN_ENV_SECRET, MIN_SECRET, _decodings, carries_secret, env_secrets, has_userinfo


def test_an_environment_value_of_exactly_the_limit_is_a_secret() -> None:
    env = {"A_KEY": "x" * MIN_ENV_SECRET, "B_TOKEN": "y" * (MIN_ENV_SECRET - 1), "PLAIN": "z" * 20}
    assert env_secrets(env) == ["x" * MIN_ENV_SECRET]


def test_a_known_secret_of_exactly_the_limit_is_found_and_a_shorter_one_is_ignored() -> None:
    assert carries_secret("http://example.org/?q=ab12", ["AB12"[:MIN_SECRET]]) is True
    assert carries_secret("http://example.org/?q=ab1", ["ab1"[:MIN_SECRET - 1]]) is False


def test_the_first_equals_sign_splits_the_name_from_the_value() -> None:
    assert carries_secret("http://example.org/?token=a=b", []) is True  # name "token"
    assert carries_secret("http://example.org/?x=token=b", []) is False  # name "x"; "x=token" would look like a credential name


def test_a_double_slash_after_no_scheme_still_starts_the_host_part() -> None:
    assert has_userinfo("-://user@host") is True


def test_a_url_inside_the_query_is_not_user_information() -> None:
    assert has_userinfo("http://example.org/?next=http://user@host") is False


def test_the_url_is_decoded_at_most_three_times() -> None:
    five_deep = "%25252540"  # "%252540", "%2540", "%40", then "@": four decodings needed
    assert _decodings(five_deep) == ["%25252540", "%252540", "%2540", "%40"]
    assert _decodings("%2540") == ["%2540", "%40", "@"]  # stops when nothing changes
