from demo_shop.catalog import add_tax


def test_tax():
    assert add_tax(100) == 110


def test_zero():
    assert add_tax(0) == 0
