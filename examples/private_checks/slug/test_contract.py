import pytest
from demo_shop.catalog import slug


@pytest.mark.parametrize("value,expected", [("A\tB","a-b"),("FOO","foo"),("  X  Y  ","x-y"),("","")])
def test_independent(value,expected):
    assert slug(value) == expected
