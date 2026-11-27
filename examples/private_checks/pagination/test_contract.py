import pytest
from demo_shop.catalog import paginate


@pytest.mark.parametrize("items,page,size,expected", [([],1,2,[]),([1,2,3],3,2,[]),([1,2,3],2,2,[3]),(list(range(30)),4,4,[12,13,14,15])])
def test_independent(items, page, size, expected):
    assert paginate(items,page,size) == expected


def test_invalid():
    with pytest.raises(ValueError):
        paginate([1],0,2)
