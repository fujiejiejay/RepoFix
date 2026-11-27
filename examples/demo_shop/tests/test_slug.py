from demo_shop.catalog import slug


def test_normalize_case():
    assert slug("Red Shoes") == "red-shoes"


def test_trim_spaces():
    assert slug("  hello   world  ") == "hello-world"
