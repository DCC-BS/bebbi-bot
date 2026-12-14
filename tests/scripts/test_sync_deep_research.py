from scripts.sync_deep_research import newest_release


def test_newest_release_compares_numbers_not_strings():
    assert newest_release(["v1.2.1", "v1.10.0", "v1.9.3"]) == "v1.10.0"


def test_newest_release_ignores_other_tags():
    assert newest_release(["v1.2.1", "v2.0.0-rc1", "latest", "1.3.0"]) == "v1.2.1"


def test_newest_release_without_tags():
    assert newest_release([]) is None
