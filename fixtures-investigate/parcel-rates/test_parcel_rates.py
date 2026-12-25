import pytest

from parcel_rates import price


@pytest.mark.parametrize(("grams", "cents"), [(1, 450), (500, 450), (501, 530), (2000, 690)])
def test_price(grams, cents):
    assert price(grams) == cents


def test_weight_must_be_positive():
    with pytest.raises(ValueError, match="positive"):
        price(0)
