import pytest

from minishop.pagination import paginate

ITEMS = list(range(23))


def test_last_partial_page_is_included():
    p = paginate(ITEMS, 3, per_page=10)
    assert p.items == [20, 21, 22]
    assert p.total_pages == 3 and not p.has_next


def test_first_page():
    p = paginate(ITEMS, 1, per_page=10)
    assert p.items == list(range(10)) and p.has_next


def test_exact_multiple():
    assert paginate(list(range(20)), 2, per_page=10).total_pages == 2


def test_empty_list_has_one_page():
    assert paginate([], 1).items == []


def test_out_of_range():
    with pytest.raises(ValueError):
        paginate(ITEMS, 4, per_page=10)
