from demo_shop.catalog import paginate


def test_first_page():
    assert paginate(list(range(8)), 1, 3) == [0, 1, 2]


def test_second_page():
    assert paginate(list(range(8)), 2, 3) == [3, 4, 5]
