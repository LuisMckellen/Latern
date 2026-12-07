import lantern


def test_package_has_a_version():
    assert lantern.__version__.count(".") == 2
