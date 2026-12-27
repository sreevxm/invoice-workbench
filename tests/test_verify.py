import pytest

from src.verify import line_total

pytestmark = pytest.mark.sree


@pytest.mark.parametrize("qty, price, expected", [
    (4, 4000, 16000),
    (1, 1, 1),
    (3, 1999, 5997),
    (5, 0, 0),
])
def test_line_total(qty, price, expected):
    assert line_total(qty, price) == expected


@pytest.mark.parametrize("qty, price", [(4, 40.0), (1.5, 4000), ("4", 4000)])
def test_line_total_refuses_anything_but_whole_numbers(qty, price):
    with pytest.raises(ValueError):
        line_total(qty, price)
