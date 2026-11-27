from demo_shop.catalog import discount


def test_discount():
    assert discount(200, 20) == 160


def test_zero_discount():
    assert discount(50, 0) == 50
