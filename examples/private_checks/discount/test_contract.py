import pytest
from demo_shop.catalog import discount


@pytest.mark.parametrize("amount,percent,expected", [(60,50,30),(17.5,10,15.75),(100,100,0),(25,0,25)])
def test_independent(amount,percent,expected):
    assert discount(amount,percent) == expected


def test_invalid():
    with pytest.raises(ValueError):
        discount(10,101)
